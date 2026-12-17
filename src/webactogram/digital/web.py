"""Loopback-only HTTP server for the offline R1a-styled digital actogram GUI."""

from __future__ import annotations

import json
import re
import secrets
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .service import PairAuthError, PairReplayError, validate_loopback_base_url

STATIC_DIR = Path(__file__).resolve().parent / "web"
TOKEN_MARKER = "__WA_TOKEN__"
MAX_BODY_BYTES = 1_048_576
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
}
ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")


class DigitalActogramHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, service, token=None, static_dir=None):
        self.service = service
        self.token = token or secrets.token_urlsafe(24)
        self.static_dir = Path(static_dir) if static_dir is not None else STATIC_DIR
        super().__init__(server_address, DigitalActogramRequestHandler)

    def server_close(self):
        try:
            self.service.disable_lan_share()
        except Exception:
            pass
        super().server_close()


class DigitalActogramRequestHandler(BaseHTTPRequestHandler):
    server_version = "WebActogramLocal"
    sys_version = ""

    def log_message(self, format, *args):
        """Suppress request logs so local paths or query strings never become diagnostics."""

    def _host_allowed(self):
        host_header = self.headers.get("Host", "")
        hostname = host_header
        if hostname.startswith("["):
            hostname = hostname.split("]", 1)[0] + "]"
        else:
            hostname = hostname.split(":", 1)[0]
        return hostname in ALLOWED_HOSTS

    def _send(self, status, body, content_type, extra_headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        self._send(status, body, "application/json; charset=utf-8", extra_headers)

    def _token_ok(self):
        supplied = self.headers.get("X-WebActogram-Token", "")
        return bool(supplied) and secrets.compare_digest(supplied, self.server.token)

    def _static(self, relative):
        target = (self.server.static_dir / relative).resolve()
        base = self.server.static_dir.resolve()
        if base not in target.parents and target != base:
            return None
        if not target.is_file():
            return None
        return target

    def do_GET(self):
        if not self._host_allowed():
            self._send_json(403, {"error": "forbidden host"})
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if path == "/":
                # Never disclose the local session token in an unauthenticated GET body; the launcher supplies it via URL fragment.
                html = (self.server.static_dir / "index.html").read_text(encoding="utf-8")
                self._send(200, html, CONTENT_TYPES[".html"])
                return
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if path in ("/app.js", "/r1a.css", "/app.css"):
                target = self._static(path.lstrip("/"))
                if target is None:
                    self._send_json(404, {"error": "not found"})
                    return
                self._send(200, target.read_bytes(), CONTENT_TYPES[target.suffix])
                return
            if path.startswith("/api/"):
                if not self._token_ok():
                    self._send_json(403, {"error": "invalid session token"})
                    return
                query = urllib.parse.parse_qs(parsed.query)
                if path == "/api/state":
                    self._send_json(200, self.server.service.state())
                    return
                if path == "/api/view":
                    payload = self.server.service.view(
                        query.get("start", [""])[0],
                        query.get("end", [""])[0],
                        query.get("bin", ["30"])[0],
                        query.get("offset", ["0"])[0],
                    )
                    self._send_json(200, payload)
                    return
                if path == "/api/bin":
                    payload = self.server.service.bin_details(
                        query.get("date", [""])[0],
                        query.get("bin", ["30"])[0],
                        query.get("index", ["0"])[0],
                        query.get("offset", ["0"])[0],
                    )
                    self._send_json(200, payload)
                    return
                if path == "/api/live/tape":
                    payload = self.server.service.live_tape(query.get("limit", ["72"])[0])
                    self._send_json(200, payload)
                    return
                if path == "/api/pair/status":
                    self._send_json(200, self.server.service.pairing_status())
                    return
                if path == "/api/lan/status":
                    self._send_json(200, self.server.service.lan_status())
                    return
                if path == "/api/export":
                    fmt = query.get("format", ["json"])[0]
                    fmt, payload = self.server.service.export(fmt)
                    filename = "webactogram-observations-all.{}".format(fmt)
                    headers = {"Content-Disposition": 'attachment; filename="{}"'.format(filename)}
                    if fmt == "json":
                        self._send_json(200, payload, headers)
                    else:
                        self._send(200, payload, "text/csv; charset=utf-8", headers)
                    return
            self._send_json(404, {"error": "not found"})
        except (ValueError, KeyError) as exc:
            self._send_json(400, {"error": str(exc) if isinstance(exc, ValueError) else "unknown source"})
        except Exception:
            self._send_json(500, {"error": "internal error"})

    def _own_base_url(self):
        host = self.headers.get("Host", "")
        return validate_loopback_base_url("http://" + host)

    def do_POST(self):
        if not self._host_allowed():
            self._send_json(403, {"error": "forbidden host"})
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        peer_routes = path in ("/api/sync/push", "/api/pair/claim")
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "request body too large"})
            return
        # Drain within the bounded limit before an early authorization rejection so Windows does not reset the connection before the 403 response is read.
        raw = self.rfile.read(length) if length else b"{}"
        if not peer_routes and not self._token_ok():
            self._send_json(403, {"error": "invalid session token"})
            return
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(payload, dict):
                raise ValueError("JSON object expected")
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid JSON body"})
            return
        try:
            if path == "/api/pair/claim":
                if set(payload) - {"code", "device_id", "base_url"}:
                    raise ValueError("pairing request contains non-allowlisted fields")
                accepted = self.server.service.accept_pairing(
                    payload.get("code"), payload.get("device_id"), payload.get("base_url")
                )
                self._send_json(200, accepted)
                return
            if path == "/api/sync/push":
                try:
                    try:
                        pull_obs = int(self.headers.get("X-WA-Pull-Obs-Offset", "0") or "0")
                        pull_live = int(self.headers.get("X-WA-Pull-Live-Offset", "0") or "0")
                    except ValueError as exc:
                        raise ValueError("sync pull offsets must be integers") from exc
                    reply = self.server.service.receive_sync_push(
                        self.headers.get("X-WA-Pair-Id"),
                        self.headers.get("X-WA-Pair-Token"),
                        self.headers.get("X-WA-Request-Id"),
                        self.headers.get("X-WA-Timestamp"),
                        payload,
                        pull_obs_offset=pull_obs,
                        pull_live_offset=pull_live,
                    )
                except PairAuthError:
                    self._send_json(401, {"error": "invalid or stale pairing credentials"})
                    return
                except PairReplayError:
                    self._send_json(409, {"error": "replayed sync request"})
                    return
                self._send_json(200, reply)
                return
            if path == "/api/lan/enable":
                host = payload.get("host")
                ttl = payload.get("ttl_seconds", 1800)
                if host is not None and not isinstance(host, str):
                    raise ValueError("host must be a string")
                status = self.server.service.enable_lan_share(host=host, ttl_seconds=ttl)
                self._send_json(200, status)
                return
            if path == "/api/lan/disable":
                self._send_json(200, self.server.service.disable_lan_share())
                return
            if path == "/api/pair/invite":
                own_base_url = self.server.service.active_lan_base_url() or self._own_base_url()
                self._send_json(200, self.server.service.create_invite(own_base_url))
                return
            if path == "/api/pair/join":
                inviter_url = payload.get("inviter_url")
                code = payload.get("code")
                own_base_url = self._own_base_url()
                own_lan_base_url = self.server.service.active_lan_base_url()
                if not isinstance(inviter_url, str) or not isinstance(code, str):
                    raise ValueError("inviter URL and short code are required")
                result = self.server.service.claim_invite(inviter_url, code, own_base_url, own_lan_base_url=own_lan_base_url)
                self._send_json(200, result)
                return
            if path == "/api/sync/now":
                pair_id = payload.get("pair_id")
                if pair_id is not None and not isinstance(pair_id, str):
                    raise ValueError("pair_id must be a string")
                self._send_json(200, self.server.service.sync_peer(pair_id))
                return
            if parsed.path == "/api/attest":
                choice = payload.get("choice")
                if not isinstance(choice, str):
                    raise ValueError("sole-user choice is required")
                attestation = self.server.service.attest_sole_user(choice)
                self._send_json(200, {"attestation": attestation})
                return
            if parsed.path == "/api/consent":
                source_id = payload.get("source_id", "")
                action = payload.get("action", "")
                if not isinstance(source_id, str) or not isinstance(action, str):
                    raise ValueError("source_id and action are required")
                source = self.server.service.set_consent(source_id, action)
                self._send_json(200, {"source": source, "attestation": self.server.service.store.attestation_state()})
                return
            if parsed.path == "/api/refresh":
                self._send_json(200, self.server.service.refresh())
                return
            if parsed.path == "/api/live/config":
                source_id = payload.get("source_id")
                cadence = payload.get("cadence_seconds")
                window = payload.get("window_seconds")
                if not isinstance(source_id, str):
                    raise ValueError("source_id is required")
                config = self.server.service.configure_live(source_id, cadence, window)
                self._send_json(200, {"config": config, "state": self.server.service.state()})
                return
            if parsed.path == "/api/live/tick":
                force = bool(payload.get("force", False))
                result = self.server.service.poll_live_once(force=force)
                self._send_json(200, result)
                return
            self._send_json(404, {"error": "not found"})
        except (ValueError, KeyError) as exc:
            self._send_json(400, {"error": str(exc) if isinstance(exc, ValueError) else "unknown source"})
        except Exception:
            self._send_json(500, {"error": "internal error"})
