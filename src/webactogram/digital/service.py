"""Application service joining acquisition adapters, the local store and derived views."""

from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import hmac
import io
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import List, Optional

from .qr import qr_svg
from .lan import (
    LAN_SHARE_DEFAULT_TTL_SECONDS,
    LanRejected,
    LanShareManager,
    claim_pair_lan,
    push_sync_lan,
    validate_lan_base_url,
)

from .browser_sources import discover_browser_sources, read_browser_timestamps
from .live import LiveSample, default_live_sources, probe_for_source
from .model import EVIDENCE_DIRECT_INPUT, OBSERVATION_FIELDS, US_PER_DAY, US_PER_MINUTE, US_PER_SECOND
from .store import LIVE_STATES, iso_from_utc_us, now_utc_us


class PairAuthError(Exception):
    """Pairing credentials are missing, malformed, stale or do not match a paired device."""


class PairReplayError(Exception):
    """A sync request identifier was already seen for this pair."""


PAIR_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIR_INVITE_TTL_US = 5 * 60 * 1_000_000
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def validate_loopback_base_url(value):
    """Allow only explicit loopback http URLs; no LAN/TLS exposure is silently enabled."""

    if not isinstance(value, str) or len(value) > 200:
        raise ValueError("invalid loopback URL")
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme != "http" or parsed.username is not None or parsed.password is not None:
        raise ValueError("only plain loopback http URLs are supported in this build")
    if parsed.hostname not in LOOPBACK_HOSTS or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("only loopback URLs without paths are supported in this build")
    if parsed.port is None or not (1 <= parsed.port <= 65535):
        raise ValueError("loopback URL must include a port")
    host = "[::1]" if parsed.hostname == "::1" else parsed.hostname
    return "http://{}:{}".format(host, parsed.port)


def _pair_code_hash(code):
    return hashlib.sha256(str(code).encode("utf-8")).hexdigest()


def validate_peer_base_url(value):
    """Loopback http is allowed only on loopback; non-loopback peers must use encrypted wa-lan URLs."""

    if isinstance(value, str) and value.strip().startswith("wa-lan://"):
        return validate_lan_base_url(value)
    return validate_loopback_base_url(value)


