"""Authenticated-encryption LAN transport tests; explicit non-loopback bind only on a local private interface."""

from __future__ import annotations

import json
import secrets
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from webactogram.digital import crypto
from webactogram.digital.lan import (
    LanEncryptedServer,
    LanRejected,
    claim_pair_lan,
    discover_lan_hosts,
    push_sync_lan,
    validate_lan_base_url,
)
from webactogram.digital.model import SourceDescriptor
from webactogram.digital.service import DigitalActogramService
from webactogram.digital.store import SOLE_USER_ATTESTATION, ActogramStore
from webactogram.digital.web import DigitalActogramHTTPServer


def test_crypto_rfc7748_and_chacha20_reference_vectors_and_aead_tamper():
    alice_priv = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
    alice_pub = bytes.fromhex("8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")
    bob_priv = bytes.fromhex("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb")
    bob_pub = bytes.fromhex("de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f")
    shared = bytes.fromhex("4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742")
    assert crypto.x25519_public(alice_priv) == alice_pub
    assert crypto.x25519_public(bob_priv) == bob_pub
    assert crypto.x25519_shared(alice_priv, bob_pub) == shared
    assert crypto.x25519_shared(bob_priv, alice_pub) == shared

    key = bytes(range(32))
    nonce16 = bytes(range(16))
    plaintext = b"webactogram lan test known vector"
    expected = bytes.fromhex("c13e12c6758ee8e80f017bc6b438a43732fa7c55bd11b91e80e203a0d082f98c10")
    assert crypto.chacha20_xor(key, nonce16[4:], plaintext, counter=int.from_bytes(nonce16[:4], "little")) == expected

    enc_key = secrets.token_bytes(32)
    mac_key = secrets.token_bytes(32)
    frame = crypto.seal_frame(enc_key, mac_key, b"req", b'{"safe":"value"}')
    assert b"safe" not in frame and b"value" not in frame
    assert crypto.open_frame(enc_key, mac_key, b"req", frame) == b'{"safe":"value"}'
    with pytest.raises(crypto.TransportCryptoError):
        crypto.open_frame(enc_key, mac_key, b"req", frame[:-1] + bytes([frame[-1] ^ 1]))
    with pytest.raises(crypto.TransportCryptoError):
        crypto.open_frame(enc_key, secrets.token_bytes(32), b"req", frame)
    with pytest.raises(crypto.TransportCryptoError):
        crypto.open_frame(enc_key, mac_key, b"resp", frame)
    with pytest.raises(crypto.TransportCryptoError):
        crypto.x25519_shared(alice_priv, bytes(32))
    assert crypto.hkdf_sha256(b"ikm", b"salt", b"info", 64) == crypto.hkdf_sha256(b"ikm", b"salt", b"info", 64)
    assert validate_lan_base_url("wa-lan://192.168.1.20:5000/") == "wa-lan://192.168.1.20:5000"
    for bad in ("http://192.168.1.20:5000", "wa-lan://127.0.0.1:5000", "wa-lan://8.8.8.8:5000", "wa-lan://192.168.1.20/path", "wa-lan://192.168.1.20:0"):
        with pytest.raises(ValueError):
            validate_lan_base_url(bad)


def _lan_host_or_skip():
    hosts = discover_lan_hosts()
    if not hosts:
        pytest.skip("no private non-loopback local interface available on this machine")
    return hosts[0]


