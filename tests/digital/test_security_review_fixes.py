"""Regression tests for independent security/privacy review findings on desktop pairing/sync."""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from webactogram.digital.lan import LanRejected, claim_pair_lan, discover_lan_hosts
from webactogram.digital.live import WINDOWS_SOURCE_ID
from webactogram.digital.model import SourceDescriptor
from webactogram.digital.service import DigitalActogramService
from webactogram.digital.store import ActogramStore
from webactogram.digital.web import DigitalActogramHTTPServer


class LoopbackServer:
    def __init__(self, service):
        self.server = DigitalActogramHTTPServer(("127.0.0.1", 0), service)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:{}".format(self.server.server_address[1])

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def make_service(tmp_path, name, lan_host=None):
    service = DigitalActogramService(
        ActogramStore(tmp_path / name / "actogram.sqlite3"),
        source_provider=lambda: [],
        live_sources_provider=lambda: [],
    )
    service.store.ensure_source(SourceDescriptor("browser:covered", "Synthetic browser", "chromium", "indirect_history"))
    if lan_host:
        service.lan_manager._hosts_provider = lambda: [lan_host]
    return service


def test_extended_live_run_sync_propagates_exact_ticks_and_preserves_monotonic_merge(tmp_path):
    service_a = make_service(tmp_path, "a")
    service_b = make_service(tmp_path, "b")
    server_a = LoopbackServer(service_a)
    server_b = LoopbackServer(service_b)
    try:
        base = int(time.time()) * 1_000_000 - 3600_000_000
        service_a.store.add_pair("pair_live", service_b.store.device_id, server_b.base, "token-live", "Peer B")
        service_b.store.add_pair("pair_live", service_a.store.device_id, server_a.base, "token-live", "Peer A")
        service_a.store.ensure_source(SourceDescriptor(WINDOWS_SOURCE_ID, "Synthetic live", "windows_live", "direct_input", capability_note="synthetic"))
        service_a.store.set_live_config(WINDOWS_SOURCE_ID, 60, 60)
        service_a.store.attest_sole_user()
        service_a.store.set_consent(WINDOWS_SOURCE_ID, "enabled")
        assert service_a.store.append_live_tick(WINDOWS_SOURCE_ID, "direct_input", base, 60, 60, 60) == "appended"
        first = service_a.sync_peer("pair_live")["results"][0]
        assert first["status"] == "ok"
        runs_b = service_b.store.read_live_runs(source_id=WINDOWS_SOURCE_ID)
        assert len(runs_b) == 1 and runs_b[0]["tick_count"] == 1

        # Sender extends the same consecutive equal run from 1 to 3 ticks.
        assert service_a.store.append_live_tick(WINDOWS_SOURCE_ID, "direct_input", base + 60_000_000, 60, 60, 60) == "extended"
        assert service_a.store.append_live_tick(WINDOWS_SOURCE_ID, "direct_input", base + 120_000_000, 60, 60, 60) == "extended"
        second = service_a.sync_peer("pair_live")["results"][0]
        assert second["status"] == "ok"
        runs_b = service_b.store.read_live_runs(source_id=WINDOWS_SOURCE_ID)
        assert len(runs_b) == 1 and runs_b[0]["tick_count"] == 3
        assert [tick["timestamp_utc_us"] for tick in service_b.store.expand_live_runs(runs_b)] == [
            base, base + 60_000_000, base + 120_000_000
        ]

        # Duplicate resync is idempotent; stale older page (tick_count=1) cannot shrink the merged run.
        repeat = service_a.sync_peer("pair_live")["results"][0]
        assert repeat["status"] == "ok" and repeat["imported"] == 0
        stale = service_b.store.import_sync_payload({
            "device_id": service_a.store.device_id,
            "observations": [],
            "live_runs": [{
                "device_id": service_a.store.device_id, "source_id": WINDOWS_SOURCE_ID, "state": "direct_input",
                "cadence_seconds": 60, "window_seconds": 60, "observed_offset_minutes": 60,
                "start_utc_us": base, "tick_count": 1, "acquired_utc_us": base,
            }],
        })
        assert stale["live_runs_extended"] == 0 and stale["live_runs_duplicates"] == 1
        assert service_b.store.read_live_runs(source_id=WINDOWS_SOURCE_ID)[0]["tick_count"] == 3

        # Conflicting immutable run attributes are rejected rather than silently merged.
        with pytest.raises(ValueError):
            service_b.store.import_sync_payload({
                "device_id": service_a.store.device_id,
                "observations": [],
                "live_runs": [{
                    "device_id": service_a.store.device_id, "source_id": WINDOWS_SOURCE_ID, "state": "monitored_quiet",
                    "cadence_seconds": 60, "window_seconds": 60, "observed_offset_minutes": 60,
                    "start_utc_us": base, "tick_count": 4, "acquired_utc_us": base,
                }],
            })
        assert service_b.store.read_live_runs(source_id=WINDOWS_SOURCE_ID)[0]["tick_count"] == 3
    finally:
        server_a.stop()
        server_b.stop()


def _lan_host_or_skip():
    hosts = discover_lan_hosts()
    if not hosts:
        pytest.skip("no private non-loopback interface available")
    return hosts[0]


