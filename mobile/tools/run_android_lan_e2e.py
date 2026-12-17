"""Opt-in emulator runtime harness for Android <-> desktop encrypted LAN sync.

Executes the real rebuilt APK native bridge, AndroidStore/Android SQLite path and MobileLanService against the desktop LAN service using synthetic isolated data only. Requires an exclusively claimed read-only AVD that is already booted with the rebuilt debuggable APK installed, plus websocket-client in the execution Python. It is not part of the fast pytest suite.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

try:
    import websocket
except ImportError as exc:  # pragma: no cover - environment prerequisite for opt-in emulator run
    raise SystemExit("run_android_lan_e2e.py requires websocket-client in the execution Python") from exc

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
from webactogram.digital.lan import discover_lan_hosts
from webactogram.digital.model import SourceDescriptor
from webactogram.digital.service import DigitalActogramService
from webactogram.digital.store import ActogramStore

SDK = Path(os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or (Path.home() / "AppData" / "Local" / "Android" / "Sdk"))
ADB = str(SDK / "platform-tools" / "adb.exe")
SERIAL = os.environ.get("WA_E2E_SERIAL", "emulator-5582")
PKG = os.environ.get("WA_E2E_PACKAGE", "org.webactogram.digital.personal")
QA = Path(os.environ.get("WA_E2E_WORKDIR") or (Path(tempfile.gettempdir()) / "wa_mobile_lan_qa"))
QA.mkdir(parents=True, exist_ok=True)
EVIDENCE = QA / "e2e_evidence.json"
checks: list[str] = []


def check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError("FAILED: " + label)
    checks.append(label)
    print("PASS", label, flush=True)


def adb(*args, binary=False, check_rc=True):
    cmd = [ADB, "-s", SERIAL] + list(args)
    res = subprocess.run(cmd, capture_output=True, check=False, timeout=90)
    if check_rc and res.returncode != 0:
        raise RuntimeError("adb failed: %s\n%s\n%s" % (" ".join(args), res.stdout[-600:], res.stderr[-600:]))
    if binary:
        return res.stdout
    return res.stdout.decode("utf-8", errors="replace").strip()


def shell(cmd, check_rc=True):
    return adb("shell", cmd, check_rc=check_rc)


def launch(pkg: str) -> str:
    shell("am force-stop " + pkg, check_rc=False)
    shell("am start -W -n {}/org.webactogram.mobile.MainActivity".format(pkg), check_rc=False)
    for _ in range(30):
        pid = shell("pidof " + pkg, check_rc=False).strip()
        if pid:
            return pid.split()[0]
        time.sleep(0.4)
    raise RuntimeError("no pid for " + pkg)


class CDP:
    def __init__(self, pid: str):
        adb("forward", "--remove", "tcp:9222", check_rc=False)
        adb("forward", "tcp:9222", "localabstract:webview_devtools_remote_" + pid)
        self.ws = None
        self.ws_url = None
        for _ in range(90):
            if self._pick_target():
                break
            time.sleep(0.4)
        if not self.ws_url:
            raise RuntimeError("no WebView devtools target")
        print("CDP_TARGET", self.ws_url, flush=True)
        self._connect()
        self.seq = 0

    def _pick_target(self) -> bool:
        try:
            data = json.loads(urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=2).read().decode())
            pages = [page for page in data if page.get("type") == "page"]
            preferred = [page for page in pages if "index.html" in str(page.get("url", ""))]
            candidates = preferred or pages
            if candidates:
                self.ws_url = candidates[0]["webSocketDebuggerUrl"]
                return True
        except Exception:
            pass
        return False

    def _connect(self):
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass
        if not self.ws_url or not self._pick_target():
            raise RuntimeError("no WebView devtools target")
        self.ws = websocket.create_connection(self.ws_url, timeout=20, suppress_origin=True)

    def _ensure_connected(self):
        if self.ws is None or not getattr(self.ws, "connected", False):
            self._connect()

    def send(self, method: str, params=None):
        self._ensure_connected()
        self.seq += 1
        self.ws.send(json.dumps({"id": self.seq, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.seq:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result", {})

    def evaluate(self, expr: str):
        result = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in result:
            raise RuntimeError(str(result["exceptionDetails"]))
        return result.get("result", {}).get("value")

    def wait_js(self, expr: str, timeout: float = 45.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                self._ensure_connected()
                value = self.evaluate(expr)
                if value:
                    return value
            except Exception as exc:
                last = exc
                try:
                    if self.ws is not None:
                        self.ws.close()
                except Exception:
                    pass
                self.ws = None
            time.sleep(0.25)
        raise TimeoutError("%s (%s)" % (expr, last))

    def close(self):
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass


def pull_db(path: Path) -> None:
    shell("am force-stop " + PKG)
    raw = adb("exec-out", "run-as {} cat databases/actogram-mobile.db".format(PKG), binary=True)
    path.write_bytes(raw)


def push_db(path: Path) -> None:
    shell("am force-stop " + PKG)
    shell("run-as {} mkdir -p databases".format(PKG), check_rc=False)
    adb("push", str(path), "/data/local/tmp/wa_seed.db")
    shell("run-as {} sh -c 'cat /data/local/tmp/wa_seed.db > databases/actogram-mobile.db'".format(PKG))


service = None
cdp = None
try:
    hosts = discover_lan_hosts()
    check(bool(hosts), "host private LAN interface available")
    host = hosts[0]
    store = ActogramStore(QA / ("desktop_store_" + str(int(time.time() * 1000))) / "actogram.sqlite3")
    service = DigitalActogramService(store, source_provider=lambda: [], live_sources_provider=lambda: [], probe_provider=lambda source_id: None)
    service.lan_manager._hosts_provider = lambda: [host]
    store.ensure_source(SourceDescriptor("browser:chromium:synthetic-lan", "Synthetic desktop browser", "chromium", "indirect_history", capability_note="synthetic fixture"))
    now_us = int(time.time() * 1_000_000)
    minute = 60 * 1_000_000
    desktop_ts_us = (now_us // minute) * minute - 3600 * 1_000_000 + 123
    store.ingest_observations("browser:chromium:synthetic-lan", "indirect_history", [desktop_ts_us])
    store.ensure_source(SourceDescriptor("live:desktop:synthetic", "Synthetic desktop live", "os_live", "direct_input", capability_note="synthetic fixture"))
    store.append_live_tick("live:desktop:synthetic", "direct_input", desktop_ts_us + 60 * 1_000_000, 60, 300, 0)
    lan = service.enable_lan_share(host=host, ttl_seconds=300)
    invite = service.create_invite(lan["base_url"])
    check(lan["active"] and invite["transport"] == "lan" and invite["url"].startswith("wa-lan://" + host + ":"), "desktop explicit LAN share and authenticated invite created")
    invite_code = invite["code"]
    invite_url = invite["url"]
    del invite
    shell("pm clear " + PKG, check_rc=False)

    pid = launch(PKG)
    time.sleep(1.5)
    cdp = CDP(pid)
    cdp.wait_js("document.getElementById('topbar-status').innerText.length > 0")
    check(cdp.evaluate("typeof window.WebActogramNative.attestSoleUser === 'function' && typeof window.WebActogramNative.syncNow === 'function'"), "Android debug WebView exposes new native LAN bridge methods")
    attested_raw = cdp.evaluate("window.WebActogramNative.attestSoleUser()")
    attested = json.loads(attested_raw) if isinstance(attested_raw, str) else attested_raw
    check(isinstance(attested, dict) and attested.get("attestation", {}).get("attested") is True, "Android sole-user attestation persisted natively")
    cdp.close()
    cdp = None

    # Seed one synthetic mobile timestamp into the isolated app DB after attestation.
    db_path = QA / "mobile_actogram.db"
    pull_db(db_path)
    conn = sqlite3.connect(db_path)
    device_id = conn.execute("SELECT value FROM meta WHERE key='device_id'").fetchone()[0]
    now_ms = int(time.time() * 1000)
    mobile_ts_ms = (now_ms // 60000) * 60000 - 3600 * 1000 + 17 * 60000
    conn.execute("INSERT OR IGNORE INTO observations(device_id, source_id, evidence_kind, timestamp_utc_ms, observed_offset_minutes, cadence_seconds, acquired_utc_ms) VALUES(?,?,?,?,?,?,?)",
                 (device_id, "android:usage:user_interaction", "indirect_history", mobile_ts_ms, None, None, now_ms))
    conn.commit()
    conn.close()
    push_db(db_path)

    pid = launch(PKG)
    time.sleep(1.5)
    cdp = CDP(pid)
    cdp.wait_js("document.getElementById('topbar-status').innerText.includes('Android')")
    cdp.evaluate("document.getElementById('btn-pairing').click()")
    cdp.wait_js("document.getElementById('pairing-dialog').open && document.getElementById('pairing-dialog').innerText.includes('Local-network sharing is off')")
    check(cdp.evaluate("document.querySelector('#pairing-dialog #lan-enable') !== null"), "pairing dialog shows explicit LAN sharing opt-in control")
    hosts_js = cdp.evaluate("Array.from(document.querySelectorAll('#pairing-dialog #lan-host option')).map(function(o){return o.value;})")
    host_started = time.time()
    last_observed = None
    host_deadline = host_started + 120
    while not (isinstance(hosts_js, list) and "10.0.2.15" in hosts_js) and time.time() < host_deadline:
        if hosts_js != last_observed:
            print("LAN_HOSTS_OBSERVED", json.dumps(hosts_js), flush=True)
            last_observed = hosts_js
        cdp.evaluate("var b=document.getElementById('btn-refresh'); if (b && !b.disabled) b.click();")
        time.sleep(0.6)
        cdp.evaluate("var p=document.getElementById('btn-pairing'); if (p) p.click();")
        time.sleep(0.4)
        hosts_js = cdp.evaluate("Array.from(document.querySelectorAll('#pairing-dialog #lan-host option')).map(function(o){return o.value;})")
    print("LAN_HOSTS_READY observed=%s waited_s=%.1f" % (json.dumps(hosts_js), time.time() - host_started), flush=True)
    check(isinstance(hosts_js, list) and "10.0.2.15" in hosts_js, "Android discovers private emulator LAN interface")
    cdp.evaluate("var s=document.getElementById('lan-host'); s.value='10.0.2.15'; document.getElementById('lan-enable').click()")
    cdp.wait_js("document.getElementById('pairing-dialog').innerText.includes('Local-network sharing active')", timeout=20)
    cdp.wait_js("document.getElementById('lan-countdown') !== null && document.getElementById('lan-disable') !== null")
    state_raw = cdp.evaluate("window.WebActogramNative.getState()")
    state = json.loads(state_raw) if isinstance(state_raw, str) else state_raw
    lan_state = state.get("lan_share", {})
    check(lan_state.get("active") is True and str(lan_state.get("base_url", "")).startswith("wa-lan://10.0.2.15:"), "Android LAN sharing active state and wa-lan URL visible")
    check(int(lan_state.get("remaining_seconds", 0)) > 0 and "X25519" in str(lan_state.get("security", "")) and "ChaCha20" in str(lan_state.get("security", "")), "Android LAN TTL/countdown and encrypted transport description active")
    check(state.get("capabilities", {}).get("lanSync") is True, "Android state reports encrypted LAN sync capability")

    # Local invite QR display on Android (manual URL+code path; no camera scanner).
    cdp.evaluate("document.getElementById('pair-create').click()")
    cdp.wait_js("document.querySelector('#pairing-dialog .qr-box svg') !== null")
    invite_text = cdp.evaluate("document.getElementById('pairing-dialog').innerText").lower()
    qr_html = cdp.evaluate("document.querySelector('#pairing-dialog .qr-box').innerHTML")
    check("manual url" in invite_text and "short code" in invite_text and "camera scanner" in invite_text, "Android invite dialog shows URL, one-time code and no-camera-scanner limit")
    check(qr_html.startswith("<svg") and "<script" not in qr_html.lower() and "href=" not in qr_html.lower() and "https://" not in qr_html.lower(), "Android local invite QR SVG is inert and displayed")

    # Join desktop invite through the real UI event handler; capture only privacy-safe native sync result codes on failure.
    cdp.evaluate("(function(){ if (!window.__waJoinSpyInstalled) { var orig = window.WebActogramNative.joinPairInvite; window.__waJoinResult = null; window.__waJoinError = null; window.WebActogramNative.joinPairInvite = function(){ var p = orig.apply(this, arguments); p.then(function(r){ try { window.__waJoinResult = typeof r === 'string' ? JSON.parse(r) : r; } catch (e) { window.__waJoinResult = r; } }).catch(function(e){ window.__waJoinError = String(e && e.message || e); }); return p; }; window.__waJoinSpyInstalled = true; } })()")
    cdp.evaluate("document.getElementById('pair-url').value = " + json.dumps(invite_url) + "; document.getElementById('pair-code').value = " + json.dumps(invite_code) + "; document.getElementById('pair-join').click()")
    deadline = time.time() + 25
    state = None
    last_toast = ""
    join_detail = None
    while time.time() < deadline:
        try:
            toast_now = cdp.evaluate("document.getElementById('toast-region').innerText")
            if toast_now:
                last_toast = toast_now
            raw = cdp.evaluate("window.WebActogramNative.getState()")
            candidate = json.loads(raw) if isinstance(raw, str) else raw
            pairs = candidate.get("pairs", [])
            if pairs and pairs[0].get("last_sync_status") == "ok":
                state = candidate
                break
            if pairs:
                for _ in range(20):
                    join_detail = cdp.evaluate("window.__waJoinResult || window.__waJoinError || null")
                    if join_detail is not None:
                        break
                    time.sleep(0.1)
                raise AssertionError("pair present but sync not ok: " + json.dumps(pairs)[:600] + " join_result=" + json.dumps(join_detail)[:1000] + " toast=" + last_toast[:300])
        except AssertionError:
            raise
        except Exception:
            pass
        time.sleep(0.2)
    if state is None:
        raw = cdp.evaluate("window.WebActogramNative.getState()")
        state = json.loads(raw) if isinstance(raw, str) else raw
        raise AssertionError("Android did not complete encrypted pairing/sync: toast=%r state=%s" % (last_toast, json.dumps(state)[:1200]))
    pairs = state.get("pairs", [])
    check(len(pairs) == 1 and pairs[0].get("last_sync_status") == "ok", "Android paired with desktop over encrypted LAN and first bidirectional sync ok")
    check(state.get("history", {}).get("observation_count", 0) >= 2, "Android store received desktop timestamp while retaining local mobile timestamp")
    device_summaries = state.get("paired_devices", [])
    ids = {d.get("device_id") for d in device_summaries}
    check(len(ids) >= 2 and any(d.get("local") is True for d in device_summaries), "per-device provenance preserved on Android paired device summaries")
    synced_sources = [s.get("source_id") for s in state.get("sources", [])]
    check(any(str(sid).startswith("synced:browser:chromium:synthetic-lan@") for sid in synced_sources), "synced desktop source namespaced by device for mobile graph/export")
    check(any(s.get("consent") == "synced" and "browser:chromium:synthetic-lan" in str(s.get("source_id", "")) for s in state.get("sources", [])), "synced source consent/device provenance label visible")

    export_raw = cdp.evaluate("window.WebActogramNative.exportObservations('json')")
    export_doc = json.loads(export_raw) if isinstance(export_raw, str) else export_raw
    check(export_doc.get("scope") == "all_stored_observations" and len(export_doc.get("observations", [])) >= 2, "Android full-history JSON export includes both devices after sync")
    check(len(export_doc.get("live_runs", [])) >= 1, "Android store preserved received live run in export")
    desktop_exported = [o for o in export_doc.get("observations", []) if o.get("timestamp_utc_us") == desktop_ts_us]
    mobile_exported = [o for o in export_doc.get("observations", []) if o.get("timestamp_utc_us") == mobile_ts_ms * 1000]
    check(bool(desktop_exported) and mobile_exported, "Android export preserves exact desktop microsecond and local millisecond timestamps")
    check(bool(desktop_exported) and desktop_exported[0].get("device_id") != device_id, "Android export keeps remote device provenance on microsecond-precise observation")
    exported_text = json.dumps(export_doc).lower()
    check(all(word not in exported_text for word in ("title", "package_name", "sentinel", "url")), "Android sync storage/export contains only timestamp allowlisted fields")
    check(store.history_summary()["observation_count"] == 2, "desktop imported mobile synthetic timestamp and retained its local timestamp")
    check(store.read_live_runs() and len(store.read_live_runs()) >= 1, "desktop live run retained")

    pair_id = pairs[0]["pair_id"]
    before_count = state.get("history", {}).get("observation_count")
    repeat_raw = cdp.evaluate("window.WebActogramNative.syncNow(" + json.dumps(pair_id) + ")")
    repeat = json.loads(repeat_raw) if isinstance(repeat_raw, str) else repeat_raw
    result0 = (repeat.get("results") or [{}])[0]
    check(result0.get("status") == "ok" and result0.get("imported") == 0, "Android repeated encrypted LAN sync is idempotent and imports no duplicates")
    state2_raw = cdp.evaluate("window.WebActogramNative.getState()")
    state2 = json.loads(state2_raw) if isinstance(state2_raw, str) else state2_raw
    check(state2.get("history", {}).get("observation_count") == before_count and store.history_summary()["observation_count"] == 2, "full history counts unchanged after repeated sync")

    # Stop session sharing via visible control and confirm listener state closes.
    cdp.evaluate("document.getElementById('lan-disable').click()")
    cdp.wait_js("document.getElementById('pairing-dialog').innerText.includes('Local-network sharing is off')", timeout=15)
    state3_raw = cdp.evaluate("window.WebActogramNative.getState()")
    state3 = json.loads(state3_raw) if isinstance(state3_raw, str) else state3_raw
    check(state3.get("lan_share", {}).get("active") is False and state3.get("pairing", {}).get("loopback_only") is True, "Android Stop sharing closes LAN listener and restores local-only state")
    cdp.close()
    cdp = None
    EVIDENCE.write_text(json.dumps({"serial": SERIAL, "avd": "wa-p1f-api34", "checks": checks, "mobile_device": device_id, "desktop_host": host,
                                    "mobile_ts_ms": mobile_ts_ms, "desktop_ts_us": desktop_ts_us, "observation_count_mobile": state3.get("history", {}).get("observation_count")}, indent=2) + "\n", encoding="utf-8")
    print("E2E_CHECKS", len(checks), flush=True)
finally:
    if cdp is not None:
        try:
            cdp.evaluate("window.WebActogramNative.disableLanShare && window.WebActogramNative.disableLanShare()")
        except Exception:
            pass
        cdp.close()
    if service is not None:
        try:
            service.disable_lan_share()
        except Exception:
            pass
    shell("am force-stop " + PKG, check_rc=False)