class HttpServer:
    def __init__(self, service):
        self.server = DigitalActogramHTTPServer(("127.0.0.1", 0), service)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:{}".format(self.server.server_address[1])
        self.token = self.server.token

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def call(url, token=None, method="GET", body=None, headers=None, expect_error=False):
    h = dict(headers or {})
    if token is not None:
        h["X-WebActogram-Token"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return res.status, res.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def make_service(tmp_path, name, lan_host=None):
    service = DigitalActogramService(
        ActogramStore(tmp_path / name / "actogram.sqlite3"),
        source_provider=lambda: [],
        live_sources_provider=lambda: [],
    )
    service.store.ensure_source(SourceDescriptor("browser:lan-test", "Synthetic LAN source", "chromium", "indirect_history", capability_note="synthetic"))
    if lan_host is not None:
        service.lan_manager._hosts_provider = lambda: [lan_host]
    return service


def add_recent_observations(service, count, base_offset=0):
    now_us = int(time.time()) * 1_000_000
    stamps = [now_us - (6 + base_offset + i) * 600 * 1_000_000 for i in range(count)]
    service.store.ingest_observations("browser:lan-test", "indirect_history", stamps)
    return stamps


def test_lan_listener_default_is_off_explicit_enable_tears_down_on_stop_and_expiry(tmp_path):
    host = _lan_host_or_skip()
    service = make_service(tmp_path, "life", lan_host=host)
    http = HttpServer(service)
    try:
        status, body = call(http.base + "/api/state", token=http.token)
        state = json.loads(body)
        assert status == 200
        assert state["lan_share"]["active"] is False
        assert state["pairing"]["loopback_only"] is True and state["pairing"]["lan_exposure"] is False
        assert service.active_lan_base_url() is None
        # Raw unauthenticated enable attempt is rejected; default launch did not bind a LAN listener.
        status, _ = call(http.base + "/api/lan/enable", method="POST", body={"host": host})
        assert status == 403
        status, body = call(http.base + "/api/lan/enable", token=http.token, method="POST", body={"host": "192.0.2.55"})
        assert status == 400
        status, body = call(http.base + "/api/lan/enable", token=http.token, method="POST", body={"host": host, "ttl_seconds": 2})
        assert status == 200
        lan = json.loads(body)
        assert lan["active"] is True and lan["host"] == host
        assert lan["base_url"].startswith("wa-lan://{}:".format(host))
        assert "127.0.0.1" not in lan["base_url"]
        assert "X25519" in lan["security"] and "ChaCha20" in lan["security"]
        port = lan["port"]
        # Invite created during LAN sharing uses the active LAN URL, never loopback.
        status, body = call(http.base + "/api/pair/invite", token=http.token, method="POST", body={})
        invite = json.loads(body)
        assert status == 200 and invite["transport"] == "lan"
        assert invite["url"] == lan["base_url"] and invite["url"].startswith("wa-lan://" + host + ":")
        assert invite["payload"].startswith("wa-lan://" + host + ":")
        assert len(invite["code"]) == 16
        # Stop tears the listener down immediately and restores loopback-only state.
        status, body = call(http.base + "/api/lan/disable", token=http.token, method="POST", body={})
        assert status == 200 and json.loads(body)["active"] is False
        with pytest.raises(OSError):
            socket.create_connection((host, port), timeout=1).close()
        status, body = call(http.base + "/api/state", token=http.token)
        assert json.loads(body)["pairing"]["loopback_only"] is True
        # Short expiry also closes the listener automatically.
        status, body = call(http.base + "/api/lan/enable", token=http.token, method="POST", body={"host": host, "ttl_seconds": 1})
        lan2 = json.loads(body)
        assert lan2["active"] is True
        time.sleep(1.3)
        status, body = call(http.base + "/api/lan/status", token=http.token)
        assert json.loads(body)["active"] is False
        assert service.lan_status()["active"] is False
        with pytest.raises(OSError):
            socket.create_connection((host, lan2["port"]), timeout=1).close()
        # Loopback invite still works after sharing stopped.
        status, body = call(http.base + "/api/pair/invite", token=http.token, method="POST", body={})
        loop = json.loads(body)
        assert loop["transport"] == "loopback" and loop["url"].startswith("http://127.0.0.1:")
    finally:
        http.stop()


def test_lan_encrypted_two_instance_pair_sync_security_replay_and_privacy(tmp_path):
    host = _lan_host_or_skip()
    service_a = make_service(tmp_path, "a", lan_host=host)
    service_b = make_service(tmp_path, "b", lan_host=host)
    events_a = add_recent_observations(service_a, 3, base_offset=0)
    events_b = add_recent_observations(service_b, 2, base_offset=1)
    http_a = HttpServer(service_a)
    http_b = HttpServer(service_b)
    try:
        lan_a = json.loads(call(http_a.base + "/api/lan/enable", token=http_a.token, method="POST", body={"host": host, "ttl_seconds": 300})[1])
        lan_b = json.loads(call(http_b.base + "/api/lan/enable", token=http_b.token, method="POST", body={"host": host, "ttl_seconds": 300})[1])
        assert lan_a["active"] and lan_b["active"]
        # B must not be reachable via its loopback base URL as peer; both advertise LAN URLs.
        status, body = call(http_a.base + "/api/pair/invite", token=http_a.token, method="POST", body={})
        invite = json.loads(body)
        assert invite["transport"] == "lan" and invite["url"].startswith("wa-lan://" + host + ":")
        # Wrong code cannot complete the authenticated LAN handshake and does not consume the invite.
        with pytest.raises(Exception):
            claim_pair_lan(invite["url"], "AAAAAAAAAAAAAAAA", service_b.store.device_id, lan_b["base_url"])
        assert len(service_a.store.list_pairs()) == 0
        # B joins over the active LAN URL using manual URL + 16-char code; both directions exchange.
        status, body = call(http_b.base + "/api/pair/join", token=http_b.token, method="POST", body={"inviter_url": invite["url"], "code": invite["code"]})
        assert status == 200, body
        joined = json.loads(body)
        assert joined["sync"]["results"][0]["status"] == "ok"
        assert len(service_a.store.read_observations()) == 5 and len(service_b.store.read_observations()) == 5
        pair_a = service_a.store.list_pairs()[0]
        pair_b = service_b.store.list_pairs()[0]
        assert pair_a["peer_base_url"] == lan_b["base_url"] and pair_b["peer_base_url"] == lan_a["base_url"]
        assert pair_a["peer_base_url"].startswith("wa-lan://") and pair_b["peer_base_url"].startswith("wa-lan://")
        assert len(service_a.store.read_observations()) == 5
        # Re-sync over encrypted LAN is idempotent.
        status, body = call(http_b.base + "/api/sync/now", token=http_b.token, method="POST", body={})
        repeated = json.loads(body)["results"][0]
        assert repeated["status"] == "ok" and repeated["imported"] == 0
        # Unpaired/wrong token push rejected by LAN handshake.
        with pytest.raises(Exception):
            push_sync_lan(lan_a["base_url"], "wrong-token", pair_b["pair_id"], secrets.token_hex(12), str(int(time.time() * 1_000_000)), service_b.store.local_sync_payload())
        # Valid encrypted push with replayed request id is rejected; malformed/prohibited payload rejected.
        request_id = secrets.token_hex(12)
        now = int(time.time() * 1_000_000)
        payload_b = service_b.store.local_sync_payload()
        result = push_sync_lan(lan_a["base_url"], pair_b["pair_token"], pair_b["pair_id"], request_id, str(now), payload_b)
        assert result["imported"]["observations_inserted"] + result["imported"]["live_runs_inserted"] == 0
        with pytest.raises(LanRejected) as replay_exc:
            push_sync_lan(lan_a["base_url"], pair_b["pair_token"], pair_b["pair_id"], request_id, str(now), payload_b)
        assert "replayed" in str(replay_exc.value)
        bad_payload = json.loads(json.dumps(payload_b))
        bad_payload["observations"][0]["title"] = "SENTINEL_LAN_TITLE"
        with pytest.raises(LanRejected):
            push_sync_lan(lan_a["base_url"], pair_b["pair_token"], pair_b["pair_id"], secrets.token_hex(12), str(now), bad_payload)
        assert b"SENTINEL_LAN_TITLE" not in (tmp_path / "a" / "actogram.sqlite3").read_bytes()
        # Stale timestamp is rejected over valid encryption.
        with pytest.raises(LanRejected):
            push_sync_lan(lan_a["base_url"], pair_b["pair_token"], pair_b["pair_id"], secrets.token_hex(12), str(now - 400_000_000), payload_b)
        # Plaintext HTTP request to the LAN listener is not accepted and receives no plaintext data.
        raw = socket.create_connection((host, lan_a["port"]), timeout=3)
        try:
            raw.settimeout(2)
            raw.sendall(b"POST /api/sync/push HTTP/1.1\r\nHost: x\r\n\r\n")
            try:
                data = raw.recv(4096)
            except OSError:
                data = b""
            assert data == b""
        finally:
            raw.close()
        # Stop sharing tears down B's listener; A sync reports offline and preserves local data; re-enable reconciles.
        call(http_b.base + "/api/lan/disable", token=http_b.token, method="POST", body={})
        new_event = events_a[-1] + 1_000_000
        service_a.store.ingest_observations("browser:lan-test", "indirect_history", [new_event])
        offline = json.loads(call(http_a.base + "/api/sync/now", token=http_a.token, method="POST", body={})[1])["results"][0]
        assert offline["status"] == "offline"
        assert len(service_a.store.read_observations()) == 6
        lan_b2 = json.loads(call(http_b.base + "/api/lan/enable", token=http_b.token, method="POST", body={"host": host, "ttl_seconds": 300})[1])
        assert lan_b2["active"] and lan_b2["port"] == lan_b["port"]
        reconnected = json.loads(call(http_a.base + "/api/sync/now", token=http_a.token, method="POST", body={})[1])["results"][0]
        assert reconnected["status"] == "ok"
        assert new_event in {row["timestamp_utc_us"] for row in service_b.store.read_observations()}
        assert len(service_a.store.read_observations()) == 6
        assert len(service_b.store.read_observations()) == 6
        # Repeated sync after reconnect remains idempotent.
        again = json.loads(call(http_a.base + "/api/sync/now", token=http_a.token, method="POST", body={})[1])["results"][0]
        assert again["status"] == "ok" and again["imported"] == 0
    finally:
        http_a.stop()
        http_b.stop()


def test_lan_pair_reconnects_after_service_restart_when_preferred_port_is_available(tmp_path):
    host = _lan_host_or_skip()
    service_a = make_service(tmp_path, "ra", lan_host=host)
    service_b = make_service(tmp_path, "rb", lan_host=host)
    add_recent_observations(service_a, 2, base_offset=0)
    add_recent_observations(service_b, 1, base_offset=1)
    lan_a = service_a.enable_lan_share(host=host, ttl_seconds=300)
    lan_b = service_b.enable_lan_share(host=host, ttl_seconds=300)
    invite = service_a.create_invite(lan_a["base_url"])
    joined = service_b.claim_invite(invite["url"], invite["code"], "http://127.0.0.1:9", own_lan_base_url=lan_b["base_url"])
    assert joined["sync"]["results"][0]["status"] == "ok"
    assert len(service_b.store.read_observations()) == 3
    old_port = lan_b["port"]
    service_b.disable_lan_share()
    service_a.disable_lan_share()
    # New service instance over the same local store simulates an application restart.
    restarted_store = ActogramStore(tmp_path / "rb" / "actogram.sqlite3")
    service_b2 = DigitalActogramService(restarted_store, source_provider=lambda: [], live_sources_provider=lambda: [])
    service_b2.lan_manager._hosts_provider = lambda: [host]
    lan_b2 = service_b2.enable_lan_share(host=host, ttl_seconds=300)
    assert lan_b2["port"] == old_port
    lan_a2 = service_a.enable_lan_share(host=host, ttl_seconds=300)
    assert lan_a2["port"] == lan_a["port"]
    now_us = int(time.time()) * 1_000_000
    new_stamp = now_us - 2 * 1_000_000
    service_a.store.ingest_observations("browser:lan-test", "indirect_history", [new_stamp])
    result = service_a.sync_peer()["results"][0]
    assert result["status"] == "ok"
    assert new_stamp in {row["timestamp_utc_us"] for row in service_b2.store.read_observations()}
    assert len(service_b2.store.read_observations()) == 4
    service_a.disable_lan_share()
    service_b2.disable_lan_share()


def test_lan_traffic_is_encrypted_on_the_wire_and_wrong_handshake_fails(tmp_path):
    host = _lan_host_or_skip()
    server_service = make_service(tmp_path, "srv", lan_host=host)
    client_service = make_service(tmp_path, "cli", lan_host=host)
    events = add_recent_observations(server_service, 2)
    add_recent_observations(client_service, 1, base_offset=2)
    server_status = server_service.enable_lan_share(host=host, ttl_seconds=300)
    assert server_status["active"]
    invite = server_service.create_invite(server_service.active_lan_base_url())
    # Recording TCP proxy on the same private interface captures every LAN byte in both directions.
    recorded = {"c2s": bytearray(), "s2c": bytearray()}
    proxy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    proxy.bind((host, 0))
    proxy.listen(1)
    proxy_port = proxy.getsockname()[1]
    stop_proxy = threading.Event()

    def tunnel(src, dst, key):
        try:
            while True:
                data = src.recv(4096)
                if not data:
                    break
                recorded[key].extend(data)
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.close()
                except OSError:
                    pass

    def proxy_loop():
        proxy.settimeout(0.3)
        while not stop_proxy.is_set():
            try:
                client, _ = proxy.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            upstream = socket.create_connection((host, server_status["port"]), timeout=3)
            threading.Thread(target=tunnel, args=(client, upstream, "c2s"), daemon=True).start()
            threading.Thread(target=tunnel, args=(upstream, client, "s2c"), daemon=True).start()

    proxy_thread = threading.Thread(target=proxy_loop, daemon=True)
    proxy_thread.start()
    try:
        proxy_url = "wa-lan://{}:{}".format(host, proxy_port)
        result = claim_pair_lan(proxy_url, invite["code"], client_service.store.device_id, proxy_url)
        assert result["pair_id"].startswith("pair_") and result["pair_token"]
        stop_proxy.set()
        proxy.close()
        proxy_thread.join(timeout=2)
        captured = bytes(recorded["c2s"] + recorded["s2c"])
        assert len(captured) > 100
        for secret in (invite["code"].encode(), result["pair_token"].encode(), b"browser:lan-test", b"timestamp_utc_us", b"observations", str(events[0]).encode()):
            assert secret not in captured, secret
        # Wrong code fails against a fresh listener and never yields a pair.
        fresh = server_service.create_invite(server_service.active_lan_base_url())
        before = len(server_service.store.list_pairs())
        with pytest.raises(Exception):
            claim_pair_lan(server_service.active_lan_base_url(), "AAAAAAAAAAAAAAAA", "dev_" + "2" * 16, "http://127.0.0.1:1")
        with pytest.raises(LanRejected):
            claim_pair_lan(server_service.active_lan_base_url(), fresh["code"], "dev_" + "2" * 16, "http://example.com:80")
        assert len(server_service.store.list_pairs()) == before
        # Malformed handshake bytes and unpaired sync attempts fail closed without plaintext response.
        raw = socket.create_connection((host, server_status["port"]), timeout=3)
        try:
            raw.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            raw.settimeout(2)
            with pytest.raises(OSError):
                data = raw.recv(64)
                if data == b"":
                    raise OSError("closed")
        finally:
            raw.close()
    finally:
        stop_proxy.set()
        try:
            proxy.close()
        except OSError:
            pass
        server_service.disable_lan_share()
        client_service.disable_lan_share()
