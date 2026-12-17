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

SCHEMA_VERSION = "4"
SOLE_USER_ATTESTATION = "sole_user_v1"
SYNC_PAGE_OBSERVATIONS = 1500
SYNC_PAGE_LIVE_RUNS = 1000
LIVE_STATES = ("direct_input", "monitored_quiet", "unavailable")
SYNC_OBSERVATION_FIELDS = (
    "device_id", "source_id", "evidence_kind", "timestamp_utc_us",
    "observed_offset_minutes", "cadence_seconds", "acquired_utc_us",
)
SYNC_LIVE_RUN_FIELDS = (
    "device_id", "source_id", "state", "cadence_seconds", "window_seconds",
    "observed_offset_minutes", "start_utc_us", "tick_count", "acquired_utc_us",
)


class AttestationRequired(ValueError):
    """Raised when collection enablement lacks the recorded sole-user attestation."""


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
        self._harden_posix_permissions()
        self._initialize()

    def _harden_posix_permissions(self):
        """Owner-only local data permissions on POSIX; Windows ACL inheritance is left untouched."""

        if os.name != "posix":
            return
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        for candidate in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm"), Path(str(self.path) + "-journal")):
            try:
                if candidate.exists():
                    os.chmod(candidate, 0o600)
            except OSError:
                pass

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
            self._harden_posix_permissions()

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
                CREATE TABLE IF NOT EXISTS live_configs (
                    source_id TEXT PRIMARY KEY,
                    cadence_seconds INTEGER NOT NULL,
                    window_seconds INTEGER NOT NULL,
                    updated_utc_us INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS live_runs (
                    device_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    cadence_seconds INTEGER NOT NULL,
                    window_seconds INTEGER NOT NULL,
                    observed_offset_minutes INTEGER,
                    start_utc_us INTEGER NOT NULL,
                    tick_count INTEGER NOT NULL,
                    acquired_utc_us INTEGER NOT NULL,
                    PRIMARY KEY (device_id, source_id, start_utc_us)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS idx_live_runs_source_time ON live_runs(source_id, start_utc_us);
                CREATE TABLE IF NOT EXISTS pairs (
                    pair_id TEXT PRIMARY KEY,
                    peer_device_id TEXT NOT NULL,
                    peer_base_url TEXT NOT NULL,
                    peer_label TEXT NOT NULL,
                    pair_token TEXT NOT NULL,
                    created_utc_us INTEGER NOT NULL,
                    last_sync_utc_us INTEGER,
                    last_sync_status TEXT,
                    last_imported INTEGER NOT NULL DEFAULT 0,
                    last_exported INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS invites (
                    code_hash TEXT PRIMARY KEY,
                    expires_utc_us INTEGER NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    created_utc_us INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS seen_requests (
                    pair_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    seen_utc_us INTEGER NOT NULL,
                    PRIMARY KEY (pair_id, request_id)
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
            elif self._get_meta(conn, "schema_version") != SCHEMA_VERSION:
                conn.execute("UPDATE meta SET value=? WHERE key='schema_version'", (SCHEMA_VERSION,))
            if self._get_meta(conn, "device_id") is None:
                conn.execute("INSERT INTO meta(key, value) VALUES('device_id', ?)", ("dev_" + secrets.token_hex(8),))

    @staticmethod
    def _get_meta(conn, key):
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else row["value"]

    def get_setting(self, key, default=None):
        with self._open() as conn:
            value = self._get_meta(conn, key)
            return default if value is None else value

    def set_setting(self, key, value):
        with self._open() as conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))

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

    def attestation_state(self):
        """Return categorical sole-user attestation metadata (no identifying data)."""

        with self._open() as conn:
            version = self._get_meta(conn, "sole_user_attestation")
            at = self._get_meta(conn, "sole_user_attested_at_utc_us")
        return {
            "attested": version == SOLE_USER_ATTESTATION,
            "version": version if version == SOLE_USER_ATTESTATION else None,
            "attested_at_utc_us": int(at) if at and version == SOLE_USER_ATTESTATION else None,
        }

    def attest_sole_user(self):
        """Record the server-side sole-user attestation after an explicit authorized onboarding action."""

        at = now_utc_us()
        with self._open() as conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('sole_user_attestation', ?)", (SOLE_USER_ATTESTATION,))
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('sole_user_attested_at_utc_us', ?)", (str(at),))
            conn.execute(
                "INSERT INTO audit_events(at_utc_us, source_id, action, outcome) VALUES(?, ?, ?, ?)",
                (at, None, "attestation", SOLE_USER_ATTESTATION),
            )

    def set_consent(self, source_id, consent):
        """Set explicit opt-in state: off, enabled or paused. Does not delete history.

        Enabling any source requires the attestation already recorded server-side by ``attest_sole_user``; a caller-supplied constant on consent cannot bypass onboarding. No name, account or device identity is stored.
        """

        if consent not in CONSENT_STATES:
            raise ValueError("unsupported consent state")
        at = now_utc_us()
        with self._open() as conn:
            source_exists = conn.execute("SELECT 1 FROM sources WHERE source_id=?", (source_id,)).fetchone()
            if source_exists is None:
                raise KeyError("unknown source")
            if consent == "enabled" and self._get_meta(conn, "sole_user_attestation") != SOLE_USER_ATTESTATION:
                raise AttestationRequired("sole-user attestation required before enabling a source")
            conn.execute("UPDATE sources SET consent=? WHERE source_id=?", (consent, source_id))
            conn.execute(
                "INSERT INTO audit_events(at_utc_us, source_id, action, outcome) VALUES(?, ?, ?, ?)",
                (at, source_id, "consent", consent),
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
                  ON o.source_id = s.source_id
                GROUP BY s.source_id
                ORDER BY s.label COLLATE NOCASE, s.source_id
                """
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

    def set_source_status(self, source_id, status, error_code=None, acquired_utc_us=None, inserted=0):
        at = now_utc_us() if acquired_utc_us is None else acquired_utc_us
        with self._open() as conn:
            conn.execute(
                "UPDATE sources SET status=?, error_code=?, last_acquired_utc_us=?, last_inserted=? WHERE source_id=?",
                (status, error_code, at, inserted, source_id),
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

    def set_live_config(self, source_id, cadence_seconds, window_seconds):
        """Store the configurable poll interval and explicit input-recency window for a live source."""

        for name, value in (("cadence_seconds", cadence_seconds), ("window_seconds", window_seconds)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 3600:
                raise ValueError("{} must be an integer between 1 and 3600 seconds".format(name))
        with self._open() as conn:
            exists = conn.execute("SELECT 1 FROM sources WHERE source_id=?", (source_id,)).fetchone()
            if exists is None:
                raise KeyError("unknown source")
            conn.execute(
                """
                INSERT INTO live_configs(source_id, cadence_seconds, window_seconds, updated_utc_us)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    cadence_seconds=excluded.cadence_seconds,
                    window_seconds=excluded.window_seconds,
                    updated_utc_us=excluded.updated_utc_us
                """,
                (source_id, cadence_seconds, window_seconds, now_utc_us()),
            )

    def get_live_config(self, source_id):
        with self._open() as conn:
            row = conn.execute(
                "SELECT source_id, cadence_seconds, window_seconds, updated_utc_us FROM live_configs WHERE source_id=?",
                (source_id,),
            ).fetchone()
            return None if row is None else dict(row)

    def list_live_configs(self):
        with self._open() as conn:
            return {
                row["source_id"]: dict(row)
                for row in conn.execute("SELECT source_id, cadence_seconds, window_seconds, updated_utc_us FROM live_configs")
            }

    def append_live_tick(self, source_id, state, timestamp_utc_us, cadence_seconds, window_seconds, observed_offset_minutes=None):
        """Append one measured live tick, compressing only consecutive equal ticks losslessly.

        Returns ``appended``, ``extended`` or ``duplicate``. A new run is started when the state, cadence, window, observed offset or tick spacing differs, so gaps, pauses and cadence changes are never merged or rewritten. A duplicate tick timestamp is ignored idempotently.
        """

        from .model import US_PER_SECOND

        if state not in LIVE_STATES:
            raise ValueError("unsupported live state")
        for name, value in (("cadence_seconds", cadence_seconds), ("window_seconds", window_seconds)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 3600:
                raise ValueError("{} must be an integer between 1 and 3600 seconds".format(name))
        offset = validate_observed_offset(observed_offset_minutes)
        if not is_valid_timestamp_utc_us(timestamp_utc_us, now_utc_us()):
            raise ValueError("invalid live tick timestamp")
        device = self.device_id
        cadence_us = cadence_seconds * US_PER_SECOND
        acquired = now_utc_us()
        with self._open() as conn:
            source = conn.execute("SELECT 1 FROM sources WHERE source_id=?", (source_id,)).fetchone()
            if source is None:
                raise KeyError("unknown source")
            rows = conn.execute(
                "SELECT state, cadence_seconds, window_seconds, observed_offset_minutes, start_utc_us, tick_count FROM live_runs WHERE device_id=? AND source_id=? ORDER BY start_utc_us",
                (device, source_id),
            ).fetchall()
            for row in rows:
                run_cadence_us = row["cadence_seconds"] * US_PER_SECOND
                delta = timestamp_utc_us - row["start_utc_us"]
                if delta >= 0 and delta % run_cadence_us == 0 and delta // run_cadence_us < row["tick_count"]:
                    return "duplicate"
            if rows:
                last = rows[-1]
                last_cadence_us = last["cadence_seconds"] * US_PER_SECOND
                expected_next = last["start_utc_us"] + last["tick_count"] * last_cadence_us
                if (
                    timestamp_utc_us == expected_next
                    and last["state"] == state
                    and last["cadence_seconds"] == cadence_seconds
                    and last["window_seconds"] == window_seconds
                    and last["observed_offset_minutes"] == offset
                ):
                    conn.execute(
                        "UPDATE live_runs SET tick_count=tick_count+1 WHERE device_id=? AND source_id=? AND start_utc_us=?",
                        (device, source_id, last["start_utc_us"]),
                    )
                    return "extended"
            conn.execute(
                """
                INSERT INTO live_runs(
                    device_id, source_id, state, cadence_seconds, window_seconds,
                    observed_offset_minutes, start_utc_us, tick_count, acquired_utc_us
                ) VALUES(?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (device, source_id, state, cadence_seconds, window_seconds, offset, timestamp_utc_us, acquired),
            )
            return "appended"

    def read_live_runs(self, start_utc_us=None, end_utc_us=None, source_id=None):
        """Read compressed live runs, optionally overlapping a display window."""

        clauses = []
        params = []
        if source_id is not None:
            clauses.append("source_id = ?")
            params.append(source_id)
        if start_utc_us is not None:
            clauses.append("start_utc_us + tick_count * cadence_seconds * 1000000 > ?")
            params.append(int(start_utc_us))
        if end_utc_us is not None:
            clauses.append("start_utc_us < ?")
            params.append(int(end_utc_us))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            "SELECT device_id, source_id, state, cadence_seconds, window_seconds, observed_offset_minutes, "
            "start_utc_us, tick_count, acquired_utc_us, "
            "(start_utc_us + (tick_count - 1) * cadence_seconds * 1000000) AS last_tick_utc_us "
            "FROM live_runs" + where + " ORDER BY start_utc_us, source_id"
        )
        with self._open() as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    @staticmethod
    def expand_live_runs(runs, start_utc_us=None, end_utc_us=None):
        """Losslessly expand runs to exact tick records, optionally bounded for display/tape views."""

        ticks = []
        for run in runs:
            cadence_us = run["cadence_seconds"] * 1_000_000
            start = run["start_utc_us"]
            for index in range(run["tick_count"]):
                timestamp = start + index * cadence_us
                if start_utc_us is not None and timestamp < start_utc_us:
                    continue
                if end_utc_us is not None and timestamp >= end_utc_us:
                    break
                ticks.append(
                    {
                        "source_id": run["source_id"],
                        "state": run["state"],
                        "timestamp_utc_us": timestamp,
                        "cadence_seconds": run["cadence_seconds"],
                        "window_seconds": run["window_seconds"],
                        "observed_offset_minutes": run["observed_offset_minutes"],
                    }
                )
        ticks.sort(key=lambda item: (item["timestamp_utc_us"], item["source_id"]))
        return ticks

    # ---------- Local-first pairing and sync persistence ----------
    def create_invite(self, code_hash, expires_utc_us, created_utc_us=None):
        at = now_utc_us() if created_utc_us is None else created_utc_us
        with self._open() as conn:
            conn.execute("DELETE FROM invites WHERE expires_utc_us < ?", (at - 86400_000_000,))
            conn.execute(
                "INSERT INTO invites(code_hash, expires_utc_us, used, created_utc_us) VALUES(?, ?, 0, ?)",
                (code_hash, expires_utc_us, at),
            )

    def active_invite_hashes(self, now_us=None):
        at = now_utc_us() if now_us is None else now_us
        with self._open() as conn:
            return [row["code_hash"] for row in conn.execute("SELECT code_hash FROM invites WHERE used=0 AND expires_utc_us >= ?", (at,))]

    def consume_invite(self, code_hash, now_us=None):
        at = now_utc_us() if now_us is None else now_us
        with self._open() as conn:
            cursor = conn.execute(
                "UPDATE invites SET used=1 WHERE code_hash=? AND used=0 AND expires_utc_us >= ?",
                (code_hash, at),
            )
            return cursor.rowcount == 1

    def add_pair(self, pair_id, peer_device_id, peer_base_url, pair_token, peer_label, created_utc_us=None):
        at = now_utc_us() if created_utc_us is None else created_utc_us
        with self._open() as conn:
            conn.execute(
                """
                INSERT INTO pairs(pair_id, peer_device_id, peer_base_url, peer_label, pair_token, created_utc_us)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(pair_id) DO UPDATE SET
                    peer_device_id=excluded.peer_device_id,
                    peer_base_url=excluded.peer_base_url,
                    peer_label=excluded.peer_label,
                    pair_token=excluded.pair_token
                """,
                (pair_id, peer_device_id, peer_base_url, peer_label, pair_token, at),
            )

    def get_pair(self, pair_id):
        with self._open() as conn:
            row = conn.execute("SELECT * FROM pairs WHERE pair_id=?", (pair_id,)).fetchone()
            return None if row is None else dict(row)

    def list_pairs(self):
        with self._open() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM pairs ORDER BY created_utc_us")]

    def update_pair_sync(self, pair_id, status, imported=0, exported=0, at=None):
        at = now_utc_us() if at is None else at
        with self._open() as conn:
            conn.execute(
                "UPDATE pairs SET last_sync_utc_us=?, last_sync_status=?, last_imported=?, last_exported=? WHERE pair_id=?",
                (at, status, imported, exported, pair_id),
            )

    def remember_request(self, pair_id, request_id, now_us=None, retention_us=7_200_000_000):
        at = now_utc_us() if now_us is None else now_us
        with self._open() as conn:
            conn.execute("DELETE FROM seen_requests WHERE seen_utc_us < ?", (at - retention_us,))
            cursor = conn.execute(
                "INSERT OR IGNORE INTO seen_requests(pair_id, request_id, seen_utc_us) VALUES(?, ?, ?)",
                (pair_id, request_id, at),
            )
            return cursor.rowcount == 1

    def local_sync_totals(self):
        device = self.device_id
        with self._open() as conn:
            obs = conn.execute("SELECT COUNT(*) FROM observations WHERE device_id=?", (device,)).fetchone()[0]
            live = conn.execute("SELECT COUNT(*) FROM live_runs WHERE device_id=?", (device,)).fetchone()[0]
        return {"observations": obs, "live_runs": live}

    def local_sync_page(self, obs_offset=0, live_offset=0, obs_limit=SYNC_PAGE_OBSERVATIONS, live_limit=SYNC_PAGE_LIVE_RUNS):
        """Bounded allowlisted local-device page for resumable multi-batch sync; never includes remote rows or secrets."""

        for name, value in (("obs_offset", obs_offset), ("live_offset", live_offset)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("sync offset must be a non-negative integer")
        obs_limit = min(int(obs_limit), SYNC_PAGE_OBSERVATIONS)
        live_limit = min(int(live_limit), SYNC_PAGE_LIVE_RUNS)
        device = self.device_id
        with self._open() as conn:
            obs_total = conn.execute("SELECT COUNT(*) FROM observations WHERE device_id=?", (device,)).fetchone()[0]
            live_total = conn.execute("SELECT COUNT(*) FROM live_runs WHERE device_id=?", (device,)).fetchone()[0]
            observations = [
                {name: row[name] for name in SYNC_OBSERVATION_FIELDS}
                for row in conn.execute(
                    "SELECT " + ", ".join(SYNC_OBSERVATION_FIELDS) + " FROM observations WHERE device_id=? ORDER BY timestamp_utc_us, source_id LIMIT ? OFFSET ?",
                    (device, obs_limit, obs_offset),
                )
            ]
            live_runs = [
                {name: row[name] for name in SYNC_LIVE_RUN_FIELDS}
                for row in conn.execute(
                    "SELECT " + ", ".join(SYNC_LIVE_RUN_FIELDS) + " FROM live_runs WHERE device_id=? ORDER BY start_utc_us, source_id LIMIT ? OFFSET ?",
                    (device, live_limit, live_offset),
                )
            ]
        return {
            "device_id": device,
            "observations": observations,
            "live_runs": live_runs,
            "page": {"obs_total": obs_total, "live_total": live_total, "obs_offset": obs_offset, "live_offset": live_offset, "obs_limit": obs_limit, "live_limit": live_limit},
        }

    def local_sync_payload(self):
        """Allowlisted local-device payload only; never includes remote rows, tokens or paths."""

        device = self.device_id
        with self._open() as conn:
            observations = [
                {name: row[name] for name in SYNC_OBSERVATION_FIELDS}
                for row in conn.execute(
                    "SELECT " + ", ".join(SYNC_OBSERVATION_FIELDS) + " FROM observations WHERE device_id=? ORDER BY timestamp_utc_us, source_id",
                    (device,),
                )
            ]
            live_runs = [
                {name: row[name] for name in SYNC_LIVE_RUN_FIELDS}
                for row in conn.execute(
                    "SELECT " + ", ".join(SYNC_LIVE_RUN_FIELDS) + " FROM live_runs WHERE device_id=? ORDER BY start_utc_us, source_id",
                    (device,),
                )
            ]
        return {"device_id": device, "observations": observations, "live_runs": live_runs}

    @staticmethod
    def _validate_sync_payload(payload):
        if not isinstance(payload, dict):
            raise ValueError("sync payload must be an object")
        if set(payload) - {"device_id", "observations", "live_runs"}:
            raise ValueError("sync payload contains non-allowlisted fields")
        device_id = payload.get("device_id")
        if not isinstance(device_id, str) or len(device_id) > 64 or not device_id.startswith("dev_"):
            raise ValueError("invalid sync device identifier")
        observations = payload.get("observations", [])
        live_runs = payload.get("live_runs", [])
        if not isinstance(observations, list) or not isinstance(live_runs, list):
            raise ValueError("sync collections must be lists")
        if len(observations) > 200_000 or len(live_runs) > 50_000:
            raise ValueError("sync payload too large")
        now = now_utc_us()
        for item in observations:
            if not isinstance(item, dict) or set(item) != set(SYNC_OBSERVATION_FIELDS):
                raise ValueError("observation fields are not allowlisted")
            if item["device_id"] != device_id:
                raise ValueError("observation device mismatch")
            if not isinstance(item["source_id"], str) or not item["source_id"] or len(item["source_id"]) > 128:
                raise ValueError("invalid source identifier")
            if item["evidence_kind"] not in ("indirect_history", "direct_input"):
                raise ValueError("invalid evidence kind")
            if not is_valid_timestamp_utc_us(item["timestamp_utc_us"], now):
                raise ValueError("invalid observation timestamp")
            validate_observed_offset(item["observed_offset_minutes"])
            if item["cadence_seconds"] is not None and (
                isinstance(item["cadence_seconds"], bool) or not isinstance(item["cadence_seconds"], int) or not (1 <= item["cadence_seconds"] <= 3600)
            ):
                raise ValueError("invalid cadence")
            if isinstance(item["acquired_utc_us"], bool) or not isinstance(item["acquired_utc_us"], int) or item["acquired_utc_us"] <= 0:
                raise ValueError("invalid acquisition time")
        for run in live_runs:
            if not isinstance(run, dict) or set(run) != set(SYNC_LIVE_RUN_FIELDS):
                raise ValueError("live run fields are not allowlisted")
            if run["device_id"] != device_id:
                raise ValueError("live run device mismatch")
            if not isinstance(run["source_id"], str) or not run["source_id"] or len(run["source_id"]) > 128:
                raise ValueError("invalid source identifier")
            if run["state"] not in LIVE_STATES:
                raise ValueError("invalid live state")
            for key in ("cadence_seconds", "window_seconds"):
                value = run[key]
                if isinstance(value, bool) or not isinstance(value, int) or not (1 <= value <= 3600):
                    raise ValueError("invalid live cadence/window")
            validate_observed_offset(run["observed_offset_minutes"])
            if not is_valid_timestamp_utc_us(run["start_utc_us"], now):
                raise ValueError("invalid live run start")
            if isinstance(run["tick_count"], bool) or not isinstance(run["tick_count"], int) or not (1 <= run["tick_count"] <= 1_000_000):
                raise ValueError("invalid live tick count")
            if isinstance(run["acquired_utc_us"], bool) or not isinstance(run["acquired_utc_us"], int) or run["acquired_utc_us"] <= 0:
                raise ValueError("invalid live acquisition time")
        return device_id, observations, live_runs

    def import_sync_payload(self, payload):
        """Validate and idempotently import remote allowlisted observations/live runs, preserving device provenance."""

        device_id, observations, live_runs = self._validate_sync_payload(payload)
        inserted_obs = 0
        duplicate_obs = 0
        inserted_live = 0
        duplicate_live = 0
        extended_live = 0
        with self._open() as conn:
            for item in observations:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO observations(device_id, source_id, evidence_kind, timestamp_utc_us, observed_offset_minutes, cadence_seconds, acquired_utc_us) VALUES(?, ?, ?, ?, ?, ?, ?)",
                    tuple(item[name] for name in SYNC_OBSERVATION_FIELDS),
                )
                if cursor.rowcount == 1:
                    inserted_obs += 1
                else:
                    duplicate_obs += 1
            for run in live_runs:
                existing = conn.execute(
                    "SELECT state, cadence_seconds, window_seconds, observed_offset_minutes, tick_count FROM live_runs WHERE device_id=? AND source_id=? AND start_utc_us=?",
                    (run["device_id"], run["source_id"], run["start_utc_us"]),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO live_runs(device_id, source_id, state, cadence_seconds, window_seconds, observed_offset_minutes, start_utc_us, tick_count, acquired_utc_us) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        tuple(run[name] for name in SYNC_LIVE_RUN_FIELDS),
                    )
                    inserted_live += 1
                    continue
                immutable_same = (
                    existing["state"] == run["state"]
                    and existing["cadence_seconds"] == run["cadence_seconds"]
                    and existing["window_seconds"] == run["window_seconds"]
                    and existing["observed_offset_minutes"] == run["observed_offset_minutes"]
                )
                if not immutable_same:
                    raise ValueError("conflicting live run attributes for existing run start")
                if run["tick_count"] > existing["tick_count"]:
                    conn.execute(
                        "UPDATE live_runs SET tick_count=? WHERE device_id=? AND source_id=? AND start_utc_us=?",
                        (run["tick_count"], run["device_id"], run["source_id"], run["start_utc_us"]),
                    )
                    extended_live += 1
                else:
                    duplicate_live += 1
        return {
            "device_id": device_id,
            "observations_inserted": inserted_obs,
            "observations_duplicates": duplicate_obs,
            "live_runs_inserted": inserted_live,
            "live_runs_duplicates": duplicate_live,
            "live_runs_extended": extended_live,
        }

    def device_summaries(self):
        """Per-device provenance counts across observations and live runs (including paired devices)."""

        with self._open() as conn:
            obs = {
                row["device_id"]: {
                    "observation_count": row["observation_count"],
                    "first_observation_utc_us": row["first_observation_utc_us"],
                    "last_observation_utc_us": row["last_observation_utc_us"],
                }
                for row in conn.execute(
                    "SELECT device_id, COUNT(*) AS observation_count, MIN(timestamp_utc_us) AS first_observation_utc_us, MAX(timestamp_utc_us) AS last_observation_utc_us FROM observations GROUP BY device_id"
                )
            }
            live = {
                row["device_id"]: row["tick_count"]
                for row in conn.execute("SELECT device_id, SUM(tick_count) AS tick_count FROM live_runs GROUP BY device_id")
            }
        devices = set(obs) | set(live)
        result = []
        for device_id in sorted(devices):
            item = obs.get(device_id, {"observation_count": 0, "first_observation_utc_us": None, "last_observation_utc_us": None})
            item["device_id"] = device_id
            item["live_tick_count"] = live.get(device_id, 0)
            item["local"] = device_id == self.device_id
            result.append(item)
        return result

    def extra_synced_sources(self):
        """Return synced source ids not registered as local sources so views and exports keep provenance."""

        with self._open() as conn:
            known = {row["source_id"] for row in conn.execute("SELECT source_id FROM sources")}
            obs_rows = conn.execute(
                "SELECT source_id, evidence_kind, device_id, COUNT(*) AS count FROM observations GROUP BY source_id, evidence_kind, device_id"
            ).fetchall()
            live_rows = conn.execute(
                "SELECT source_id, device_id, SUM(tick_count) AS count FROM live_runs GROUP BY source_id, device_id"
            ).fetchall()
        summaries = {}
        for row in obs_rows:
            if row["source_id"] in known:
                continue
            entry = summaries.setdefault(row["source_id"], {"source_id": row["source_id"], "evidence_kind": row["evidence_kind"], "count": 0, "devices": []})
            entry["count"] += row["count"]
            entry["devices"].append(row["device_id"])
        for row in live_rows:
            if row["source_id"] in known:
                continue
            entry = summaries.setdefault(row["source_id"], {"source_id": row["source_id"], "evidence_kind": "direct_input", "count": 0, "devices": []})
            entry["count"] += row["count"]
            entry["devices"].append(row["device_id"])
        return list(summaries.values())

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
                """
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
                    "capability_note": s["capability_note"],
                }
                for s in self.list_sources()
            ],
            "live_configs": list(self.list_live_configs().values()),
            "live_runs": [
                {name: run[name] for name in (
                    "device_id", "source_id", "state", "cadence_seconds", "window_seconds",
                    "observed_offset_minutes", "start_utc_us", "tick_count", "acquired_utc_us",
                )}
                for run in self.read_live_runs()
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