def _pair_payload(code, base_url):
    parsed = urllib.parse.urlsplit(base_url)
    scheme = "wa-lan" if parsed.scheme == "wa-lan" else "wa-pair"
    return "{}://{}:{}/{}".format(scheme, parsed.hostname, parsed.port, code)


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
        self._peer_timeout = 5.0
        self.lan_manager = LanShareManager(self)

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
        known_ids = {item["source_id"] for item in sources}
        for extra in self.store.extra_synced_sources():
            if extra["source_id"] in known_ids:
                continue
            is_live_remote = extra["source_id"].startswith("live:")
            sources.append(
                {
                    "source_id": extra["source_id"],
                    "label": extra["source_id"] + " (synced)",
                    "family": "synced_live" if is_live_remote else "synced_browser",
                    "evidence_kind": extra["evidence_kind"],
                    "cadence_seconds": None,
                    "capability_note": "Synced timestamps from a paired device; provenance stays per device and same-bin events are not called simultaneous.",
                    "consent": "synced",
                    "status": "synced",
                    "error_code": None,
                    "last_acquired_utc_us": None,
                    "last_inserted": 0,
                    "last_duplicates": 0,
                    "first_observation_utc_us": None,
                    "last_observation_utc_us": None,
                    "observation_count": extra["count"],
                    "is_live": is_live_remote,
                    "live_config": None,
                    "capability": None,
                }
            )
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
            "pairs": self._public_pairs(),
            "paired_devices": self.store.device_summaries(),
            "lan_share": self.lan_status(),
            "pairing": self._pairing_capabilities(),
            "live_summary": {
                "tick_count": sum(run["tick_count"] for run in live_runs),
                "run_count": len(live_runs),
            },
            "capabilities": {
                "retrospective_browser_sources": True,
                "live_polling": True,
                "pairing_sync": True,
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
                        "device_id": run["device_id"],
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

    def attest_sole_user(self, choice="sole"):
        if choice != "sole":
            raise ValueError("shared or family devices cannot be attested for sole-user collection")
        self.store.attest_sole_user()
        return self.store.attestation_state()

    def set_consent(self, source_id, action):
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
        self.store.set_consent(source_id, mapping[action])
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
                    "device_id": row["device_id"],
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
            device_id = None
            for run in live_runs:
                if run["source_id"] == tick["source_id"] and run["start_utc_us"] <= tick["timestamp_utc_us"] < run["start_utc_us"] + run["tick_count"] * run["cadence_seconds"] * US_PER_SECOND:
                    device_id = run["device_id"]
                    break
            entry["timestamps"].append(
                {
                    "device_id": device_id,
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

    # ---------- Explicit pairing and local-first loopback sync ----------
    def _public_pairs(self):
        return [
            {
                "pair_id": pair["pair_id"],
                "peer_device_id": pair["peer_device_id"],
                "peer_label": pair["peer_label"],
                "peer_base_url": pair["peer_base_url"],
                "last_sync_utc_us": pair["last_sync_utc_us"],
                "last_sync_status": pair["last_sync_status"],
                "last_imported": pair["last_imported"],
                "last_exported": pair["last_exported"],
            }
            for pair in self.store.list_pairs()
        ]

    def _pairing_capabilities(self):
        lan = self.lan_status()
        return {
            "loopback_only": not lan.get("active", False),
            "lan_exposure": bool(lan.get("active", False)),
            "transport_security": lan.get("security", "loopback HTTP only"),
            "invite_ttl_seconds": 300,
            "lan_share": lan,
        }

    def lan_status(self):
        return self.lan_manager.status()

    def enable_lan_share(self, host=None, ttl_seconds=LAN_SHARE_DEFAULT_TTL_SECONDS):
        return self.lan_manager.enable(host=host, ttl_seconds=ttl_seconds)

    def disable_lan_share(self):
        return self.lan_manager.disable()

    def active_lan_base_url(self):
        return self.lan_manager.active_base_url()

    def pairing_status(self):
        devices = self.store.device_summaries()
        capabilities = self._pairing_capabilities()
        return {
            "device_id": self.store.device_id,
            "pairs": self._public_pairs(),
            "paired_devices": devices,
            "loopback_only": capabilities["loopback_only"],
            "lan_exposure": capabilities["lan_exposure"],
            "transport_security": capabilities["transport_security"],
            "invite_ttl_seconds": 300,
            "lan_share": capabilities["lan_share"],
        }

    def create_invite(self, base_url):
        """Explicit invite creation: short-lived single-use 16-character code hashed at rest; raw code shown once."""

        base_url = validate_peer_base_url(base_url)
        transport = "lan" if base_url.startswith("wa-lan://") else "loopback"
        now = self._clock()
        code = "".join(secrets.choice(PAIR_CODE_ALPHABET) for _ in range(16))
        expires = now + PAIR_INVITE_TTL_US
        self.store.create_invite(_pair_code_hash(code), expires, created_utc_us=now)
        payload = _pair_payload(code, base_url)
        return {
            "url": base_url,
            "transport": transport,
            "security": "authenticated X25519 + ChaCha20/HMAC encrypted LAN transport" if transport == "lan" else "loopback HTTP only",
            "code": code,
            "expires_utc_us": expires,
            "ttl_seconds": 300,
            "payload": payload,
            "qr_svg": qr_svg(payload),
        }

    def accept_pairing(self, code, joiner_device_id, joiner_base_url):
        """Accept and consume a short-lived invite from a loopback request; returns the narrow pair credential once."""

        if not isinstance(code, str) or not (4 <= len(code) <= 32) or any(ch not in PAIR_CODE_ALPHABET for ch in code):
            raise ValueError("invalid, expired or used pairing code")
        return self.accept_pairing_by_hash(_pair_code_hash(code), joiner_device_id, joiner_base_url)

    def accept_pairing_by_hash(self, code_hash, joiner_device_id, joiner_base_url, lan_transport=False):
        """Consume a verified invite hash (loopback HTTP or authenticated LAN transport) and create the pair."""

        if not isinstance(code_hash, str) or len(code_hash) != 64:
            raise ValueError("invalid pairing verifier")
        if not isinstance(joiner_device_id, str) or len(joiner_device_id) > 64 or not joiner_device_id.startswith("dev_"):
            raise ValueError("invalid peer device identifier")
        if lan_transport:
            # LAN-origin pairing must never store a loopback peer URL, otherwise later sync would leak the pair token/history to localhost.
            if not isinstance(joiner_base_url, str) or not joiner_base_url.startswith("wa-lan://"):
                raise ValueError("LAN pairing requires a non-loopback encrypted wa-lan:// peer URL")
            joiner_base_url = validate_lan_base_url(joiner_base_url)
        else:
            joiner_base_url = validate_peer_base_url(joiner_base_url)
        if joiner_device_id == self.store.device_id:
            raise ValueError("cannot pair a device with itself")
        now = self._clock()
        if not self.store.consume_invite(code_hash, now_us=now):
            raise ValueError("invalid, expired or used pairing code")
        pair_id = "pair_" + secrets.token_hex(8)
        token = secrets.token_urlsafe(32)
        label = "Paired device " + joiner_device_id[-4:]
        self.store.add_pair(pair_id, joiner_device_id, joiner_base_url, token, label, created_utc_us=now)
        return {
            "pair_id": pair_id,
            "pair_token": token,
            "peer_device_id": self.store.device_id,
            "peer_label": label,
        }

    def claim_invite(self, inviter_url, code, own_base_url, own_lan_base_url=None):
        """Claim a peer invite via loopback HTTP or authenticated encrypted wa-lan transport; store pair and first sync."""

        inviter_url = validate_peer_base_url(inviter_url)
        own_base_url = validate_loopback_base_url(own_base_url)
        own_peer_base = validate_peer_base_url(own_lan_base_url) if own_lan_base_url else own_base_url
        if not isinstance(code, str) or not (4 <= len(code) <= 32):
            raise ValueError("pairing URL and short code are required")
        normalised_code = code.strip().upper()
        if inviter_url.startswith("wa-lan://"):
            if not own_lan_base_url:
                raise ValueError("enable local-network sharing on this device too before joining a LAN invite")
            try:
                data = claim_pair_lan(inviter_url, normalised_code, self.store.device_id, own_peer_base, timeout=self._peer_timeout)
            except LanRejected as exc:
                raise ValueError("pairing rejected: " + str(exc)) from exc
            except Exception as exc:
                raise ValueError("inviting device is offline or unreachable") from exc
        else:
            body = json.dumps(
                {"code": normalised_code, "device_id": self.store.device_id, "base_url": own_peer_base}
            ).encode("utf-8")
            request = urllib.request.Request(
                inviter_url + "/api/pair/claim",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self._peer_timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                try:
                    error_body = json.loads(exc.read().decode("utf-8"))
                    message = error_body.get("error", "pairing rejected")
                except Exception:
                    message = "pairing rejected"
                raise ValueError(message) from exc
            except Exception as exc:
                raise ValueError("inviting device is offline or unreachable") from exc
        pair_id = data.get("pair_id")
        token = data.get("pair_token")
        peer_device_id = data.get("peer_device_id")
        if not all(isinstance(value, str) and value for value in (pair_id, token, peer_device_id)):
            raise ValueError("malformed pairing response")
        label = "Paired device " + peer_device_id[-4:]
        self.store.add_pair(pair_id, peer_device_id, inviter_url, token, label, created_utc_us=self._clock())
        sync_result = self.sync_peer(pair_id)
        return {"pair_id": pair_id, "sync": sync_result, "pairs": self._public_pairs()}

    @staticmethod
    def _imported_delta(imported):
        return (
            imported.get("observations_inserted", 0)
            + imported.get("live_runs_inserted", 0)
            + imported.get("live_runs_extended", 0)
        )

    def _sync_exchange_page(self, pair, page, pull_obs_offset, pull_live_offset):
        request_id = secrets.token_hex(12)
        timestamp = str(self._clock())
        if str(pair["peer_base_url"]).startswith("wa-lan://"):
            return push_sync_lan(
                pair["peer_base_url"], pair["pair_token"], pair["pair_id"],
                request_id, timestamp, page, timeout=max(self._peer_timeout, 20.0),
                pull_obs_offset=pull_obs_offset, pull_live_offset=pull_live_offset,
            )
        body = json.dumps(page, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(
            pair["peer_base_url"].rstrip("/") + "/api/sync/push",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-WA-Pair-Id": pair["pair_id"],
                "X-WA-Pair-Token": pair["pair_token"],
                "X-WA-Request-Id": request_id,
                "X-WA-Timestamp": timestamp,
                "X-WA-Pull-Obs-Offset": str(pull_obs_offset),
                "X-WA-Pull-Live-Offset": str(pull_live_offset),
            },
        )
        with urllib.request.urlopen(request, timeout=self._peer_timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def sync_peer(self, pair_id=None):
        """Resumable bounded-page bidirectional sync; offline leaves local data intact and partial pages dedupe on retry."""

        if pair_id is not None:
            pair = self.store.get_pair(pair_id)
            if pair is None:
                raise KeyError("unknown pair")
            pairs = [pair]
        else:
            pairs = self.store.list_pairs()
        results = []
        for pair in pairs:
            totals = self.store.local_sync_totals()
            send_obs = send_live = 0
            recv_obs = recv_live = 0
            remote_obs_total = remote_live_total = None
            imported_count = 0
            exported_count = 0
            aggregated = {
                "observations_inserted": 0,
                "observations_duplicates": 0,
                "live_runs_inserted": 0,
                "live_runs_duplicates": 0,
                "live_runs_extended": 0,
            }
            final_status = "ok"
            while True:
                try:
                    local_page = self.store.local_sync_page(send_obs, send_live)
                    reply = self._sync_exchange_page(pair, {k: local_page[k] for k in ("device_id", "observations", "live_runs")}, recv_obs, recv_live)
                except urllib.error.HTTPError as exc:
                    if exc.code in (401, 403):
                        final_status = "auth_rejected"
                    elif exc.code == 409:
                        final_status = "replay_rejected"
                    elif exc.code == 400:
                        final_status = "peer_rejected"
                    else:
                        final_status = "peer_error"
                    break
                except LanRejected as exc:
                    final_status = "replay_rejected" if str(exc) == "replayed" else ("auth_rejected" if str(exc) == "unauthorized" else "peer_rejected")
                    break
                except Exception:
                    final_status = "offline"
                    break
                remote_payload = reply.get("payload") if isinstance(reply, dict) else None
                if not isinstance(remote_payload, dict) or remote_payload.get("device_id") != pair["peer_device_id"]:
                    final_status = "peer_mismatch"
                    break
                try:
                    imported = self.store.import_sync_payload(remote_payload)
                except ValueError:
                    final_status = "peer_rejected"
                    break
                for key in aggregated:
                    aggregated[key] += imported.get(key, 0)
                imported_count += self._imported_delta(imported)
                sent_obs = len(local_page["observations"])
                sent_live = len(local_page["live_runs"])
                got_obs = len(remote_payload.get("observations", []))
                got_live = len(remote_payload.get("live_runs", []))
                send_obs += sent_obs
                send_live += sent_live
                recv_obs += got_obs
                recv_live += got_live
                exported_count += sent_obs + sent_live
                page_info = reply.get("page") if isinstance(reply, dict) else None
                if isinstance(page_info, dict):
                    remote_obs_total = int(page_info.get("obs_total", recv_obs))
                    remote_live_total = int(page_info.get("live_total", recv_live))
                else:
                    remote_obs_total = recv_obs if got_obs == 0 else max(remote_obs_total or 0, recv_obs)
                    remote_live_total = recv_live if got_live == 0 else max(remote_live_total or 0, recv_live)
                local_done = send_obs >= totals["observations"] and send_live >= totals["live_runs"]
                remote_done = recv_obs >= remote_obs_total and recv_live >= remote_live_total
                if local_done and remote_done:
                    break
                if sent_obs == 0 and sent_live == 0 and got_obs == 0 and got_live == 0:
                    break
            self.store.update_pair_sync(pair["pair_id"], final_status, imported=imported_count, exported=exported_count, at=self._clock())
            results.append(
                {
                    "pair_id": pair["pair_id"],
                    "peer_label": pair["peer_label"],
                    "status": final_status,
                    "error_code": final_status if final_status != "ok" else None,
                    "imported": imported_count,
                    "exported": exported_count,
                    "details": aggregated,
                }
            )
        return {"results": results, "pairs": self._public_pairs(), "paired_devices": self.store.device_summaries()}

    def receive_sync_push(self, pair_id, pair_token, request_id, timestamp, payload, pull_obs_offset=0, pull_live_offset=0):
        """Authenticate an incoming bounded page, reject replays, validate allowlist and return a bounded local page."""

        if not isinstance(pair_id, str) or not isinstance(pair_token, str):
            raise PairAuthError("missing pairing credentials")
        pair = self.store.get_pair(pair_id)
        if pair is None or not hmac.compare_digest(str(pair_token), str(pair["pair_token"])):
            raise PairAuthError("invalid pairing credentials")
        if not isinstance(request_id, str) or len(request_id) < 16 or len(request_id) > 64 or any(ch not in "0123456789abcdef" for ch in request_id):
            raise PairAuthError("invalid request identifier")
        try:
            timestamp_value = int(str(timestamp))
        except (TypeError, ValueError) as exc:
            raise PairAuthError("invalid request timestamp") from exc
        now = self._clock()
        if abs(now - timestamp_value) > 300_000_000:
            raise PairAuthError("stale request timestamp")
        if not self.store.remember_request(pair_id, request_id, now_us=now):
            raise PairReplayError("replayed sync request")
        if not isinstance(payload, dict) or payload.get("device_id") != pair["peer_device_id"]:
            raise ValueError("sync device does not match paired peer")
        imported = self.store.import_sync_payload(payload)
        local_page = self.store.local_sync_page(pull_obs_offset, pull_live_offset)
        page_payload = {
            "device_id": local_page["device_id"],
            "observations": local_page["observations"],
            "live_runs": local_page["live_runs"],
        }
        exported_count = len(page_payload["observations"]) + len(page_payload["live_runs"])
        self.store.update_pair_sync(
            pair_id,
            "ok",
            imported=self._imported_delta(imported),
            exported=exported_count,
            at=now,
        )
        return {
            "device_id": self.store.device_id,
            "imported": imported,
            "payload": page_payload,
            "page": local_page["page"],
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
