"""Explicit per-session local-network sharing with authenticated encryption.

Default WebActogram binds only 127.0.0.1. When the user explicitly enables local-network sharing, a separate listener binds to one discovered LAN interface address for a bounded session. Every LAN connection performs an ephemeral X25519 handshake authenticated with the stored invite verifier (code hash) or pair token, derives ChaCha20 + HMAC-SHA256 session keys, and carries only encrypted frames. No plaintext observation payload, short code or pair token is sent over the LAN socket, and no firewall rule is modified.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import struct
import threading
import time
import urllib.parse
from typing import Optional

from .crypto import (
    MAGIC,
    PURPOSE_PAIR_CLAIM,
    PURPOSE_SYNC_PUSH,
    TransportCryptoError,
    client_hello,
    derive_session_keys,
    handshake_transcript,
    hmac_sha256,
    open_frame,
    pair_auth_key,
    parse_client_hello,
    parse_server_hello,
    seal_frame,
    server_hello,
    sync_auth_key,
    x25519_public,
    x25519_shared,
)

LAN_SHARE_DEFAULT_TTL_SECONDS = 1800
MAX_LAN_FRAME_BYTES = 2 * 1024 * 1024


class LanRejected(Exception):
    """The remote LAN peer rejected a pairing or sync request."""


def discover_lan_hosts():
    """Return private/link-local non-loopback IPv4 addresses of this machine without sending network traffic."""

    hosts = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    for info in infos:
        address = info[4][0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if ip.version != 4 or ip.is_loopback or ip.is_unspecified or not (ip.is_private or ip.is_link_local):
            continue
        if address not in hosts:
            hosts.append(address)
    return hosts


def validate_lan_base_url(value):
    """Validate an explicit wa-lan://private-IP:port URL; no plaintext http on LAN is accepted."""

    if not isinstance(value, str) or len(value) > 200:
        raise ValueError("invalid local-network URL")
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme != "wa-lan" or parsed.username is not None or parsed.password is not None:
        raise ValueError("local-network URL must use the encrypted wa-lan:// scheme")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.port is None or not (1 <= parsed.port <= 65535):
        raise ValueError("local-network URL must be wa-lan://IP:PORT")
    try:
        ip = ipaddress.ip_address(parsed.hostname or "")
    except ValueError as exc:
        raise ValueError("local-network URL must contain an IP address") from exc
    if ip.is_loopback or ip.is_unspecified or not (ip.is_private or ip.is_link_local):
        raise ValueError("local-network URL must be a private or link-local LAN address")
    return "wa-lan://{}:{}".format(parsed.hostname, parsed.port)


def parse_lan_url(value):
    normalised = validate_lan_base_url(value)
    parsed = urllib.parse.urlsplit(normalised)
    return parsed.hostname, parsed.port


def _recv_exact(sock, count):
    chunks = []
    remaining = count
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise TransportCryptoError("unexpected connection close")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _recv_frame(sock):
    header = _recv_exact(sock, 4)
    length = struct.unpack(">I", header)[0]
    if length > MAX_LAN_FRAME_BYTES:
        raise TransportCryptoError("frame too large")
    body = _recv_exact(sock, 12 + 32 + length)
    return header + body


