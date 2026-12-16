"""Synthetic live sampling engine tests with injected clock and input probe; never samples host input."""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.request

import pytest

from webactogram.digital.collector import run_foreground
from webactogram.digital.live import (
    LINUX_SOURCE_ID,
    MACOS_SOURCE_ID,
    WINDOWS_SOURCE_ID,
    LiveSample,
    classify_idle_seconds,
    classify_windows_recency,
    default_live_sources,
    linux_capability,
    macos_capability,
    parse_ioreg_hid_idle_ns,
)
from webactogram.digital.model import SourceDescriptor
from webactogram.digital.service import DigitalActogramService
from webactogram.digital.store import SOLE_USER_ATTESTATION, ActogramStore
from webactogram.digital.web import DigitalActogramHTTPServer

BASE_US = 1_748_000_000_000_000  # 2025-05-25T03:33:20Z, exact UTC microsecond base
MINUTE_US = 60_000_000
SECOND_US = 1_000_000


class FakeProbe:
    capability = staticmethod(lambda: {"available": True, "adapter": "fake_injected", "code": "fake_ok"})

    def __init__(self, queue):
        self.queue = queue
        self.calls = 0

    def sample(self, now_utc_us, window_seconds):
        self.calls += 1
        if not self.queue:
            return LiveSample("unavailable", 60, "fake_exhausted")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class MutableClock:
    def __init__(self, start_us=BASE_US):
        self.now = start_us

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += int(seconds * SECOND_US)
        return self.now


def live_descriptor():
    return SourceDescriptor(
        source_id=WINDOWS_SOURCE_ID,
        label="Synthetic live input probe",
        family="windows_live",
        evidence_kind="direct_input",
        capability_note="Synthetic injected probe for automated tests; never samples host input.",
    )


def make_live_service(tmp_path, probe_queue, start_us=BASE_US, sleep=None):
    clock = MutableClock(start_us)
    probe = FakeProbe(probe_queue)
    store = ActogramStore(tmp_path / "live.sqlite3")
    service = DigitalActogramService(
        store,
        source_provider=lambda: [],
        live_sources_provider=lambda: [live_descriptor()],
        probe_provider=lambda source_id: probe,
        clock=clock,
    )
    return service, store, clock, probe


def test_pure_capability_and_recency_functions():
    assert classify_windows_recency(100_000, 105_000, 10) == "direct_input"
    assert classify_windows_recency(100_000, 105_001, 5) == "monitored_quiet"
    assert classify_windows_recency(0xFFFFFF00, 0x00000100, 1) == "direct_input"
    assert classify_windows_recency(0xFFFF0000, 0x00000100, 1) == "monitored_quiet"
    with pytest.raises(ValueError):
        classify_windows_recency(True, 100, 5)
    with pytest.raises(ValueError):
        classify_windows_recency(1, 2, 0)

    assert parse_ioreg_hid_idle_ns('  "HIDIdleTime" = 123456789\n') == 123456789
    assert parse_ioreg_hid_idle_ns("no idle field") is None
    assert classify_idle_seconds(3, 5) == "direct_input"
    assert classify_idle_seconds(6, 5) == "monitored_quiet"
    assert classify_idle_seconds(None, 5) == "unavailable"

    no_display = linux_capability({})
    assert no_display["available"] is False and no_display["code"] == "no_display_session"
    wayland = linux_capability({"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"})
    assert wayland["available"] is False and wayland["code"] == "linux_compositor_no_portable_input_recency_api"
    assert macos_capability(which=lambda name: "/usr/sbin/ioreg" if name == "ioreg" else None)["available"] is True
    assert macos_capability(which=lambda name: None)["code"] == "ioreg_not_found"
    assert default_live_sources("linux")[0].source_id == LINUX_SOURCE_ID
    assert default_live_sources("darwin")[0].source_id == MACOS_SOURCE_ID
    assert default_live_sources("win32")[0].source_id == WINDOWS_SOURCE_ID
    assert "never hooks" in default_live_sources("win32")[0].capability_note.lower()


