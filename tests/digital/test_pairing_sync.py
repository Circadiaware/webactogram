"""Two-instance loopback pairing/sync tests with isolated synthetic stores only."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
import threading
import urllib.error
import urllib.request

import pytest

from webactogram.digital.live import WINDOWS_SOURCE_ID
from webactogram.digital.model import SourceDescriptor
from webactogram.digital.qr import encode_matrix, qr_svg
from webactogram.digital.service import (
    DigitalActogramService,
    PairAuthError,
    PairReplayError,
    validate_loopback_base_url,
)
from webactogram.digital.store import SOLE_USER_ATTESTATION, ActogramStore
from webactogram.digital.web import DigitalActogramHTTPServer

SECOND_US = 1_000_000
UTC = dt.timezone.utc


def us(y, m, d, hh=0, mm=0, ss=0):
    return int(dt.datetime(y, m, d, hh, mm, ss, tzinfo=UTC).timestamp()) * SECOND_US


class Server:
    def __init__(self, service, port=0):
        self.server = DigitalActogramHTTPServer(("127.0.0.1", port), service)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return "http://127.0.0.1:{}".format(self.server.server_address[1])

    @property
    def token(self):
        return self.server.token

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def call(url, token=None, method="GET", body=None, headers=None):
    all_headers = dict(headers or {})
    if token is not None:
        all_headers["X-WebActogram-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        all_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=all_headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, res.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def make_service(tmp_path, name, clock=None):
    service = DigitalActogramService(
        ActogramStore(tmp_path / name / "actogram.sqlite3"),
        source_provider=lambda: [],
        live_sources_provider=lambda: [],
        clock=clock,
    )
    service.store.ensure_source(SourceDescriptor("browser:covered", "Synthetic browser", "chromium", "indirect_history"))
    return service


def test_pure_qr_matches_known_reference_and_svg_is_inert():
    payload = "wa-pair://127.0.0.1:51234/ABCD2345"
    matrix = encode_matrix(payload)
    flattened = "".join("1" if cell else "0" for row in matrix for cell in row)
    assert hashlib.sha256(flattened.encode()).hexdigest() == "164fe3f18c40dfa107a222e1c0d5624199d31972942e69a1ad10a9d9a5feef54"
    svg = qr_svg(payload)
    assert svg.startswith("<svg ") and svg.endswith("</svg>")
    # Only the SVG XML namespace may contain an http:// string; no scripts, links, images or event handlers are emitted.
    without_xmlns = svg.replace('xmlns="http://www.w3.org/2000/svg"', "")
    assert "<script" not in svg.lower() and "href" not in svg.lower()
    assert "http://" not in without_xmlns and "https://" not in without_xmlns
    assert "onload" not in svg.lower() and "onclick" not in svg.lower() and "<image" not in svg.lower()
    with pytest.raises(ValueError):
        encode_matrix("x" * 54)
    assert validate_loopback_base_url("http://127.0.0.1:5000/") == "http://127.0.0.1:5000"
    for bad in ("http://example.com:5000", "https://127.0.0.1:5000", "http://127.0.0.1:5000/path", "http://127.0.0.1"):
        with pytest.raises(ValueError):
            validate_loopback_base_url(bad)


def test_two_instance_pair_sync_overlap_offline_reconnect_and_security(tmp_path):
    base_time = us(2025, 5, 25, 10, 0, 0)
    clock_a = {"now": base_time}
    clock_b = {"now": base_time}
    service_a = make_service(tmp_path, "a", clock=lambda: clock_a["now"])
    service_b = make_service(tmp_path, "b", clock=lambda: clock_b["now"])
    a_events = [base_time, base_time + 120 * SECOND_US, base_time + 300 * SECOND_US]
    b_events = [base_time + 120 * SECOND_US, base_time + 420 * SECOND_US]
    service_a.store.ingest_observations("browser:covered", "indirect_history", a_events)
    service_b.store.ingest_observations("browser:covered", "indirect_history", b_events)
    # One live run on A with two equal consecutive ticks is synced with its original device/cadence provenance.
    service_a.store.ensure_source(SourceDescriptor(WINDOWS_SOURCE_ID, "Synthetic live", "windows_live", "direct_input", capability_note="synthetic"))
    service_a.store.set_live_config(WINDOWS_SOURCE_ID, 60, 60)
    service_a.store.attest_sole_user()
    service_a.store.set_consent(WINDOWS_SOURCE_ID, "enabled")
    assert service_a.store.append_live_tick(WINDOWS_SOURCE_ID, "direct_input", base_time, 60, 60, 60) == "appended"
    assert service_a.store.append_live_tick(WINDOWS_SOURCE_ID, "direct_input", base_time + 60 * SECOND_US, 60, 60, 60) == "extended"

    server_a = Server(service_a)
    server_b = Server(service_b)
    try:
        # Unpaired and malformed requests are rejected before any import.
        status, _ = call(server_b.base + "/api/sync/push", method="POST", body=service_a.store.local_sync_payload())
        assert status == 401
        status, _ = call(
            server_b.base + "/api/sync/push", method="POST", body=service_a.store.local_sync_payload(),
            headers={"X-WA-Pair-Id": "pair_missing", "X-WA-Pair-Token": "wrong", "X-WA-Request-Id": "a" * 24, "X-WA-Timestamp": str(base_time)},
        )
        assert status == 401
        status, _ = call(server_b.base + "/api/pair/claim", method="POST", body={"code": "WRONG234", "device_id": service_a.store.device_id, "base_url": server_a.base})
        assert status == 400

        # Expired invite rejected; fresh invite works and raw code is hashed at rest.
        invite_expired = json.loads(call(server_a.base + "/api/pair/invite", token=server_a.token, method="POST", body={})[1])
        clock_a["now"] = base_time + 301 * SECOND_US
        status, _ = call(server_b.base + "/api/pair/join", token=server_b.token, method="POST", body={"inviter_url": server_a.base, "code": invite_expired["code"]})
        assert status == 400
        clock_a["now"] = base_time
        status, body = call(server_a.base + "/api/pair/invite", token=server_a.token, method="POST", body={})
        invite = json.loads(body)
        assert status == 200
        qr_without_xmlns = invite["qr_svg"].replace('xmlns="http://www.w3.org/2000/svg"', "")
        assert invite["qr_svg"].startswith("<svg ") and "http://" not in qr_without_xmlns and "https://" not in qr_without_xmlns
        assert "<script" not in invite["qr_svg"].lower() and "href" not in invite["qr_svg"].lower()
        assert invite["payload"].startswith("wa-pair://") and invite["code"] in invite["payload"]
        assert invite["url"] == server_a.base and invite["ttl_seconds"] == 300
        assert invite["code"].encode() not in (tmp_path / "a" / "actogram.sqlite3").read_bytes()

        # Self-pairing refused.
        status, _ = call(server_a.base + "/api/pair/join", token=server_a.token, method="POST", body={"inviter_url": server_a.base, "code": invite["code"]})
        assert status == 400

        # B claims A's invite via URL + short code; both directions exchange in one sync exchange.
        status, body = call(server_b.base + "/api/pair/join", token=server_b.token, method="POST", body={"inviter_url": server_a.base, "code": invite["code"]})
        assert status == 200
        joined = json.loads(body)
        assert joined["sync"]["results"][0]["status"] == "ok"
        # Invite is single use.
        status, _ = call(server_b.base + "/api/pair/claim", method="POST", body={"code": invite["code"], "device_id": "dev_" + "b" * 16, "base_url": server_b.base})
        assert status == 400

        a_device = service_a.store.device_id
        b_device = service_b.store.device_id
        assert a_device != b_device
        assert service_a.store.history_summary()["observation_count"] == len(a_events) + len(b_events)
        assert service_b.store.history_summary()["observation_count"] == len(a_events) + len(b_events)
        assert {row["device_id"] for row in service_a.store.read_observations()} == {a_device, b_device}
        assert {row["device_id"] for row in service_b.store.read_observations()} == {a_device, b_device}
        assert len(service_a.store.read_observations()) == len(a_events) + len(b_events)  # shared retry/overlap stored once per device
        b_runs = service_b.store.read_live_runs()
        assert len(b_runs) == 1 and b_runs[0]["device_id"] == a_device and b_runs[0]["tick_count"] == 2
        assert b_runs[0]["cadence_seconds"] == 60 and b_runs[0]["observed_offset_minutes"] == 60

        # Repeated sync is idempotent and adds no duplicates; union bin counts once while both devices remain inspectable.
        status, body = call(server_b.base + "/api/sync/now", token=server_b.token, method="POST", body={})
        assert status == 200
        repeated = json.loads(body)["results"][0]
        assert repeated["status"] == "ok" and repeated["imported"] == 0
        assert service_a.store.history_summary()["observation_count"] == len(a_events) + len(b_events)
        view = service_b.view("2025-05-25", "2025-05-25", 60, 0)
        assert view["days"][0]["counts"]["browser:covered"][10] == len(a_events) + len(b_events)
        assert view["days"][0]["occupied_bins"] == 1
        details = service_b.bin_details("2025-05-25", 60, 10, 0)
        device_ids = {item["device_id"] for item in details["sources"][0]["timestamps"]}
        assert device_ids == {a_device, b_device}
        live_details = service_b.bin_details("2025-05-25", 60, 10, 0)["live_sources"]
        assert live_details[0]["counts"]["direct_input"] == 2
        assert live_details[0]["timestamps"][0]["device_id"] == a_device

        # Pair credentials stay out of state/status/export payloads; status is public-only.
        status, body = call(server_a.base + "/api/pair/status", token=server_a.token)
        pairing = json.loads(body)
        pair_a = service_a.store.get_pair(pairing["pairs"][0]["pair_id"])
        token_secret = pair_a["pair_token"]
        assert token_secret not in body
        assert token_secret not in json.dumps(service_a.state())
        assert token_secret not in json.dumps(service_a.store.export_document())
        assert len(pairing["paired_devices"]) == 2 and pairing["loopback_only"] is True and pairing["lan_exposure"] is False
        assert {d["device_id"] for d in pairing["paired_devices"]} == {a_device, b_device}

        # Wrong pair token and device mismatch rejected; valid request accepted once and replay rejected.
        good_headers = {
            "Content-Type": "application/json",
            "X-WA-Pair-Id": pair_a["pair_id"],
            "X-WA-Pair-Token": token_secret,
            "X-WA-Request-Id": "0123456789abcdef01234567",
            "X-WA-Timestamp": str(base_time),
        }
        payload = service_b.store.local_sync_payload()
        status, _ = call(server_a.base + "/api/sync/push", method="POST", body=payload, headers=dict(good_headers, **{"X-WA-Pair-Token": "wrong"}))
        assert status == 401
        wrong_device_headers = dict(good_headers, **{"X-WA-Request-Id": "fedcba9876543210fedcba98"})
        status, _ = call(server_a.base + "/api/sync/push", method="POST", body={"device_id": "dev_" + "0" * 16, "observations": [], "live_runs": []}, headers=wrong_device_headers)
        assert status == 400
        status, _ = call(server_a.base + "/api/sync/push", method="POST", body=payload, headers=good_headers)
        assert status == 200
        status, _ = call(server_a.base + "/api/sync/push", method="POST", body=payload, headers=good_headers)
        assert status == 409

        # Malformed/prohibited-content payloads with valid credentials are rejected structurally.
        bad_payload = json.loads(json.dumps(payload))
        bad_payload["observations"][0]["title"] = "SENTINEL_FORBIDDEN_TITLE"
        fresh_headers = dict(good_headers, **{"X-WA-Request-Id": "abcdef0123456789abcdef01"})
        status, _ = call(server_a.base + "/api/sync/push", method="POST", body=bad_payload, headers=fresh_headers)
        assert status == 400
        assert "SENTINEL_FORBIDDEN_TITLE" not in (tmp_path / "a" / "actogram.sqlite3").read_bytes().decode("latin1")

        # Offline peer: local data is preserved and sync status shows offline; reconnect reconciles idempotently.
        b_port = server_b.server.server_address[1]
        server_b.stop()
        new_event = base_time + 900 * SECOND_US
        service_a.store.ingest_observations("browser:covered", "indirect_history", [new_event])
        offline = service_a.sync_peer()
        assert offline["results"][0]["status"] == "offline"
        assert service_a.store.history_summary()["observation_count"] == len(a_events) + len(b_events) + 1
        assert service_a.state()["pairs"][0]["last_sync_status"] == "offline"
        server_b = Server(service_b, port=b_port)
        reconnected = service_a.sync_peer()
        assert reconnected["results"][0]["status"] == "ok"
        assert reconnected["results"][0]["imported"] == 0
        assert service_a.store.history_summary()["observation_count"] == len(a_events) + len(b_events) + 1
        b_obs = service_b.store.read_observations()
        assert len(b_obs) == len(a_events) + len(b_events) + 1
        assert new_event in {row["timestamp_utc_us"] for row in b_obs}
        assert service_a.state()["pairs"][0]["last_sync_status"] == "ok"
    finally:
        server_a.stop()
        try:
            server_b.stop()
        except Exception:
            pass


def test_receive_sync_push_rejects_replay_and_stale_or_bad_credentials_directly(tmp_path):
    service = make_service(tmp_path, "c")
    service.store.add_pair("pair_direct", "dev_" + "1" * 16, "http://127.0.0.1:12345", "secret-token", "Peer", created_utc_us=1)
    with pytest.raises(PairAuthError):
        service.receive_sync_push("pair_direct", "bad", "0123456789abcdef01234567", str(service._clock()), {"device_id": "dev_" + "1" * 16, "observations": [], "live_runs": []})
    with pytest.raises(PairAuthError):
        service.receive_sync_push("pair_direct", "secret-token", "short", str(service._clock()), {"device_id": "dev_" + "1" * 16, "observations": [], "live_runs": []})
    stale = str(service._clock() - 400_000_000)
    with pytest.raises(PairAuthError):
        service.receive_sync_push("pair_direct", "secret-token", "0123456789abcdef01234567", stale, {"device_id": "dev_" + "1" * 16, "observations": [], "live_runs": []})
    payload = {"device_id": "dev_" + "1" * 16, "observations": [], "live_runs": []}
    result = service.receive_sync_push("pair_direct", "secret-token", "0123456789abcdef01234567", str(service._clock()), payload)
    assert result["device_id"] == service.store.device_id
    with pytest.raises(PairReplayError):
        service.receive_sync_push("pair_direct", "secret-token", "0123456789abcdef01234567", str(service._clock()), payload)
