"""Narrow, read-only browser history timestamp acquisition.

Each adapter opens an existing browser database directly in ``mode=ro``/``query_only`` and selects only one numeric timestamp column. It never copies the content-rich database, never selects URL/title/page text and never persists a profile path. Discovery is separated from reading so callers can list capabilities before explicit opt-in.
"""

from __future__ import annotations

import math
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import List, Optional

from .model import (
    AcquisitionResult,
    BrowserSource,
    EVIDENCE_INDIRECT_HISTORY,
    SAFARI_EPOCH_DELTA_US,
    SourceDescriptor,
    US_PER_SECOND,
    WEBKIT_EPOCH_DELTA_US,
    is_valid_timestamp_utc_us,
)

CAPABILITY_NOTE = (
    "Retrospective browser history: read-only UTC visit timestamps only. "
    "Unmarked bins are unavailable, not monitored quiet; history is an indirect activity proxy."
)
WEB_BROWSERS = ("Chrome", "Edge", "Brave", "Chromium")


def _browser_roots(platform_name, home, env):
    """Return (chromium roots by key, firefox profiles root, safari path)."""

    home = Path(home)
    chromium = {}
    if platform_name in ("win32", "nt", "windows"):
        local = Path(env.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming = Path(env.get("APPDATA") or (home / "AppData" / "Roaming"))
        chromium = {
            "chrome": local / "Google" / "Chrome" / "User Data",
            "edge": local / "Microsoft" / "Edge" / "User Data",
            "brave": local / "BraveSoftware" / "Brave-Browser" / "User Data",
            "chromium": local / "Chromium" / "User Data",
        }
        firefox = roaming / "Mozilla" / "Firefox" / "Profiles"
        safari = None
    elif platform_name == "darwin":
        support = home / "Library" / "Application Support"
        chromium = {
            "chrome": support / "Google" / "Chrome",
            "edge": support / "Microsoft Edge",
            "brave": support / "BraveSoftware" / "Brave-Browser",
            "chromium": support / "Chromium",
        }
        firefox = support / "Firefox" / "Profiles"
        safari = home / "Library" / "Safari" / "History.db"
    else:
        config = Path(env.get("XDG_CONFIG_HOME") or (home / ".config"))
        chromium = {
            "chrome": config / "google-chrome",
            "edge": config / "microsoft-edge",
            "brave": config / "BraveSoftware" / "Brave-Browser",
            "chromium": config / "chromium",
        }
        firefox = home / ".mozilla" / "firefox"
        safari = None
    return chromium, firefox, safari


def _profile_label(base, index):
    return "{} profile {}".format(base, index)


def discover_browser_sources(platform_name=None, home=None, env=None):
    """Discover existing browser profile files using only filesystem metadata.

    Guest and system Chromium profiles are excluded because activity there cannot be attributed to one person's sole-user record. All other discovered profiles require the user's explicit sole-user attestation and per-source opt-in before any read.
    """

    platform_name = sys.platform if platform_name is None else platform_name
    home = Path.home() if home is None else Path(home)
    env = os.environ if env is None else env
    chromium_roots, firefox_root, safari = _browser_roots(platform_name, home, env)
    found = []
    for key in ("chrome", "edge", "brave", "chromium"):
        root = chromium_roots[key]
        if not root.is_dir():
            continue
        labels = {"chrome": "Chrome", "edge": "Edge", "brave": "Brave", "chromium": "Chromium"}
        profile_index = 0
        try:
            children = sorted(root.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            continue
        for child in children:
            try:
                if not child.is_dir():
                    continue
            except OSError:
                continue
            lowered = child.name.lower()
            if lowered.startswith("guest") or lowered.startswith("system"):
                continue
            history = child / "History"
            try:
                exists = history.is_file()
            except OSError:
                exists = False
            if not exists:
                continue
            profile_index += 1
            source_id = "browser:chromium:{}:p{}".format(key, profile_index)
            descriptor = SourceDescriptor(
                source_id=source_id,
                label=_profile_label(labels[key], profile_index),
                family="chromium",
                evidence_kind=EVIDENCE_INDIRECT_HISTORY,
                capability_note=CAPABILITY_NOTE,
            )
            found.append(BrowserSource(descriptor=descriptor, path=history, query_family="chromium"))
    if firefox_root.is_dir():
        try:
            profiles = sorted(firefox_root.iterdir(), key=lambda item: item.name.lower())
        except OSError:
            profiles = []
        index = 0
        for child in profiles:
            try:
                places = child / "places.sqlite"
                exists = child.is_dir() and places.is_file()
            except OSError:
                exists = False
            if not exists:
                continue
            index += 1
            descriptor = SourceDescriptor(
                source_id="browser:firefox:p{}".format(index),
                label=_profile_label("Firefox", index),
                family="firefox",
                evidence_kind=EVIDENCE_INDIRECT_HISTORY,
                capability_note=CAPABILITY_NOTE,
            )
            found.append(BrowserSource(descriptor=descriptor, path=places, query_family="firefox"))
    if safari is not None:
        try:
            exists = safari.is_file()
        except OSError:
            exists = False
        if exists:
            descriptor = SourceDescriptor(
                source_id="browser:safari:safari",
                label="Safari",
                family="safari",
                evidence_kind=EVIDENCE_INDIRECT_HISTORY,
                capability_note=CAPABILITY_NOTE,
            )
            found.append(BrowserSource(descriptor=descriptor, path=safari, query_family="safari"))
    return found


def _classify_sqlite_error(exc, path_exists=True):
    message = str(exc).lower()
    if isinstance(exc, PermissionError):
        return "access_denied"
    if "locked" in message or "busy" in message:
        return "locked"
    if "not a database" in message or "malformed" in message or "encrypted" in message:
        return "corrupt"
    if "no such table" in message or "no such column" in message:
        return "unsupported_schema"
    if "unable to open database file" in message:
        return "access_denied" if path_exists else "unavailable"
    return "source_error"


def _convert_timestamp(family, raw):
    """Convert an exact source epoch value to UTC microseconds without inventing an offset."""

    if isinstance(raw, bool) or raw is None:
        raise ValueError("invalid timestamp type")
    if family == "chromium":
        if isinstance(raw, int):
            return raw - WEBKIT_EPOCH_DELTA_US
        if isinstance(raw, float) and math.isfinite(raw):
            return int(round(raw)) - WEBKIT_EPOCH_DELTA_US
        raise ValueError("invalid chromium timestamp")
    if family == "firefox":
        if isinstance(raw, int):
            return raw
        raise ValueError("invalid firefox timestamp")
    if family == "safari":
        if isinstance(raw, bool):
            raise ValueError("invalid safari timestamp")
        if isinstance(raw, (int, float)) and math.isfinite(raw):
            return int(round(float(raw) * US_PER_SECOND)) + SAFARI_EPOCH_DELTA_US
        raise ValueError("invalid safari timestamp")
    raise ValueError("unsupported browser family")


def _timestamp_query(family, conn):
    """Choose a single-column timestamp projection without inspecting content tables beyond schema names."""

    if family == "chromium":
        names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('visits','urls')"
            )
        }
        if "visits" in names:
            return "SELECT visit_time FROM visits"
        if "urls" in names:
            return "SELECT last_visit_time FROM urls WHERE last_visit_time IS NOT NULL"
        raise sqlite3.OperationalError("no such table")
    if family == "firefox":
        return "SELECT visit_date FROM moz_historyvisits"
    if family == "safari":
        return "SELECT visit_time FROM history_visits"
    raise sqlite3.OperationalError("no such table")