def test_live_engine_distinct_states_lossless_runs_gaps_pause_resume_and_multi_day(tmp_path):
    queue = [
        LiveSample("direct_input", 60),
        LiveSample("direct_input", 60),
        LiveSample("monitored_quiet", 60),
        LiveSample("unavailable", 60, "probe_unavailable"),
        LiveSample("monitored_quiet", 60),
        LiveSample("monitored_quiet", 60),
    ]
    service, store, clock, probe = make_live_service(tmp_path, queue)
    state = service.state()
    assert state["schema_version"] == "4"
    assert state["capabilities"]["live_polling"] is True
    assert state["sources"][0]["is_live"] is True
    assert state["sources"][0]["consent"] == "off"

    # Opt-in attestation and explicit configuration are required before any sample.
    with pytest.raises(ValueError):
        service.configure_live(WINDOWS_SOURCE_ID, 0)
    with pytest.raises(ValueError):
        service.configure_live(WINDOWS_SOURCE_ID, 60, 0)
    assert service.poll_live_once()["results"][0]["status"] == "skipped"
    assert probe.calls == 0
    service.configure_live(WINDOWS_SOURCE_ID, 60, 60)
    assert service.poll_live_once()["results"][0]["status"] == "skipped"
    assert probe.calls == 0
    with pytest.raises(ValueError):
        service.set_consent(WINDOWS_SOURCE_ID, "enable")
    service.attest_sole_user("sole")
    service.set_consent(WINDOWS_SOURCE_ID, "enable")

    expected = []
    outcomes = []
    for index in range(6):
        now = clock()
        result = service.poll_live_once()["results"][0]
        outcomes.append(result["status"])
        expected.append(
            {
                "source_id": WINDOWS_SOURCE_ID,
                "state": result["state"],
                "timestamp_utc_us": now,
                "cadence_seconds": 60,
                "window_seconds": 60,
                "observed_offset_minutes": 60,
            }
        )
        clock.advance(60)
    assert outcomes == ["appended", "extended", "appended", "appended", "appended", "extended"]
    runs = store.read_live_runs()
    assert [(r["state"], r["tick_count"]) for r in runs] == [
        ("direct_input", 2),
        ("monitored_quiet", 1),
        ("unavailable", 1),
        ("monitored_quiet", 2),
    ]
    assert store.expand_live_runs(runs) == expected
    # Distinct states are never conflated: unavailable is its own run and view row.
    assert runs[1]["state"] == "monitored_quiet" and runs[2]["state"] == "unavailable"

    # Duplicate tick is idempotent with force; normal poll is not due before cadence.
    clock.now = expected[-1]["timestamp_utc_us"]
    assert service.poll_live_once()["results"][0]["reason"] == "not_due"
    assert service.poll_live_once(force=True)["results"][0]["status"] == "duplicate"
    assert store.expand_live_runs(store.read_live_runs()) == expected

    # Gap of three missing ticks is not filled and not merged into an equal adjacent run.
    clock.advance(4 * 60)
    gap_tick = clock()
    queue[:] = [LiveSample("monitored_quiet", 60)]
    result = service.poll_live_once()["results"][0]
    assert result["status"] == "appended" and result["state"] == "monitored_quiet"
    runs_after_gap = store.read_live_runs()
    assert runs_after_gap[-1]["start_utc_us"] == gap_tick
    assert runs_after_gap[-1]["tick_count"] == 1
    expanded = store.expand_live_runs(runs_after_gap)
    assert gap_tick - expanded[-2]["timestamp_utc_us"] == 4 * 60 * SECOND_US
    assert all(not (expanded[-2]["timestamp_utc_us"] < t["timestamp_utc_us"] < gap_tick) for t in expanded)

    # Cadence and observed offset changes create new runs while preserving original cadence/offset on old ticks.
    clock.advance(60)
    service.configure_live(WINDOWS_SOURCE_ID, 30, 30)
    queue[:] = [LiveSample("direct_input", 120)]
    tick_new_cadence = clock()
    assert service.poll_live_once()["results"][0]["state"] == "direct_input"
    runs_new = store.read_live_runs()
    assert runs_new[-1]["cadence_seconds"] == 30 and runs_new[-1]["window_seconds"] == 30 and runs_new[-1]["observed_offset_minutes"] == 120
    assert runs_new[0]["cadence_seconds"] == 60 and runs_new[0]["observed_offset_minutes"] == 60
    assert runs_new[-1]["start_utc_us"] == tick_new_cadence

    # Probe exceptions become unavailable, never quiet.
    clock.advance(30)
    queue[:] = [RuntimeError("injected probe failure")]
    result = service.poll_live_once()["results"][0]
    assert result["state"] == "unavailable" and result["capability_code"] == "probe_error"

    # Multi-day appends keep every earlier run and expand with exact spacing.
    clock.advance(2 * 86400)
    queue[:] = [LiveSample("monitored_quiet", 120)]
    service.poll_live_once()
    all_runs = store.read_live_runs()
    assert len(all_runs) == len(runs_new) + 2
    assert all_runs[0]["start_utc_us"] == BASE_US
    expanded_all = store.expand_live_runs(all_runs)
    assert len(expanded_all) == sum(r["tick_count"] for r in all_runs)
    assert expanded_all[-1]["timestamp_utc_us"] == clock.now

    # Pause and stop produce no samples, preserve the full history, and resume appends a new run.
    snapshot = store.expand_live_runs(store.read_live_runs())
    service.set_consent(WINDOWS_SOURCE_ID, "pause")
    calls_before_pause = probe.calls
    clock.advance(30)
    assert service.poll_live_once()["results"][0]["status"] == "skipped"
    assert probe.calls == calls_before_pause
    assert store.expand_live_runs(store.read_live_runs()) == snapshot
    service.set_consent(WINDOWS_SOURCE_ID, "stop")
    clock.advance(30)
    assert service.poll_live_once()["results"][0]["reason"] == "off"
    assert store.expand_live_runs(store.read_live_runs()) == snapshot
    service.set_consent(WINDOWS_SOURCE_ID, "enable")
    clock.advance(30)
    queue[:] = [LiveSample("direct_input", 120)]
    result = service.poll_live_once()["results"][0]
    assert result["status"] == "appended" and result["state"] == "direct_input"
    assert store.expand_live_runs(store.read_live_runs())[:-1] == snapshot

    # Tape and JSON export remain allowlisted, lossless and content-free.
    tape = service.live_tape(limit_ticks=200)
    assert tape["sources"][0]["source_id"] == WINDOWS_SOURCE_ID
    assert any(item.get("gap") for item in tape["ticks"])
    assert tape["ticks"][-1]["state"] == "direct_input"
    exported = store.export_document()
    assert exported["live_configs"][0]["cadence_seconds"] == 30
    exported_runs = exported["live_runs"]
    assert sum(r["tick_count"] for r in exported_runs) == sum(r["tick_count"] for r in store.read_live_runs())
    allowed_run_keys = {
        "device_id", "source_id", "state", "cadence_seconds", "window_seconds",
        "observed_offset_minutes", "start_utc_us", "tick_count", "acquired_utc_us",
    }
    assert all(set(r) <= allowed_run_keys for r in exported_runs)
    blob = json.dumps({"tape": tape, "export": exported})
    for forbidden in ("SENTINEL", "url", "title", "page_content", "profile_path"):
        assert forbidden not in blob
    conn = sqlite3.connect(tmp_path / "live.sqlite3")
    columns = [row[1] for row in conn.execute("PRAGMA table_info(live_runs)")]
    conn.close()
    assert set(columns) == allowed_run_keys