class LanEncryptedServer:
    """Accept authenticated encrypted pairing/sync requests on one explicit LAN interface address."""

    def __init__(self, host, service, expires_utc_us=None, port=0):
        host = str(ipaddress.ip_address(host))
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_unspecified or not (ip.is_private or ip.is_link_local):
            raise ValueError("LAN listener requires a private or link-local interface address")
        self.host = host
        self.service = service
        self.expires_utc_us = expires_utc_us
        self._stop = threading.Event()
        self._connections = set()
        self._connections_lock = threading.Lock()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.settimeout(0.2)
        try:
            self._sock.bind((host, int(port or 0)))
        except OSError:
            if not port:
                self._sock.close()
                raise
            self._sock.bind((host, 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def _expired(self):
        return self.expires_utc_us is not None and time.time() * 1_000_000 >= self.expires_utc_us

    def _accept_loop(self):
        while not self._stop.is_set() and not self._expired():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if self._stop.is_set() or self._expired():
                try:
                    conn.close()
                except OSError:
                    pass
                break
            with self._connections_lock:
                self._connections.add(conn)
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()
        try:
            self._sock.close()
        except OSError:
            pass

    def close(self):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        with self._connections_lock:
            active = list(self._connections)
            self._connections.clear()
        for conn in active:
            try:
                conn.close()
            except OSError:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def _auth_key_for(self, purpose, credential_id, prefix, client_mac):
        if purpose == PURPOSE_SYNC_PUSH:
            pair = self.service.store.get_pair(credential_id)
            if pair is None:
                return None, None
            key = sync_auth_key(pair["pair_token"])
            expected = hmac_sha256(key, b"client" + prefix)
            if hmac.compare_digest(expected, client_mac):
                return key, pair
            return None, None
        if purpose == PURPOSE_PAIR_CLAIM:
            now = self.service._clock()
            for code_hash in self.service.store.active_invite_hashes(now):
                try:
                    key = bytes.fromhex(code_hash)
                except ValueError:
                    continue
                expected = hmac_sha256(key, b"client" + prefix)
                if hmac.compare_digest(expected, client_mac):
                    return key, code_hash
            return None, None
        return None, None

    def _handle(self, conn):
        try:
            conn.settimeout(15.0)
            if self._stop.is_set() or self._expired():
                return
            hello = _recv_exact(conn, 8)
            purpose = hello[6]
            id_len = hello[7]
            if id_len > 200 or purpose not in (PURPOSE_PAIR_CLAIM, PURPOSE_SYNC_PUSH):
                raise TransportCryptoError("unsupported handshake")
            rest_prefix = _recv_exact(conn, id_len + 32 + 16)
            client_mac = _recv_exact(conn, 32)
            prefix = hello + rest_prefix
            purpose, credential_id, client_pub, client_nonce, prefix, client_mac = parse_client_hello(prefix + client_mac)
            auth_key, credential = self._auth_key_for(purpose, credential_id, prefix, client_mac)
            if auth_key is None or self._stop.is_set() or self._expired():
                raise TransportCryptoError("peer authentication failed or sharing stopped")
            server_private = secrets.token_bytes(32)
            server_public = x25519_public(server_private)
            server_nonce = secrets.token_bytes(16)
            conn.sendall(server_hello(purpose, credential_id, client_pub, client_nonce, server_public, server_nonce, auth_key))
            shared = x25519_shared(server_private, client_pub)
            transcript = handshake_transcript(purpose, credential_id, client_pub, client_nonce, server_public, server_nonce)
            enc_key, mac_key = derive_session_keys(shared, transcript)
            frame = _recv_frame(conn)
            plaintext = open_frame(enc_key, mac_key, b"req", frame)
            try:
                request = json.loads(plaintext.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise TransportCryptoError("invalid request encoding") from exc
            if not isinstance(request, dict):
                raise TransportCryptoError("invalid request object")
            if self._stop.is_set() or self._expired():
                raise TransportCryptoError("sharing stopped before response")
            try:
                if purpose == PURPOSE_PAIR_CLAIM:
                    if set(request) != {"device_id", "base_url"}:
                        raise ValueError("pairing request fields not allowlisted")
                    result = self.service.accept_pairing_by_hash(
                        credential, request["device_id"], request["base_url"], lan_transport=True
                    )
                else:
                    required = {"request_id", "timestamp", "payload"}
                    allowed = required | {"pull_obs_offset", "pull_live_offset"}
                    if not required.issubset(set(request)) or not set(request).issubset(allowed):
                        raise ValueError("sync request fields not allowlisted")
                    pair = credential
                    result = self.service.receive_sync_push(
                        pair["pair_id"], pair["pair_token"], request["request_id"], request["timestamp"], request["payload"],
                        pull_obs_offset=request.get("pull_obs_offset", 0),
                        pull_live_offset=request.get("pull_live_offset", 0),
                    )
                response = {"ok": True, "result": result}
            except Exception as exc:
                from .service import PairAuthError, PairReplayError

                if isinstance(exc, PairReplayError):
                    response = {"ok": False, "error": "replayed"}
                elif isinstance(exc, (PairAuthError, TransportCryptoError)):
                    response = {"ok": False, "error": "unauthorized"}
                else:
                    response = {"ok": False, "error": "rejected"}
            encoded = json.dumps(response, separators=(",", ":")).encode("utf-8")
            conn.sendall(seal_frame(enc_key, mac_key, b"resp", encoded))
        except (OSError, TransportCryptoError, ValueError, KeyError, UnicodeDecodeError):
            pass
        finally:
            with self._connections_lock:
                self._connections.discard(conn)
            try:
                conn.close()
            except OSError:
                pass


def _lan_exchange(base_url, auth_key, purpose, credential_id, request_obj, timeout=5.0):
    host, port = parse_lan_url(base_url)
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        private_key = secrets.token_bytes(32)
        client_public = x25519_public(private_key)
        client_nonce = secrets.token_bytes(16)
        hello = client_hello(purpose, credential_id, client_public, client_nonce, auth_key)
        sock.sendall(hello)
        server_data = _recv_exact(sock, 6 + 32 + 16 + 32)
        server_public, server_nonce, transcript = parse_server_hello(
            server_data, purpose, credential_id, client_public, client_nonce, auth_key
        )
        shared = x25519_shared(private_key, server_public)
        enc_key, mac_key = derive_session_keys(shared, transcript)
        encoded = json.dumps(request_obj, separators=(",", ":")).encode("utf-8")
        sock.sendall(seal_frame(enc_key, mac_key, b"req", encoded))
        response_frame = _recv_frame(sock)
        response_plain = open_frame(enc_key, mac_key, b"resp", response_frame)
        response = json.loads(response_plain.decode("utf-8"))
        if not isinstance(response, dict):
            raise TransportCryptoError("invalid response")
        if not response.get("ok"):
            raise LanRejected(response.get("error", "rejected"))
        return response.get("result")
    finally:
        try:
            sock.close()
        except OSError:
            pass


def claim_pair_lan(base_url, code, device_id, own_base_url, timeout=5.0):
    return _lan_exchange(
        base_url,
        pair_auth_key(code),
        PURPOSE_PAIR_CLAIM,
        "",
        {"device_id": device_id, "base_url": own_base_url},
        timeout=timeout,
    )


def push_sync_lan(base_url, pair_token, pair_id, request_id, timestamp, payload, timeout=5.0, pull_obs_offset=0, pull_live_offset=0):
    request = {"request_id": request_id, "timestamp": timestamp, "payload": payload}
    if pull_obs_offset:
        request["pull_obs_offset"] = int(pull_obs_offset)
    if pull_live_offset:
        request["pull_live_offset"] = int(pull_live_offset)
    return _lan_exchange(
        base_url,
        sync_auth_key(pair_token),
        PURPOSE_SYNC_PUSH,
        pair_id,
        request,
        timeout=timeout,
    )


class LanShareManager:
    """Per-session explicit LAN listener lifecycle with expiry and immediate teardown."""

    def __init__(self, service, hosts_provider=None, clock=None):
        self.service = service
        self._hosts_provider = hosts_provider or discover_lan_hosts
        self._clock = clock or service._clock
        self._lock = threading.RLock()
        self._server: Optional[LanEncryptedServer] = None
        self._state = None
        self._last_port = 0

    def hosts(self):
        try:
            hosts = list(self._hosts_provider())
        except Exception:
            hosts = []
        result = []
        for host in hosts:
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                continue
            if ip.version == 4 and not ip.is_loopback and not ip.is_unspecified and (ip.is_private or ip.is_link_local):
                result.append(str(ip))
        return result

    def status(self):
        with self._lock:
            if self._state is not None and self._clock() >= self._state["expires_utc_us"]:
                self._stop_locked()
            if self._state is None:
                return {
                    "active": False,
                    "hosts": self.hosts(),
                    "loopback_only": True,
                    "security": "loopback HTTP only while local-network sharing is off",
                    "firewall_guidance": "Enable local-network sharing for this session to bind one private interface; no firewall rule is modified.",
                }
            data = dict(self._state)
            data["active"] = True
            data["hosts"] = self.hosts()
            data["remaining_seconds"] = max(0, int((self._state["expires_utc_us"] - self._clock()) // 1_000_000))
            return data

    def enable(self, host=None, ttl_seconds=LAN_SHARE_DEFAULT_TTL_SECONDS):
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not (1 <= ttl_seconds <= 3600):
            raise ValueError("ttl_seconds must be an integer between 1 and 3600")
        hosts = self.hosts()
        if not hosts:
            raise ValueError("no private local-network interface is available on this machine")
        chosen = hosts[0] if host is None else host
        if chosen not in hosts:
            raise ValueError("requested host is not a discovered private local-network interface")
        with self._lock:
            if self._state is not None and self._clock() < self._state["expires_utc_us"]:
                return self.status()
            self._stop_locked()
            expires = self._clock() + ttl_seconds * 1_000_000
            preferred_port = self._last_port
            if not preferred_port:
                try:
                    preferred_port = int(self.service.store.get_setting("lan_preferred_port", "0") or "0")
                except (ValueError, OSError):
                    preferred_port = 0
            server = LanEncryptedServer(chosen, self.service, expires_utc_us=expires, port=preferred_port).start()
            self._last_port = server.port
            try:
                self.service.store.set_setting("lan_preferred_port", str(server.port))
            except OSError:
                pass
            base_url = "wa-lan://{}:{}".format(chosen, server.port)
            self._server = server
            self._state = {
                "active": True,
                "host": chosen,
                "port": server.port,
                "base_url": base_url,
                "urls": [base_url],
                "started_utc_us": self._clock(),
                "expires_utc_us": expires,
                "ttl_seconds": ttl_seconds,
                "loopback_only": False,
                "security": "X25519 ephemeral handshake authenticated by invite verifier or pair token; ChaCha20 + HMAC-SHA256 encrypted frames; no plaintext LAN transport",
                "firewall_guidance": "If the OS firewall prompts, allow the app only on private/local networks. WebActogram never changes firewall rules; stop sharing before leaving a trusted network.",
                "scope": "session-only explicit opt-in; closes on expiry, Stop sharing or application exit",
            }
            return self.status()

    def _stop_locked(self):
        server = self._server
        self._server = None
        self._state = None
        if server is not None:
            server.close()

    def disable(self):
        with self._lock:
            self._stop_locked()
        return self.status()

    def active_base_url(self):
        status = self.status()
        return status.get("base_url") if status.get("active") else None