def test_lan_origin_pair_rejects_loopback_peer_url_without_token_or_invite_leak(tmp_path):
    host = _lan_host_or_skip()
    service = make_service(tmp_path, "lan-ssrf", lan_host=host)
    lan = service.enable_lan_share(host=host, ttl_seconds=300)
    invite = service.create_invite(lan["base_url"])
    trap = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    trap.bind(("127.0.0.1", 0))
    trap.listen(1)
    trap.settimeout(0.6)
    trap_port = trap.getsockname()[1]
    try:
        with pytest.raises(LanRejected):
            claim_pair_lan(lan["base_url"], invite["code"], "dev_" + "7" * 16, "http://127.0.0.1:{}".format(trap_port))
        # No loopback connection, no pair/token stored and invite remains unconsumed for a legitimate encrypted peer.
        with pytest.raises(socket.timeout):
            trap.accept()
        assert service.store.list_pairs() == []
        assert service.store.active_invite_hashes() != []
        # Also reject raw loopback HTTP claim carrying base_url via LAN transport before any import or token issuance.
        with pytest.raises(LanRejected):
            claim_pair_lan(lan["base_url"], invite["code"], "dev_" + "7" * 16, "http://127.0.0.1:9")
        assert service.store.list_pairs() == []
    finally:
        trap.close()
        service.disable_lan_share()


def test_bounded_batched_sync_exceeds_2mib_payload_over_http_and_lan(tmp_path):
    long_source = "browser:" + "x" * 110
    # Loopback HTTP batching
    service_a = make_service(tmp_path, "big-a")
    service_b = make_service(tmp_path, "big-b")
    service_a.store.ensure_source(SourceDescriptor(long_source, "Long synthetic source", "chromium", "indirect_history"))
    service_b.store.ensure_source(SourceDescriptor(long_source, "Long synthetic source", "chromium", "indirect_history"))
    base = 1_750_000_000_000_000
    a_stamps = [base + i * 1000 for i in range(9500)]
    b_stamps = [base + 10_000_000 + i * 1000 for i in range(1500)]
    service_a.store.ingest_observations(long_source, "indirect_history", a_stamps)
    service_b.store.ingest_observations(long_source, "indirect_history", b_stamps)
    full_payload = service_a.store.local_sync_payload()
    assert len(json.dumps(full_payload)) > 2 * 1024 * 1024
    page = service_a.store.local_sync_page(0, 0)
    assert len(page["observations"]) == 1500 and len(json.dumps(page)) < 1024 * 1024
    server_a = LoopbackServer(service_a)
    server_b = LoopbackServer(service_b)
    try:
        service_a.store.add_pair("pair_http", service_b.store.device_id, server_b.base, "http-token", "Peer B")
        service_b.store.add_pair("pair_http", service_a.store.device_id, server_a.base, "http-token", "Peer A")
        result = service_a.sync_peer("pair_http")["results"][0]
        assert result["status"] == "ok"
        assert service_a.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
        assert service_b.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
        assert {row["device_id"] for row in service_b.store.read_observations()} == {service_a.store.device_id, service_b.store.device_id}
        repeat = service_a.sync_peer("pair_http")["results"][0]
        assert repeat["status"] == "ok" and repeat["imported"] == 0
        assert service_a.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
        assert service_b.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
    finally:
        server_a.stop()
        server_b.stop()

    # Encrypted LAN batching with the same >2 MiB history requirement
    host = _lan_host_or_skip()
    lan_a = make_service(tmp_path, "big-lan-a", lan_host=host)
    lan_b = make_service(tmp_path, "big-lan-b", lan_host=host)
    lan_a.store.ensure_source(SourceDescriptor(long_source, "Long synthetic source", "chromium", "indirect_history"))
    lan_b.store.ensure_source(SourceDescriptor(long_source, "Long synthetic source", "chromium", "indirect_history"))
    lan_a.store.ingest_observations(long_source, "indirect_history", a_stamps)
    lan_b.store.ingest_observations(long_source, "indirect_history", b_stamps)
    share_a = lan_a.enable_lan_share(host=host, ttl_seconds=300)
    share_b = lan_b.enable_lan_share(host=host, ttl_seconds=300)
    try:
        invite = lan_a.create_invite(share_a["base_url"])
        joined = lan_b.claim_invite(invite["url"], invite["code"], "http://127.0.0.1:9", own_lan_base_url=share_b["base_url"])
        assert joined["sync"]["results"][0]["status"] == "ok"
        assert lan_a.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
        assert lan_b.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
        again = lan_a.sync_peer()["results"][0]
        assert again["status"] == "ok" and again["imported"] == 0
        assert lan_b.store.history_summary()["observation_count"] == len(a_stamps) + len(b_stamps)
    finally:
        lan_a.disable_lan_share()
        lan_b.disable_lan_share()


def test_posix_permissions_are_hardened_only_on_posix(tmp_path):
    source = (ActogramStore.__module__ and __import__("inspect").getsource(ActogramStore))
    assert 'os.name != "posix"' in source
    assert "0o700" in source and "0o600" in source
    if os.name != "posix":
        pytest.skip("POSIX chmod assertions are only directly exercised on POSIX hosts")
    store_path = tmp_path / "private-dir" / "actogram.sqlite3"
    store = ActogramStore(store_path)
    assert os.stat(store_path.parent).st_mode & 0o777 == 0o700
    assert os.stat(store_path).st_mode & 0o777 == 0o600


def test_lan_disable_closes_already_accepted_socket_quickly(tmp_path):
    host = _lan_host_or_skip()
    service = make_service(tmp_path, "close-active", lan_host=host)
    lan = service.enable_lan_share(host=host, ttl_seconds=300)
    client = socket.create_connection((host, lan["port"]), timeout=3)
    time.sleep(0.2)
    started = time.time()
    service.disable_lan_share()
    client.settimeout(2.0)
    try:
        data = client.recv(16)
    except OSError:
        data = b""
    elapsed = time.time() - started
    client.close()
    assert data == b""
    assert elapsed < 1.5