def test_live_view_bin_details_and_tape_gap_semantics(tmp_path):
    # Ticks in three separate hours and bins: direct_input at 00:05, quiet at 01:05, unavailable at 02:05
    # plus a separated quiet tick after a gap that must not be merged or shown as covered quiet.
    import datetime as _dt

    start = int(_dt.datetime(2025, 5, 25, 16, 5, tzinfo=_dt.timezone.utc).timestamp()) * SECOND_US  # 00:05 local UTC+8
    queue = [
        LiveSample("direct_input", 480),
        LiveSample("monitored_quiet", 480),
        LiveSample("unavailable", 480, "probe_failed"),
    ]
    service, store, clock, probe = make_live_service(tmp_path, queue, start_us=start)
    service.configure_live(WINDOWS_SOURCE_ID, 3600, 3600)
    service.attest_sole_user("sole")
    service.set_consent(WINDOWS_SOURCE_ID, "enable")
    for _ in range(3):
        service.poll_live_once()
        clock.advance(3600)
    # After a two-hour gap (no samples), add one monitored_quiet at 05:05 local.
    clock.advance(2 * 3600)
    queue[:] = [LiveSample("monitored_quiet", 480)]
    service.poll_live_once()

    # Display offset +480 minutes gives local dates 2025-05-26 00:05, 01:05, 02:05, 05:05.
    view = service.view("2025-05-26", "2025-05-26", bin_minutes=60, offset_minutes=480)
    day = view["days"][0]
    live = day["live"][WINDOWS_SOURCE_ID]
    assert live["direct_input"][0] == 1
    assert live["monitored_quiet"][1] == 1
    assert live["unavailable"][2] == 1
    assert live["monitored_quiet"][3] == 0 and live["monitored_quiet"][4] == 0  # gap not filled as quiet
    assert live["monitored_quiet"][5] == 1
    assert day["counts"][WINDOWS_SOURCE_ID] == [0] * 24  # no promoted indirect/historical timestamps
    assert view["view_live_tick_count"] == 4

    direct_details = service.bin_details("2025-05-26", 60, 0, 480)
    assert direct_details["live_sources"][0]["counts"]["direct_input"] == 1
    assert direct_details["live_sources"][0]["timestamps"][0]["observed_offset_minutes"] == 480
    quiet_details = service.bin_details("2025-05-26", 60, 1, 480)
    assert quiet_details["live_sources"][0]["counts"]["monitored_quiet"] == 1
    unavail_details = service.bin_details("2025-05-26", 60, 2, 480)
    assert unavail_details["live_sources"][0]["counts"]["unavailable"] == 1
    gap_details = service.bin_details("2025-05-26", 60, 4, 480)
    assert gap_details["sources"] == [] and gap_details["live_sources"] == []

    tape = service.live_tape(limit_ticks=50)
    gap_markers = [item for item in tape["ticks"] if item.get("gap")]
    assert len(gap_markers) == 1
    assert gap_markers[0]["source_id"] == WINDOWS_SOURCE_ID
    assert gap_markers[0]["until_utc_us"] - gap_markers[0]["after_utc_us"] == 3 * 3600 * SECOND_US
    non_gaps = [item for item in tape["ticks"] if not item.get("gap")]
    assert [item["state"] for item in non_gaps] == ["direct_input", "monitored_quiet", "unavailable", "monitored_quiet"]