def read_browser_timestamps(source: BrowserSource, now_utc_us=None, timeout=1.5) -> AcquisitionResult:
    """Read only timestamp values from one browser database. Never raises for source access errors."""

    now_utc_us = time.time_ns() // 1000 if now_utc_us is None else now_utc_us
    path = Path(source.path)
    try:
        exists = path.is_file()
    except OSError:
        exists = False
    if not exists:
        return AcquisitionResult(status="unavailable", error_code="unavailable")
    family = source.descriptor.family
    if family not in ("chromium", "firefox", "safari"):
        return AcquisitionResult(status="unsupported_schema", error_code="unsupported_schema")
    conn = None
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=timeout)
        conn.execute("PRAGMA query_only=ON")
        query = _timestamp_query(family, conn)
        rows = conn.execute(query).fetchall()
    except (sqlite3.Error, OSError) as exc:
        try:
            still_exists = path.is_file()
        except OSError:
            still_exists = False
        code = _classify_sqlite_error(exc, path_exists=still_exists)
        return AcquisitionResult(status=code, error_code=code)
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    timestamps = []
    invalid = 0
    for row in rows:
        try:
            converted = _convert_timestamp(family, row[0])
        except (ValueError, TypeError, OverflowError):
            invalid += 1
            continue
        if not is_valid_timestamp_utc_us(converted, now_utc_us):
            invalid += 1
            continue
        timestamps.append(converted)
    return AcquisitionResult(status="ok", timestamps_utc_us=timestamps, invalid_count=invalid)
