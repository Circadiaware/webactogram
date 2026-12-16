"""Synthetic-fixture tests for the local-first digital actogram vertical slice.

All browser databases are generated under pytest tmp_path with distinctive sentinel content fields. No real browser profile, host history or network service is accessed; the HTTP test binds only to 127.0.0.1.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from webactogram.digital.browser_sources import (
    _classify_sqlite_error,
    discover_browser_sources,
    read_browser_timestamps,
)
from webactogram.digital.model import (
    EVIDENCE_INDIRECT_HISTORY,
    SAFARI_EPOCH_DELTA_US,
    SourceDescriptor,
    WEBKIT_EPOCH_DELTA_US,
)
from webactogram.digital.service import DigitalActogramService
from webactogram.digital.store import ActogramStore, iso_from_utc_us
from webactogram.digital.web import DigitalActogramHTTPServer, STATIC_DIR

SENTINELS = (
    "SENTINEL_SECRET_TITLE_ALPHA",
    "SENTINEL_SECRET_URL_BETA",
    "SENTINEL_PAGE_CONTENT_GAMMA",
    "SENTINEL_APP_DELTA",
)


def utc_us(year, month, day, hour=0, minute=0, second=0, micro=0):
    moment = dt.datetime(year, month, day, hour, minute, second, micro, tzinfo=dt.timezone.utc)
    return int(moment.timestamp()) * 1_000_000 + micro


def build_chromium_db(path, visit_times_us, include_visits=True, sentinel=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, last_visit_time INTEGER NOT NULL, page_content TEXT)")
    conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER NOT NULL, visit_duration INTEGER, transition INTEGER)")
    for index, timestamp in enumerate(visit_times_us, start=1):
        webkit = timestamp + WEBKIT_EPOCH_DELTA_US
        title = SENTINELS[0] if sentinel else "Example"
        url = SENTINELS[1] if sentinel else "https://example.invalid/"
        content = SENTINELS[2] if sentinel else ""
        conn.execute("INSERT INTO urls(id, url, title, last_visit_time, page_content) VALUES(?,?,?,?,?)", (index, url, title, webkit, content))
        if include_visits:
            conn.execute("INSERT INTO visits(id, url, visit_time, visit_duration, transition) VALUES(?,?,?,?,?)", (index, index, webkit, 42, 0))
    conn.commit()
    conn.close()


def build_firefox_db(path, visit_times_us):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
    conn.execute("CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, place_id INTEGER, visit_date INTEGER NOT NULL)")
    conn.execute("INSERT INTO moz_places(id, url, title) VALUES(1, ?, ?)", (SENTINELS[1], SENTINELS[0]))
    for index, timestamp in enumerate(visit_times_us, start=1):
        conn.execute("INSERT INTO moz_historyvisits(id, place_id, visit_date) VALUES(?,1,?)", (index, timestamp))
    conn.commit()
    conn.close()


def build_safari_db(path, visit_times_us):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE history_items (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
    conn.execute("CREATE TABLE history_visits (id INTEGER PRIMARY KEY, history_item INTEGER, visit_time REAL NOT NULL)")
    conn.execute("INSERT INTO history_items(id, url, title) VALUES(1, ?, ?)", (SENTINELS[1], SENTINELS[0]))
    for index, timestamp in enumerate(visit_times_us, start=1):
        webkit_seconds = (timestamp - SAFARI_EPOCH_DELTA_US) / 1_000_000
        conn.execute("INSERT INTO history_visits(id, history_item, visit_time) VALUES(?,1,?)", (index, webkit_seconds))
    conn.commit()
    conn.close()


def windows_env(tmp_path):
    return {
        "LOCALAPPDATA": str(tmp_path / "AppData" / "Local"),
        "APPDATA": str(tmp_path / "AppData" / "Roaming"),
    }


def make_windows_chrome(tmp_path):
    history = (
        tmp_path
        / "AppData"
        / "Local"
        / "Google"
        / "Chrome"
        / "User Data"
        / "Default"
        / "History"
    )
    visits = [
        utc_us(2025, 3, 30, 0, 15, 0),
        utc_us(2025, 3, 30, 0, 40, 0),
        utc_us(2025, 3, 30, 1, 30, 0),
        utc_us(2025, 3, 30, 23, 55, 0),
        utc_us(2025, 3, 31, 22, 10, 0),
    ]
    build_chromium_db(history, visits)
    return history, visits


def test_chromium_opt_in_refresh_store_readback_and_content_exclusion(tmp_path):
    history, visits = make_windows_chrome(tmp_path)
    env = windows_env(tmp_path)
    discovered = discover_browser_sources(platform_name="win32", home=tmp_path / "home", env=env)
    assert [s.descriptor.source_id for s in discovered] == ["browser:chromium:chrome:p1"]
    source = discovered[0]
    assert source.descriptor.label == "Chrome profile 1"
    assert source.descriptor.evidence_kind == EVIDENCE_INDIRECT_HISTORY
    assert "url" not in source.descriptor.capability_note.lower() or "URLs" not in source.descriptor.capability_note

    db_path = tmp_path / "private" / "actogram.sqlite3"
    store = ActogramStore(db_path)
    service = DigitalActogramService(store, source_provider=lambda: discovered)

    initial = service.state()
    assert initial["sources"][0]["consent"] == "off"
    assert initial["sources"][0]["status"] == "not_collected"
    assert "path" not in json.dumps(initial).lower()

    before_opt_in = service.refresh()
    assert before_opt_in["results"][0]["status"] == "skipped"
    assert store.history_summary()["observation_count"] == 0

    service.attest_sole_user("sole")
    service.set_consent("browser:chromium:chrome:p1", "enable")
    first = service.refresh()
    result = first["results"][0]
    assert result["status"] == "ok"
    assert result["inserted"] == len(visits)
    assert result["duplicates"] == 0
    assert first["history"]["observation_count"] == len(visits)

    second = service.refresh()
    assert second["results"][0]["inserted"] == 0
    assert second["results"][0]["duplicates"] == len(visits)
    assert second["history"]["observation_count"] == len(visits)

    rows = store.read_observations()
    assert [row["timestamp_utc_us"] for row in rows] == sorted(visits)
    assert all(row["evidence_kind"] == EVIDENCE_INDIRECT_HISTORY for row in rows)
    assert all(row["observed_offset_minutes"] is None for row in rows)
    assert all(row["cadence_seconds"] is None for row in rows)
    assert rows[0]["device_id"].startswith("dev_")

    source_row = service.state()["sources"][0]
    assert source_row["status"] == "ok"
    assert source_row["observation_count"] == len(visits)
    assert source_row["first_observation_utc_us"] == min(visits)
    assert source_row["last_observation_utc_us"] == max(visits)

    view = service.view("2025-03-30", "2025-03-31", bin_minutes=60, offset_minutes=60)
    day_30 = view["days"][0]
    counts = day_30["counts"]["browser:chromium:chrome:p1"]
    assert counts[1] == 2  # 00:15 and 00:40 UTC are 01:15/01:40 on the display clock
    assert counts[2] == 1
    assert counts[0] == 0 and day_30["occupied_bins"] == 2
    details = service.bin_details("2025-03-30", 60, 1, 60)
    assert details["sources"][0]["timestamps"][0]["timestamp_utc"] == iso_from_utc_us(visits[0])
    assert details["sources"][0]["timestamps"][0]["observed_offset_minutes"] is None
    assert "SENTINEL" not in json.dumps(details)

    export_json = store.export_document()
    assert export_json["scope"] == "all_stored_observations"
    assert len(export_json["observations"]) == len(visits)
    assert set(export_json["observations"][0]) == {
        "device_id", "source_id", "evidence_kind", "timestamp_utc_us",
        "observed_offset_minutes", "cadence_seconds", "acquired_utc_us", "timestamp_utc",
    }
    blob = db_path.read_bytes()
    for sentinel in SENTINELS:
        assert sentinel.encode() not in blob
        assert sentinel not in json.dumps(export_json)
    assert SENTINELS[0].encode() in history.read_bytes()

    conn = sqlite3.connect(db_path)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE observations SET timestamp_utc_us = 1")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM observations")
    finally:
        conn.close()


def test_firefox_and_safari_epoch_conversion_dst_utc_and_offsets(tmp_path):
    firefox_visits = [
        utc_us(2025, 10, 26, 0, 30, 0),  # around European DST fall-back; UTC is preserved
        utc_us(2025, 10, 26, 1, 30, 0),
        utc_us(2025, 10, 26, 2, 30, 0),
    ]
    firefox_path = tmp_path / "AppData" / "Roaming" / "Mozilla" / "Firefox" / "Profiles" / "synthetic.default" / "places.sqlite"
    build_firefox_db(firefox_path, firefox_visits)
    descriptor = SourceDescriptor("browser:firefox:p1", "Firefox profile 1", "firefox")
    result = read_browser_timestamps(
        __import__("webactogram.digital.model", fromlist=["BrowserSource"]).BrowserSource(descriptor, firefox_path),
        now_utc_us=utc_us(2026, 12, 16, 12, 0, 0),
    )
    assert result.status == "ok"
    assert result.timestamps_utc_us == firefox_visits
    assert result.timestamps_utc_us[1] - result.timestamps_utc_us[0] == 3_600_000_000

    safari_visits = [utc_us(2025, 6, 1, 12, 0, 0, 250_000), utc_us(2025, 6, 2, 8, 30, 0, 0)]
    safari_path = tmp_path / "Library" / "Safari" / "History.db"
    build_safari_db(safari_path, safari_visits)
    safari_descriptor = SourceDescriptor("browser:safari:safari", "Safari", "safari")
    from webactogram.digital.model import BrowserSource

    safari_result = read_browser_timestamps(
        BrowserSource(safari_descriptor, safari_path), now_utc_us=utc_us(2026, 12, 16, 12, 0, 0)
    )
    assert safari_result.status == "ok"
    assert safari_result.timestamps_utc_us == safari_visits

    env = windows_env(tmp_path)
    found = discover_browser_sources(platform_name="win32", home=tmp_path / "home", env=env)
    assert [s.descriptor.source_id for s in found] == ["browser:firefox:p1"]

    mac_home = tmp_path / "mac-home"
    build_safari_db(mac_home / "Library" / "Safari" / "History.db", safari_visits)
    build_firefox_db(mac_home / "Library" / "Application Support" / "Firefox" / "Profiles" / "one" / "places.sqlite", firefox_visits)
    mac_found = discover_browser_sources(platform_name="darwin", home=mac_home, env={})
    assert sorted(s.descriptor.source_id for s in mac_found) == ["browser:firefox:p1", "browser:safari:safari"]


def test_year_long_history_views_pause_and_resume_never_truncate(tmp_path):
    base = utc_us(2024, 1, 1, 12, 0, 0)
    visits = [base + day * 86_400_000_000 for day in range(400)]
    history = tmp_path / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "Default" / "History"
    build_chromium_db(history, visits)
    discovered = discover_browser_sources(platform_name="win32", home=tmp_path / "home", env=windows_env(tmp_path))
    store = ActogramStore(tmp_path / "store.sqlite3")
    service = DigitalActogramService(store, source_provider=lambda: discovered)
    service.attest_sole_user("sole")
    service.set_consent("browser:chromium:chrome:p1", "enable")
    result = service.refresh()
    assert result["results"][0]["inserted"] == 400
    snapshot = store.read_observations()

    for start, end in (("2024-01-01", "2024-01-07"), ("2024-12-01", "2024-12-28"), ("2024-06-01", "2024-06-02")):
        view = service.view(start, end, 15, 0)
        assert len(view["days"]) == (
            dt.date.fromisoformat(end) - dt.date.fromisoformat(start)
        ).days + 1
    assert store.history_summary()["observation_count"] == 400
    assert store.read_observations() == snapshot
    exported = store.export_document()
    assert len(exported["observations"]) == 400
    assert exported["observations"][0]["timestamp_utc_us"] == visits[0]
    assert exported["observations"][-1]["timestamp_utc_us"] == visits[-1]
    assert "ascending" not in json.dumps(exported).lower()

    service.set_consent("browser:chromium:chrome:p1", "pause")
    paused = service.refresh()
    assert paused["results"][0]["status"] == "skipped"
    assert store.history_summary()["observation_count"] == 400
    service.set_consent("browser:chromium:chrome:p1", "stop")
    assert store.history_summary()["observation_count"] == 400

    extra = visits[-1] + 86_400_000_000
    conn = sqlite3.connect(history)
    webkit = extra + WEBKIT_EPOCH_DELTA_US
    conn.execute("INSERT INTO urls(id, url, title, last_visit_time, page_content) VALUES(999, ?, ?, ?, ?)", (SENTINELS[1], SENTINELS[0], webkit, SENTINELS[2]))
    conn.execute("INSERT INTO visits(id, url, visit_time, visit_duration, transition) VALUES(999, 999, ?, 1, 0)", (webkit,))
    conn.commit()
    conn.close()
    service.attest_sole_user("sole")
    service.set_consent("browser:chromium:chrome:p1", "enable")
    resumed = service.refresh()
    assert resumed["results"][0]["inserted"] == 1
    assert store.history_summary()["observation_count"] == 401
    assert store.read_observations()[:400] == snapshot


def test_source_errors_invalid_values_and_guest_profile_exclusion(tmp_path, monkeypatch):
    missing = tmp_path / "missing-History"
    descriptor = SourceDescriptor("browser:chromium:chrome:p1", "Chrome profile 1", "chromium")
    from webactogram.digital.model import BrowserSource

    missing_result = read_browser_timestamps(BrowserSource(descriptor, missing))
    assert missing_result.status == "unavailable" and missing_result.error_code == "unavailable"

    corrupt = tmp_path / "corrupt-History"
    corrupt.write_bytes(b"this is not a sqlite database" * 4)
    corrupt_result = read_browser_timestamps(BrowserSource(descriptor, corrupt))
    assert corrupt_result.status == "corrupt"

    empty_schema = tmp_path / "empty-History"
    conn = sqlite3.connect(empty_schema)
    conn.execute("CREATE TABLE unrelated (note TEXT)")
    conn.commit()
    conn.close()
    schema_result = read_browser_timestamps(BrowserSource(descriptor, empty_schema))
    assert schema_result.status == "unsupported_schema"

    invalid_values = tmp_path / "invalid-History"
    conn = sqlite3.connect(invalid_values)
    conn.execute("CREATE TABLE visits (visit_time INTEGER)")
    conn.execute("INSERT INTO visits(visit_time) VALUES(?)", (0,))
    conn.execute("INSERT INTO visits(visit_time) VALUES(?)", (-5,))
    conn.execute("INSERT INTO visits(visit_time) VALUES(?)", (WEBKIT_EPOCH_DELTA_US + utc_us(2025, 1, 1, 8, 0, 0),))
    conn.execute("INSERT INTO visits(visit_time) VALUES(?)", (WEBKIT_EPOCH_DELTA_US + utc_us(2099, 1, 1, 8, 0, 0),))
    conn.commit()
    conn.close()
    invalid_result = read_browser_timestamps(
        BrowserSource(descriptor, invalid_values), now_utc_us=utc_us(2026, 12, 16, 12, 0, 0)
    )
    assert invalid_result.status == "ok"
    assert invalid_result.timestamps_utc_us == [utc_us(2025, 1, 1, 8, 0, 0)]
    assert invalid_result.invalid_count == 3

    locked_path = tmp_path / "locked-History"
    build_chromium_db(locked_path, [utc_us(2025, 5, 1, 12, 0, 0)])
    locker = sqlite3.connect(str(locked_path), isolation_level=None)
    locker.execute("BEGIN EXCLUSIVE")
    try:
        locked_result = read_browser_timestamps(BrowserSource(descriptor, locked_path), timeout=0.02)
    finally:
        locker.execute("ROLLBACK")
        locker.close()
    assert locked_result.status == "locked"

    assert _classify_sqlite_error(PermissionError("SENTINEL_PATH"), True) == "access_denied"
    result_repr = repr(missing_result)
    assert str(tmp_path) not in result_repr

    # Guest and System profiles are excluded from discovery rather than attributed to the person.
    root = tmp_path / "AppData" / "Local" / "Google" / "Chrome" / "User Data"
    build_chromium_db(root / "Default" / "History", [utc_us(2025, 5, 1, 12, 0, 0)])
    build_chromium_db(root / "Guest Profile" / "History", [utc_us(2025, 5, 1, 12, 0, 0)])
    build_chromium_db(root / "System Profile" / "History", [utc_us(2025, 5, 1, 12, 0, 0)])
    found = discover_browser_sources(platform_name="win32", home=tmp_path / "home", env=windows_env(tmp_path))
    assert len(found) == 1 and found[0].descriptor.label == "Chrome profile 1"

    store = ActogramStore(tmp_path / "store2.sqlite3")
    empty_source = BrowserSource(descriptor, tmp_path / "nope")
    service = DigitalActogramService(store, source_provider=lambda: [empty_source])
    service.attest_sole_user("sole")
    service.set_consent(descriptor.source_id, "enable")
    result = service.refresh()
    assert result["results"][0]["status"] == "unavailable"
    assert store.history_summary()["observation_count"] == 0


def test_sole_user_attestation_is_required_recorded_and_survives_restart(tmp_path):
    from webactogram.digital.store import AttestationRequired, SOLE_USER_ATTESTATION

    history, visits = make_windows_chrome(tmp_path)
    discovered = discover_browser_sources(platform_name="win32", home=tmp_path / "home", env=windows_env(tmp_path))
    store = ActogramStore(tmp_path / "attestation.sqlite3")
    service = DigitalActogramService(store, source_provider=lambda: discovered)
    assert service.state()["schema_version"] == "4"
    assert service.state()["attestation"] == {"attested": False, "version": None, "attested_at_utc_us": None}

    with pytest.raises(AttestationRequired):
        store.set_consent("browser:chromium:chrome:p1", "enabled")
    assert store.attestation_state()["attested"] is False
    assert store.list_sources()[0]["consent"] == "off"
    with pytest.raises(TypeError):
        store.set_consent("browser:chromium:chrome:p1", "enabled", attestation="shared-device")

    with RunningServer(service) as server:
        token = server.token
        status, _, html = request_json(server.base + "/")
        assert status == 200
        assert server.token not in html and "__WA_TOKEN__" not in html and "wa-token" not in html
        # Raw unauthenticated attest call is rejected.
        status, _, _ = request_json(server.base + "/api/attest", method="POST", body={"choice": "sole"})
        assert status == 403
        # Caller-supplied constant on consent does not bypass server-recorded attestation.
        status, _, body = request_json(
            server.base + "/api/consent", token=token, method="POST",
            body={"source_id": "browser:chromium:chrome:p1", "action": "enable", "attestation": SOLE_USER_ATTESTATION},
        )
        assert status == 400
        assert "attestation" in json.loads(body)["error"]
        status, _, body = request_json(server.base + "/api/state", token=token)
        assert json.loads(body)["sources"][0]["consent"] == "off"
        assert json.loads(body)["attestation"]["attested"] is False
        # Shared/family scope is refused server-side; only explicit sole-user authorization records attestation.
        status, _, _ = request_json(server.base + "/api/attest", token=token, method="POST", body={"choice": "shared"})
        assert status == 400
        status, _, body = request_json(server.base + "/api/attest", token=token, method="POST", body={"choice": "sole"})
        assert status == 200
        assert json.loads(body)["attestation"]["attested"] is True
        status, _, body = request_json(
            server.base + "/api/consent", token=token, method="POST",
            body={"source_id": "browser:chromium:chrome:p1", "action": "enable"},
        )
        assert status == 200
        payload = json.loads(body)
        assert payload["source"]["consent"] == "enabled"
        assert payload["attestation"]["attested"] is True
        assert payload["attestation"]["version"] == SOLE_USER_ATTESTATION
        assert payload["attestation"]["attested_at_utc_us"] > 0

    # A fresh store instance simulates an application restart: attestation and consent persist,
    # schema metadata contains no profile path or identifying data, and existing observations remain readable.
    reopened = ActogramStore(tmp_path / "attestation.sqlite3")
    reopened_service = DigitalActogramService(reopened, source_provider=lambda: discovered)
    restarted = reopened_service.state()
    assert restarted["attestation"]["attested"] is True
    assert restarted["sources"][0]["consent"] == "enabled"
    conn = sqlite3.connect(tmp_path / "attestation.sqlite3")
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    conn.close()
    assert meta["sole_user_attestation"] == SOLE_USER_ATTESTATION
    assert set(meta) >= {"schema_version", "device_id", "sole_user_attestation", "sole_user_attested_at_utc_us"}
    for sentinel in SENTINELS:
        assert sentinel not in json.dumps(meta)
    reopened_service.set_consent("browser:chromium:chrome:p1", "pause")
    paused_state = reopened_service.state()
    assert paused_state["sources"][0]["consent"] == "paused"
    assert paused_state["attestation"]["attested"] is True
    assert paused_state["history"]["observation_count"] == 0
    reopened_service.set_consent("browser:chromium:chrome:p1", "stop")
    assert reopened_service.state()["sources"][0]["consent"] == "off"


class RunningServer:
    def __init__(self, service, static_dir=None):
        self.server = DigitalActogramHTTPServer(("127.0.0.1", 0), service, static_dir=static_dir)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self):
        return "http://127.0.0.1:{}".format(self.server.server_address[1])

    @property
    def token(self):
        return self.server.token

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def request_json(url, token=None, method="GET", body=None, headers=None):
    all_headers = dict(headers or {})
    if token is not None:
        all_headers["X-WebActogram-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        all_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=all_headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8")


def test_loopback_http_api_serves_real_ui_and_full_export(tmp_path):
    history, visits = make_windows_chrome(tmp_path)
    discovered = discover_browser_sources(platform_name="win32", home=tmp_path / "home", env=windows_env(tmp_path))
    store = ActogramStore(tmp_path / "store.sqlite3")
    service = DigitalActogramService(store, source_provider=lambda: discovered)
    with RunningServer(service) as server:
        status, headers, html = request_json(server.base + "/")
        assert status == 200
        assert "Digital actogram" in html
        token = server.token
        assert token not in html and "__WA_TOKEN__" not in html and "wa-token" not in html
        assert "http://" not in html and "https://" not in html
        for asset in ("/app.js", "/r1a.css", "/app.css"):
            status, _, text = request_json(server.base + asset)
            assert status == 200 and len(text) > 50
            normalized = text.replace("http://www.w3.org/2000/svg", "").replace("http://127.0.0.1:PORT", "")
            assert "https://" not in normalized and "http://" not in normalized

        status, _, _ = request_json(server.base + "/api/state")
        assert status == 403
        status, _, _ = request_json(server.base + "/api/state", token="wrong")
        assert status == 403
        status, _, _ = request_json(server.base + "/api/state", token=token, headers={"Host": "evil.invalid"})
        assert status == 403

        status, _, body = request_json(server.base + "/api/state", token=token)
        assert status == 200
        state = json.loads(body)
        assert state["sources"][0]["consent"] == "off"
        assert state["storage"] == {"local_only": True, "retention": "all_stored_history"}
        assert state["capabilities"]["pairing_sync"] is True
        assert state["pairing"]["loopback_only"] is True and state["pairing"]["lan_exposure"] is False

        status, _, body = request_json(server.base + "/api/refresh", token=token, method="POST", body={})
        assert status == 200
        assert json.loads(body)["results"][0]["status"] == "skipped"

        status, _, _ = request_json(
            server.base + "/api/consent", token=token, method="POST",
            body={"source_id": "browser:chromium:chrome:p1", "action": "enable"},
        )
        assert status == 400
        status, _, _ = request_json(server.base + "/api/attest", token=token, method="POST", body={"choice": "sole"})
        assert status == 200
        status, _, body = request_json(
            server.base + "/api/consent", token=token, method="POST",
            body={"source_id": "browser:chromium:chrome:p1", "action": "enable"},
        )
        assert status == 200
        status, _, body = request_json(server.base + "/api/refresh", token=token, method="POST", body={})
        refresh = json.loads(body)
        assert refresh["results"][0]["inserted"] == len(visits)

        query = urllib.parse.urlencode({"start": "2025-03-30", "end": "2025-03-31", "bin": "30", "offset": "60"})
        status, _, body = request_json(server.base + "/api/view?" + query, token=token)
        assert status == 200
        view = json.loads(body)
        assert view["bins_per_day"] == 48
        counts = view["days"][0]["counts"]["browser:chromium:chrome:p1"]
        assert counts[2] == 1 and counts[3] == 1

        query = urllib.parse.urlencode({"date": "2025-03-30", "bin": "30", "index": "2", "offset": "60"})
        status, _, body = request_json(server.base + "/api/bin?" + query, token=token)
        assert status == 200
        details = json.loads(body)
        assert len(details["sources"][0]["timestamps"]) == 1

        status, _, body = request_json(server.base + "/api/export?format=json", token=token)
        assert status == 200
        exported = json.loads(body)
        assert len(exported["observations"]) == len(visits)
        status, _, csv_body = request_json(server.base + "/api/export?format=csv", token=token)
        assert status == 200
        assert csv_body.splitlines()[0] == "device_id,source_id,evidence_kind,timestamp_utc,timestamp_utc_us,observed_offset_minutes,cadence_seconds,acquired_utc_us"
        assert len(csv_body.strip().splitlines()) == len(visits) + 1
        for sentinel in SENTINELS:
            assert sentinel not in body and sentinel not in csv_body and sentinel not in html
        status, _, _ = request_json(server.base + "/api/view?start=bad&end=2025-01-01", token=token)
        assert status == 400
        status, _, _ = request_json(server.base + "/api/export?format=xml", token=token)
        assert status == 400
