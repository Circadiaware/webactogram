"""Application service joining acquisition adapters, the local store and derived views."""

from __future__ import annotations

import csv
import datetime as _dt
import io
from typing import List, Optional

from .browser_sources import discover_browser_sources, read_browser_timestamps
from .live import LiveSample, default_live_sources, probe_for_source
from .model import EVIDENCE_DIRECT_INPUT, OBSERVATION_FIELDS, US_PER_DAY, US_PER_MINUTE, US_PER_SECOND
from .store import LIVE_STATES, iso_from_utc_us, now_utc_us


class DigitalActogramService:
    """Production data path: opt-in acquisition -> immutable store -> derived view/export."""

    def __init__(
        self,
        store,
        source_provider=None,
        acquisition_reader=None,
        clock=None,
        live_sources_provider=None,
        probe_provider=None,
        platform_name=None,
    ):
        self.store = store
        if source_provider is None:
            self._source_provider = discover_browser_sources
            self._live_provider = live_sources_provider or (lambda: default_live_sources(platform_name))
        else:
            self._source_provider = source_provider
            self._live_provider = live_sources_provider
        self._probe_provider = probe_provider or (lambda source_id: probe_for_source(source_id, platform_name))
        self._reader = acquisition_reader or read_browser_timestamps
        self._clock = clock or now_utc_us
        self._source_paths = {}

    def sync_sources(self):
        """Register discovered browser and live source metadata without reading any history or input."""

        discovered = []
        try:
            discovered.extend(list(self._source_provider()))
        except Exception:
            pass
        if self._live_provider is not None:
            try:
                discovered.extend(list(self._live_provider()))
            except Exception:
                pass
        for source in discovered:
            descriptor = source.descriptor if hasattr(source, "descriptor") else source
            if hasattr(source, "path"):
                self._source_paths[descriptor.source_id] = source
            self.store.ensure_source(descriptor)
        return self.store.list_sources()

    def _annotated_sources(self):
        sources = self.sync_sources()
        configs = self.store.list_live_configs()
        for source in sources:
            source["is_live"] = str(source["family"]).endswith("_live")
            source["live_config"] = configs.get(source["source_id"])
            source["capability"] = None
            if source["is_live"]:
                try:
                    probe = self._probe_provider(source["source_id"])
                    capability = getattr(probe, "capability", None)
                    source["capability"] = capability() if callable(capability) else None
                except Exception:
                    source["capability"] = None
        return sources, configs

    def state(self):
        sources, _configs = self._annotated_sources()
        history = self.store.history_summary()
        live_runs = self.store.read_live_runs()
        return {
            "device_id": self.store.device_id,
            "schema_version": self.store.schema_version(),
            "server_time_utc_us": self._clock(),
            "server_time_utc": iso_from_utc_us(self._clock()),
            "sources": sources,
            "history": history,
            "attestation": self.store.attestation_state(),
            "storage": {"local_only": True, "retention": "all_stored_history"},
            "live_summary": {
                "tick_count": sum(run["tick_count"] for run in live_runs),
                "run_count": len(live_runs),
            },
            "capabilities": {
                "retrospective_browser_sources": True,
                "live_polling": True,
                "pairing_sync": False,
                "os_adapters": [s["family"] for s in sources if s["is_live"]],
            },
        }

    def configure_live(self, source_id, cadence_seconds, window_seconds=None):
        """Configure an explicit polling cadence and input-recency sampling window (seconds)."""

        sources, _configs = self._annotated_sources()
        source = next((item for item in sources if item["source_id"] == source_id), None)
        if source is None:
            raise KeyError("unknown source")
        if not source["is_live"]:
            raise ValueError("source is not a live sampling source")
        if window_seconds is None:
            window_seconds = cadence_seconds
        try:
            cadence_value = int(cadence_seconds)
            window_value = int(window_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("cadence and window must be integers") from exc
        if str(cadence_seconds).strip() != str(cadence_value) or str(window_seconds).strip() != str(window_value):
            raise ValueError("cadence and window must be integers")
        if not (1 <= cadence_value <= 3600 and 1 <= window_value <= 3600):
            raise ValueError("cadence and window must be between 1 and 3600 seconds")
        self.store.set_live_config(source_id, cadence_value, window_value)
        return self.store.get_live_config(source_id)

    def poll_live_once(self, now_utc_us=None, force=False, only_due=False):
        """Measure one live tick for each opted-in configured source from an injected/real probe."""

        sources, _configs = self._annotated_sources()
        now = self._clock() if now_utc_us is None else now_utc_us
        results = []
        for source in sources:
            if not source["is_live"]:
                continue
            source_id = source["source_id"]
            if source["consent"] != "enabled":
                results.append({"source_id": source_id, "label": source["label"], "status": "skipped", "reason": source["consent"]})
                continue
            config = self.store.get_live_config(source_id)
            if config is None:
                results.append({"source_id": source_id, "label": source["label"], "status": "skipped", "reason": "config_required"})
                continue
            cadence_us = config["cadence_seconds"] * US_PER_SECOND
            runs = self.store.read_live_runs(source_id=source_id)
            if runs and not force:
                last_run = runs[-1]
                last_tick = last_run["start_utc_us"] + (last_run["tick_count"] - 1) * last_run["cadence_seconds"] * US_PER_SECOND
                if now - last_tick < cadence_us:
                    results.append({"source_id": source_id, "label": source["label"], "status": "skipped", "reason": "not_due"})
                    continue
            try:
                probe = self._probe_provider(source_id)
                sample = probe.sample(now, config["window_seconds"])
                if not isinstance(sample, LiveSample) or sample.state not in LIVE_STATES:
                    sample = LiveSample("unavailable", None, "invalid_probe_result")
            except Exception:
                sample = LiveSample("unavailable", None, "probe_error")
            outcome = self.store.append_live_tick(
                source_id,
                sample.state,
                now,
                config["cadence_seconds"],
                config["window_seconds"],
                sample.observed_offset_minutes,
            )
            source_status = "ok" if sample.state in ("direct_input", "monitored_quiet") else "unavailable"
            self.store.set_source_status(
                source_id,
                source_status,
                sample.capability_code if sample.state == "unavailable" else None,
                acquired_utc_us=now,
                inserted=1 if outcome == "appended" else 0,
            )
            results.append(
                {
                    "source_id": source_id,
                    "label": source["label"],
                    "status": outcome,
                    "state": sample.state,
                    "capability_code": sample.capability_code,
                    "observed_offset_minutes": sample.observed_offset_minutes,
                    "timestamp_utc_us": now,
                }
            )
        return {"results": results, "server_time_utc_us": self._clock()}

    def live_tape(self, limit_ticks=72):
        """Return explicit sampling configuration plus recent lossless run/tape state; gaps stay gaps."""

        sources, _configs = self._annotated_sources()
        runs = self.store.read_live_runs()
        limit_ticks = max(1, min(int(limit_ticks), 500))
        selected = []
        remaining = limit_ticks
        for run in reversed(runs):
            if remaining <= 0:
                break
            take = min(run["tick_count"], remaining)
            cadence_us = run["cadence_seconds"] * US_PER_SECOND
            first_index = run["tick_count"] - take
            ticks = []
            for index in range(first_index, run["tick_count"]):
                ticks.append(
                    {
                        "source_id": run["source_id"],
                        "state": run["state"],
                        "timestamp_utc_us": run["start_utc_us"] + index * cadence_us,
                        "cadence_seconds": run["cadence_seconds"],
                        "window_seconds": run["window_seconds"],
                        "observed_offset_minutes": run["observed_offset_minutes"],
                    }
                )
            selected.extend(ticks)
            remaining -= take
        selected.sort(key=lambda item: (item["timestamp_utc_us"], item["source_id"]))
        # Insert explicit gap markers wherever consecutive ticks are not exact cadence successors (including pauses, app closure or cadence changes).
        tape = []
        previous = None
        for tick in selected:
            if previous is not None and tick["source_id"] == previous["source_id"]:
                expected = previous["timestamp_utc_us"] + previous["cadence_seconds"] * US_PER_SECOND
                if tick["timestamp_utc_us"] != expected:
                    tape.append(
                        {
                            "gap": True,
                            "source_id": tick["source_id"],
                            "after_utc_us": previous["timestamp_utc_us"],
                            "until_utc_us": tick["timestamp_utc_us"],
                        }
                    )
            tape.append(tick)
            previous = tick
        return {
            "sources": [s for s in sources if s["is_live"]],
            "runs": runs[-120:],
            "ticks": tape,
            "limit_ticks": limit_ticks,
        }

    def set_consent(self, source_id, action, attestation=None):
        self.sync_sources()
        mapping = {
            "enable": "enabled",
            "enabled": "enabled",
            "pause": "paused",
            "paused": "paused",
            "stop": "off",
            "off": "off",
        }
        if action not in mapping:
            raise ValueError("unsupported consent action")
        self.store.set_consent(source_id, mapping[action], attestation=attestation)
        return next(s for s in self.store.list_sources() if s["source_id"] == source_id)

    def refresh(self):
        """Run retrospective acquisition only for explicitly enabled sources."""

        self.sync_sources()
        results = []
        for source_row in self.store.list_sources():
            source_id = source_row["source_id"]
            if str(source_row["family"]).endswith("_live"):
                results.append(
                    {
                        "source_id": source_id,
                        "label": source_row["label"],
                        "status": "skipped",
                        "reason": "live_source",
                        "inserted": 0,
                        "duplicates": 0,
                        "invalid": 0,
                    }
                )
                continue
            if source_row["consent"] != "enabled":
                results.append(
                    {
                        "source_id": source_id,
                        "label": source_row["label"],
                        "status": "skipped",
                        "reason": source_row["consent"],
                        "inserted": 0,
                        "duplicates": 0,
                        "invalid": 0,
                    }
                )
                continue
            acquired_at = self._clock()
            source = self._source_paths.get(source_id)
            if source is None:
                self.store.record_acquisition(
                    source_id, "unavailable", "unavailable", acquired_utc_us=acquired_at
                )
                results.append(
                    {
                        "source_id": source_id,
                        "label": source_row["label"],
                        "status": "unavailable",
                        "error_code": "unavailable",
                        "inserted": 0,
                        "duplicates": 0,
                        "invalid": 0,
                    }
                )
                continue
            acquisition = self._reader(source, now_utc_us=acquired_at)
            if acquisition.status != "ok":
                code = acquisition.error_code or acquisition.status
                self.store.record_acquisition(
                    source_id, acquisition.status, code, acquired_utc_us=acquired_at
                )
                results.append(
                    {
                        "source_id": source_id,
                        "label": source_row["label"],
                        "status": acquisition.status,
                        "error_code": code,
                        "inserted": 0,
                        "duplicates": 0,
                        "invalid": acquisition.invalid_count,
                    }
                )
                continue
            inserted, duplicates, invalid = self.store.ingest_observations(
                source_id,
                source_row["evidence_kind"],
                acquisition.timestamps_utc_us,
                observed_offset_minutes=None,
                cadence_seconds=source_row["cadence_seconds"],
                acquired_utc_us=acquired_at,
            )
            invalid += acquisition.invalid_count
            self.store.record_acquisition(
                source_id,
                "ok",
                None,
                inserted=inserted,
                duplicates=duplicates,
                invalid=invalid,
                acquired_utc_us=acquired_at,
            )
            results.append(
                {
                    "source_id": source_id,
                    "label": source_row["label"],
                    "status": "ok",
                    "inserted": inserted,
                    "duplicates": duplicates,
                    "invalid": invalid,
                }
            )
        return {"results": results, "history": self.store.history_summary(), "server_time_utc_us": self._clock()}

    @staticmethod
    def _parse_date(value, name):
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError("{} must be YYYY-MM-DD".format(name))
        try:
            return _dt.date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("{} must be YYYY-MM-DD".format(name)) from exc

    @staticmethod
    def _validate_bin(bin_minutes):
        try:
            value = int(bin_minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError("bin must be 15, 30 or 60") from exc
        if value not in (15, 30, 60) or str(bin_minutes).strip() != str(value):
            raise ValueError("bin must be 15, 30 or 60")
        return value

    @staticmethod
    def _validate_offset(offset_minutes):
        try:
            value = int(offset_minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError("offset must be an integer number of minutes") from exc
        if str(offset_minutes).strip() != str(value):
            raise ValueError("offset must be an integer number of minutes")
        if value < -12 * 60 or value > 14 * 60:
            raise ValueError("offset out of range")
        return value

    @staticmethod
    def _offset_label(offset_minutes):
        sign = "+" if offset_minutes >= 0 else "-"
        absolute = abs(offset_minutes)
        return "UTC{}{:02d}:{:02d}".format(sign, absolute // 60, absolute % 60)

    def view(self, start, end, bin_minutes=30, offset_minutes=0):
        start_date = self._parse_date(start, "start")
        end_date = self._parse_date(end, "end")
        if end_date < start_date:
            raise ValueError("end must not precede start")
        bin_value = self._validate_bin(bin_minutes)
        offset = self._validate_offset(offset_minutes)
        epoch_date = _dt.date(1970, 1, 1)
        start_day = (start_date - epoch_date).days
        end_day = (end_date - epoch_date).days
        day_count = end_day - start_day + 1
        bins_per_day = 24 * 60 // bin_value
        bin_us = US_PER_DAY // bins_per_day
        offset_us = offset * US_PER_MINUTE
        start_utc = start_day * US_PER_DAY - offset_us
        end_utc = (end_day + 1) * US_PER_DAY - offset_us
        sources, _configs = self._annotated_sources()
        live_source_ids = [s["source_id"] for s in sources if s["is_live"]]
        days = []
        index_by_day = {}
        for i in range(day_count):
            date_value = start_date + _dt.timedelta(days=i)
            counts = {}
            for source in sources:
                counts[source["source_id"]] = [0] * bins_per_day
            day = {
                "date": date_value.isoformat(),
                "counts": counts,
                "live": {
                    source_id: {state: [0] * bins_per_day for state in LIVE_STATES}
                    for source_id in live_source_ids
                },
                "occupied_bins": 0,
            }
            days.append(day)
            index_by_day[date_value.isoformat()] = day
        observations = self.store.read_observations(
            start_utc, end_utc, columns=("timestamp_utc_us", "source_id", "evidence_kind")
        )
        for row in observations:
            local_us = row["timestamp_utc_us"] + offset_us
            day_index = local_us // US_PER_DAY
            date_key = (epoch_date + _dt.timedelta(days=day_index)).isoformat()
            day = index_by_day.get(date_key)
            if day is None:
                continue
            bin_index = (local_us - day_index * US_PER_DAY) // bin_us
            if 0 <= bin_index < bins_per_day:
                source_counts = day["counts"].setdefault(row["source_id"], [0] * bins_per_day)
                source_counts[bin_index] += 1
        live_runs = self.store.read_live_runs(start_utc, end_utc)
        live_ticks = self.store.expand_live_runs(live_runs, start_utc, end_utc)
        for tick in live_ticks:
            local_us = tick["timestamp_utc_us"] + offset_us
            day_index = local_us // US_PER_DAY
            date_key = (epoch_date + _dt.timedelta(days=day_index)).isoformat()
            day = index_by_day.get(date_key)
            if day is None:
                continue
            bin_index = (local_us - day_index * US_PER_DAY) // bin_us
            if 0 <= bin_index < bins_per_day:
                source_live = day["live"].setdefault(
                    tick["source_id"], {state: [0] * bins_per_day for state in LIVE_STATES}
                )
                source_live[tick["state"]][bin_index] += 1
        for day in days:
            union = [0] * bins_per_day
            for source_counts in day["counts"].values():
                for i, value in enumerate(source_counts):
                    if value:
                        union[i] = 1
            for source_live in day["live"].values():
                for state_counts in source_live.values():
                    for i, value in enumerate(state_counts):
                        if value:
                            union[i] = 1
            day["occupied_bins"] = sum(union)
        history = self.store.history_summary()
        return {
            "range": {"start": start_date.isoformat(), "end": end_date.isoformat(), "days": day_count},
            "bin_minutes": bin_value,
            "bins_per_day": bins_per_day,
            "display_offset_minutes": offset,
            "display_clock_label": self._offset_label(offset) + " (display only; not an observed source offset)",
            "days": days,
            "sources": sources,
            "history": history,
            "view_observation_count": len(observations),
            "view_live_tick_count": len(live_ticks),
        }

    def bin_details(self, date, bin_minutes, bin_index, offset_minutes=0):
        date_value = self._parse_date(date, "date")
        bin_value = self._validate_bin(bin_minutes)
        offset = self._validate_offset(offset_minutes)
        bins_per_day = 24 * 60 // bin_value
        try:
            index = int(bin_index)
        except (TypeError, ValueError) as exc:
            raise ValueError("bin index is invalid") from exc
        if str(bin_index).strip() != str(index) or index < 0 or index >= bins_per_day:
            raise ValueError("bin index out of range")
        epoch_date = _dt.date(1970, 1, 1)
        day_index = (date_value - epoch_date).days
        bin_us = US_PER_DAY // bins_per_day
        offset_us = offset * US_PER_MINUTE
        local_start = day_index * US_PER_DAY + index * bin_us
        start_utc = local_start - offset_us
        end_utc = start_utc + bin_us
        rows = self.store.read_observations(start_utc, end_utc)
        by_source = {}
        for row in rows:
            entry = by_source.setdefault(
                row["source_id"],
                {"source_id": row["source_id"], "evidence_kind": row["evidence_kind"], "timestamps": []},
            )
            entry["timestamps"].append(
                {
                    "timestamp_utc_us": row["timestamp_utc_us"],
                    "timestamp_utc": iso_from_utc_us(row["timestamp_utc_us"]),
                    "observed_offset_minutes": row["observed_offset_minutes"],
                }
            )
        live_runs = self.store.read_live_runs(start_utc, end_utc)
        live_ticks = self.store.expand_live_runs(live_runs, start_utc, end_utc)
        live_by_source = {}
        for tick in live_ticks:
            entry = live_by_source.setdefault(
                tick["source_id"],
                {
                    "source_id": tick["source_id"],
                    "counts": {state: 0 for state in LIVE_STATES},
                    "timestamps": [],
                },
            )
            entry["counts"][tick["state"]] += 1
            entry["timestamps"].append(
                {
                    "state": tick["state"],
                    "timestamp_utc_us": tick["timestamp_utc_us"],
                    "timestamp_utc": iso_from_utc_us(tick["timestamp_utc_us"]),
                    "observed_offset_minutes": tick["observed_offset_minutes"],
                    "cadence_seconds": tick["cadence_seconds"],
                    "window_seconds": tick["window_seconds"],
                }
            )
        start_local_minutes = index * bin_value
        end_local_minutes = start_local_minutes + bin_value
        return {
            "date": date_value.isoformat(),
            "bin_minutes": bin_value,
            "bin_index": index,
            "display_offset_minutes": offset,
            "display_start_minutes": start_local_minutes,
            "display_end_minutes": end_local_minutes,
            "utc_start": iso_from_utc_us(start_utc),
            "utc_end": iso_from_utc_us(end_utc),
            "sources": [by_source[key] for key in sorted(by_source)],
            "live_sources": [live_by_source[key] for key in sorted(live_by_source)],
        }

    def export(self, fmt="json"):
        document = self.store.export_document()
        if fmt == "json":
            return "json", document
        if fmt == "csv":
            buffer = io.StringIO()
            fields = [
                "device_id",
                "source_id",
                "evidence_kind",
                "timestamp_utc",
                "timestamp_utc_us",
                "observed_offset_minutes",
                "cadence_seconds",
                "acquired_utc_us",
            ]
            writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for row in document["observations"]:
                writer.writerow({name: row.get(name) for name in fields})
            return "csv", buffer.getvalue()
        raise ValueError("unsupported export format")
