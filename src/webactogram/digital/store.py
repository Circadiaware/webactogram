"""Persistent local SQLite store for immutable timestamp-only observations."""

from __future__ import annotations

import datetime as _dt
import secrets
import sqlite3
import time
import os
from pathlib import Path
from contextlib import contextmanager
from typing import Iterable, List, Optional, Tuple

from .model import (
    CONSENT_STATES,
    EVIDENCE_KINDS,
    OBSERVATION_FIELDS,
    US_PER_DAY,
    SourceDescriptor,
    is_valid_timestamp_utc_us,
    validate_observed_offset,
)

SCHEMA_VERSION = "1"


def now_utc_us():
    """Return the current UTC time in integer microseconds."""

    return time.time_ns() // 1000


def iso_from_utc_us(timestamp_utc_us):
    """Format UTC microseconds as an ISO-8601 Z string without any timezone guess."""

    seconds, micros = divmod(int(timestamp_utc_us), 1_000_000)
    moment = _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc) + _dt.timedelta(seconds=seconds, microseconds=micros)
    return moment.strftime("%Y-%m-%dT%H:%M:%S") + ".{:06d}Z".format(micros)


class ActogramStore:
    """Offline SQLite store with immutable observation rows.

    Observations are keyed by pseudonymous device, logical source, evidence kind and UTC timestamp, so repeated or overlapping acquisitions are idempotent without deleting provenance. No method updates or deletes an observation; SQLite triggers enforce that boundary too.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _open(self):
        """Open a connection, commit on success and always close it."""
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _initialize(self):
        with self._open() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sources (
                    source_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    family TEXT NOT NULL,
                    evidence_kind TEXT NOT NULL,
                    cadence_seconds INTEGER,
                    capability_note TEXT NOT NULL DEFAULT '',
                    consent TEXT NOT NULL DEFAULT 'off',
                    status TEXT NOT NULL DEFAULT 'not_collected',
                    error_code TEXT,
                    last_acquired_utc_us INTEGER,
                    last_inserted INTEGER NOT NULL DEFAULT 0,
                    last_duplicates INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS observations (
                    device_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    evidence_kind TEXT NOT NULL,
                    timestamp_utc_us INTEGER NOT NULL,
                    observed_offset_minutes INTEGER,
                    cadence_seconds INTEGER,
                    acquired_utc_us INTEGER NOT NULL,
                    PRIMARY KEY (device_id, source_id, evidence_kind, timestamp_utc_us)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS idx_observations_time ON observations(timestamp_utc_us);
                CREATE INDEX IF NOT EXISTS idx_observations_source_time ON observations(source_id, timestamp_utc_us);
                CREATE TABLE IF NOT EXISTS coverage (
                    device_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    evidence_kind TEXT NOT NULL,
                    start_utc_us INTEGER NOT NULL,
                    end_utc_us INTEGER NOT NULL,
                    cadence_seconds INTEGER,
                    acquired_utc_us INTEGER NOT NULL,
                    PRIMARY KEY (device_id, source_id, evidence_kind, start_utc_us, end_utc_us)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at_utc_us INTEGER NOT NULL,
                    source_id TEXT,
                    action TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    inserted INTEGER NOT NULL DEFAULT 0,
                    duplicates INTEGER NOT NULL DEFAULT 0,
                    invalid INTEGER NOT NULL DEFAULT 0
                );
                CREATE TRIGGER IF NOT EXISTS observations_no_update
                BEFORE UPDATE ON observations
                BEGIN
                    SELECT RAISE(ABORT, 'observations are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS observations_no_delete
                BEFORE DELETE ON observations
                BEGIN
                    SELECT RAISE(ABORT, 'observations are immutable');
                END;
                """
            )
            if self._get_meta(conn, "schema_version") is None:
                conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)", (SCHEMA_VERSION,))
            if self._get_meta(conn, "device_id") is None:
                conn.execute("INSERT INTO meta(key, value) VALUES('device_id', ?)", ("dev_" + secrets.token_hex(8),))

    @staticmethod
    def _get_meta(conn, key):
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else row["value"]

    @property
    def device_id(self):
        with self._open() as conn:
            return self._get_meta(conn, "device_id")

    def schema_version(self):
        with self._open() as conn:
            return self._get_meta(conn, "schema_version")

    def ensure_source(self, descriptor: SourceDescriptor):
        """Register or update allowlisted source metadata without changing consent/status."""

        if not isinstance(descriptor, SourceDescriptor):
            raise TypeError("descriptor must be a SourceDescriptor")
        with self._open() as conn:
            conn.execute(
                """
                INSERT INTO sources(source_id, label, family, evidence_kind, cadence_seconds, capability_note)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    label=excluded.label,
                    family=excluded.family,
                    evidence_kind=excluded.evidence_kind,
                    cadence_seconds=excluded.cadence_seconds,
                    capability_note=excluded.capability_note
                """,
                (
                    descriptor.source_id,
                    descriptor.label,
                    descriptor.family,
                    descriptor.evidence_kind,
                    descriptor.cadence_seconds,
                    descriptor.capability_note,
                ),
            )

    def set_consent(self, source_id, consent):
        """Set explicit opt-in state: off, enabled or paused. Does not delete history."""

        if consent not in CONSENT_STATES:
            raise ValueError("unsupported consent state")
        with self._open() as conn:
            cursor = conn.execute("UPDATE sources SET consent=? WHERE source_id=?", (consent, source_id))
            if cursor.rowcount == 0:
                raise KeyError("unknown source")
            conn.execute(
                "INSERT INTO audit_events(at_utc_us, source_id, action, outcome) VALUES(?, ?, ?, ?)",
                (now_utc_us(), source_id, "consent", consent),
            )

    def list_sources(self):
        with self._open() as conn:
            rows = conn.execute(
                """
                SELECT s.source_id, s.label, s.family, s.evidence_kind, s.cadence_seconds,
                       s.capability_note, s.consent, s.status, s.error_code,
                       s.last_acquired_utc_us, s.last_inserted, s.last_duplicates,
                       MIN(o.timestamp_utc_us) AS first_observation_utc_us,
                       MAX(o.timestamp_utc_us) AS last_observation_utc_us,
                       COUNT(o.timestamp_utc_us) AS observation_count
                FROM sources s
                LEFT JOIN observations o
                  ON o.source_id = s.source_id AND o.device_id = ?
                GROUP BY s.source_id
                ORDER BY s.label COLLATE NOCASE, s.source_id
                """,
                (self.device_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def ingest_observations(
        self,
        source_id,
        evidence_kind,
        timestamps_utc_us: Iterable[int],
        observed_offset_minutes=None,
        cadence_seconds=None,
        acquired_utc_us=None,
    ) -> Tuple[int, int, int]:
        """Append immutable timestamp-only observations. Returns (inserted, duplicates, invalid)."""

        if evidence_kind not in EVIDENCE_KINDS:
            raise ValueError("unsupported evidence kind")
        offset = validate_observed_offset(observed_offset_minutes)
        if cadence_seconds is not None and (
            isinstance(cadence_seconds, bool) or not isinstance(cadence_seconds, int) or cadence_seconds <= 0
        ):
            raise ValueError("cadence_seconds must be a positive integer or None")
        acquired = now_utc_us() if acquired_utc_us is None else acquired_utc_us
        device = self.device_id
        inserted = 0
        duplicates = 0
        invalid = 0
        distinct = set()
        for value in timestamps_utc_us:
            if not is_valid_timestamp_utc_us(value, now_utc_us()):
                invalid += 1
                continue
            distinct.add(value)
        with self._open() as conn:
            source = conn.execute("SELECT evidence_kind FROM sources WHERE source_id=?", (source_id,)).fetchone()
            if source is None:
                raise KeyError("unknown source")
            for value in sorted(distinct):
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO observations(
                        device_id, source_id, evidence_kind, timestamp_utc_us,
                        observed_offset_minutes, cadence_seconds, acquired_utc_us
                    ) VALUES(?, ?, ?, ?, ?, ?, ?)
                    """,
                    (device, source_id, evidence_kind, value, offset, cadence_seconds, acquired),
                )
                if cursor.rowcount == 1:
                    inserted += 1
                else:
                    duplicates += 1
        return inserted, duplicates, invalid

    def record_acquisition(
        self,
        source_id,
        status,
        error_code=None,
        inserted=0,
        duplicates=0,
        invalid=0,
        acquired_utc_us=None,
    ):
        """Persist categorical acquisition outcome without paths or content."""

        at = now_utc_us() if acquired_utc_us is None else acquired_utc_us
        with self._open() as conn:
            conn.execute(
                """
                UPDATE sources
                SET status=?, error_code=?, last_acquired_utc_us=?,
                    last_inserted=?, last_duplicates=?
                WHERE source_id=?
                """,
                (status, error_code, at, inserted, duplicates, source_id),
            )
            conn.execute(
                """
                INSERT INTO audit_events(at_utc_us, source_id, action, outcome, inserted, duplicates, invalid)
                VALUES(?, ?, 'refresh', ?, ?, ?, ?)
                """,
                (at, source_id, status if error_code is None else error_code, inserted, duplicates, invalid),
            )

    def add_coverage(self, source_id, evidence_kind, start_utc_us, end_utc_us, cadence_seconds=None, acquired_utc_us=None):
        """Record an explicit observed coverage span, never derived from missing timestamps."""

        if evidence_kind not in EVIDENCE_KINDS:
            raise ValueError("unsupported evidence kind")
        if start_utc_us >= end_utc_us:
            raise ValueError("coverage start must precede end")
        at = now_utc_us() if acquired_utc_us is None else acquired_utc_us
        with self._open() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO coverage(
                    device_id, source_id, evidence_kind, start_utc_us, end_utc_us, cadence_seconds, acquired_utc_us
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (self.device_id, source_id, evidence_kind, start_utc_us, end_utc_us, cadence_seconds, at),
            )

    def read_observations(self, start_utc_us=None, end_utc_us=None, columns=None):
        """Read observations in chronological order, optionally bounded for display views."""

        requested = list(OBSERVATION_FIELDS) if columns is None else list(columns)
        unknown = [name for name in requested if name not in OBSERVATION_FIELDS]
        if unknown:
            raise ValueError("unsafe observation column requested")
        clauses = []
        params = []
        if start_utc_us is not None:
            clauses.append("timestamp_utc_us >= ?")
            params.append(int(start_utc_us))
        if end_utc_us is not None:
            clauses.append("timestamp_utc_us < ?")
            params.append(int(end_utc_us))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = "SELECT " + ", ".join(requested) + " FROM observations" + where + " ORDER BY timestamp_utc_us, source_id"
        with self._open() as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def history_summary(self):
        with self._open() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS observation_count,
                       MIN(timestamp_utc_us) AS first_observation_utc_us,
                       MAX(timestamp_utc_us) AS last_observation_utc_us,
                       COUNT(DISTINCT source_id) AS source_count
                FROM observations
                WHERE device_id = ?
                """,
                (self.device_id,),
            ).fetchone()
            return dict(row)

    def audit_events(self, limit=100):
        with self._open() as conn:
            rows = conn.execute(
                "SELECT at_utc_us, source_id, action, outcome, inserted, duplicates, invalid FROM audit_events ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(row) for row in rows]

    def export_document(self):
        """Full allowlisted observation export; views never limit or rewrite this payload."""

        generated = now_utc_us()
        observations = []
        for row in self.read_observations():
            item = {name: row[name] for name in OBSERVATION_FIELDS}
            item["timestamp_utc"] = iso_from_utc_us(row["timestamp_utc_us"])
            observations.append(item)
        return {
            "schema": "webactogram.digital.observations.v1",
            "schema_version": SCHEMA_VERSION,
            "generated_at_utc_us": generated,
            "generated_at_utc": iso_from_utc_us(generated),
            "device_id": self.device_id,
            "scope": "all_stored_observations",
            "sources": [
                {
                    "source_id": s["source_id"],
                    "label": s["label"],
                    "family": s["family"],
                    "evidence_kind": s["evidence_kind"],
                    "cadence_seconds": s["cadence_seconds"],
                    "consent": s["consent"],
                }
                for s in self.list_sources()
            ],
            "observations": observations,
        }


def default_data_dir(env=None, platform_name=None):
    """Per-user local data directory, overridable for tests/portable setups."""

    env = os.environ if env is None else env
    override = env.get("WEBACTOGRAM_DATA_DIR")
    if override:
        return Path(override)
    system = os.name if platform_name is None else platform_name
    home = Path.home()
    if system == "nt" or system == "win32":
        base = env.get("LOCALAPPDATA")
        root = Path(base) if base else home / "AppData" / "Local"
        return root / "WebActogram" / "Digital"
    if system == "darwin":
        return home / "Library" / "Application Support" / "WebActogram" / "Digital"
    base = env.get("XDG_DATA_HOME")
    root = Path(base) if base else home / ".local" / "share"
    return root / "webactogram" / "digital"
