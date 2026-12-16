"""Application service joining acquisition adapters, the local store and derived views."""

from __future__ import annotations

import csv
import datetime as _dt
import io
from typing import List, Optional

from .browser_sources import discover_browser_sources, read_browser_timestamps
from .model import OBSERVATION_FIELDS, US_PER_DAY, US_PER_MINUTE
from .store import iso_from_utc_us, now_utc_us


class DigitalActogramService:
    """Production data path: opt-in acquisition -> immutable store -> derived view/export."""

    def __init__(self, store, source_provider=None, acquisition_reader=None, clock=None):
        self.store = store
        self._source_provider = source_provider or discover_browser_sources
        self._reader = acquisition_reader or read_browser_timestamps
        self._clock = clock or now_utc_us
        self._source_paths = {}

    def sync_sources(self):
        """Register discovered source metadata in memory/store without reading any history."""

        try:
            discovered = list(self._source_provider())
        except Exception:
            discovered = []
        for source in discovered:
            descriptor = source.descriptor
            self._source_paths[descriptor.source_id] = source
            self.store.ensure_source(descriptor)
        return self.store.list_sources()

    def state(self):
        sources = self.sync_sources()
        history = self.store.history_summary()
        return {
            "device_id": self.store.device_id,
            "schema_version": self.store.schema_version(),
            "server_time_utc_us": self._clock(),
            "server_time_utc": iso_from_utc_us(self._clock()),
            "sources": sources,
            "history": history,
            "storage": {"local_only": True, "retention": "all_stored_history"},
            "capabilities": {
                "retrospective_browser_sources": True,
                "live_polling": False,
                "pairing_sync": False,
                "os_adapters": [],
            },
        }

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
        sources = self.store.list_sources()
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
        for day in days:
            union = [0] * bins_per_day
            for source_counts in day["counts"].values():
                for i, value in enumerate(source_counts):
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