def test_live_http_endpoints_and_foreground_collector_loop(tmp_path):
    queue = [LiveSample("direct_input", 60), LiveSample("monitored_quiet", 60)]
    service, store, clock, probe = make_live_service(tmp_path, queue)
    server = DigitalActogramHTTPServer(("127.0.0.1", 0), service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:{}".format(server.server_address[1])

    def call(path, payload=None):
        headers = {"X-WebActogram-Token": server.token}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method="POST" if payload is not None else "GET")
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, response.read().decode()

    try:
        status, body = call("/api/live/config", {"source_id": WINDOWS_SOURCE_ID, "cadence_seconds": 60, "window_seconds": 60})
        assert status == 200 and json.loads(body)["config"]["cadence_seconds"] == 60
        status, body = call("/api/attest", {"choice": "sole"})
        assert status == 200
        status, body = call("/api/consent", {"source_id": WINDOWS_SOURCE_ID, "action": "enable"})
        assert status == 200
        status, body = call("/api/live/tick", {})
        result = json.loads(body)["results"][0]
        assert result["status"] == "appended" and result["state"] == "direct_input"
        clock.advance(60)
        status, body = call("/api/live/tick", {})
        result = json.loads(body)["results"][0]
        assert result["status"] == "appended" and result["state"] == "monitored_quiet"
        status, body = call("/api/live/tape?limit=20")
        tape = json.loads(body)
        assert len([item for item in tape["ticks"] if not item.get("gap")]) == 2
        assert tape["sources"][0]["live_config"]["cadence_seconds"] == 60
        status, body = call("/api/state")
        assert json.loads(body)["live_summary"]["tick_count"] == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    # Foreground loop uses injected service; it stops at its bounded iteration count and never sleeps in tests.
    class FakeLoopService:
        def __init__(self):
            self.n = 0

        def poll_live_once(self):
            self.n += 1
            return {"results": [{"status": "appended" if self.n == 1 else "skipped"}]}

    sleeps = []
    fake = FakeLoopService()
    events = run_foreground(fake, sleep_seconds=1.5, max_iterations=3, sleep=sleeps.append)
    assert fake.n == 3 and sleeps == [1.5, 1.5]
    assert len(events) == 3 and events[0][0]["status"] == "appended"
