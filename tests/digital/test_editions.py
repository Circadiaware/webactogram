"""Build-time personal/participant edition separation tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from webactogram.digital.editions import (
    FORBIDDEN_PARTICIPANT_PATTERN,
    SOURCE_DIR,
    build_all,
    build_edition,
)
from webactogram.digital.service import DigitalActogramService
from webactogram.digital.store import ActogramStore
from webactogram.digital.web import DigitalActogramHTTPServer


def test_personal_and_participant_artifacts_are_separate_and_participant_omits_personal_only_tokens(tmp_path):
    built = build_all(tmp_path / "editions")
    personal = built["personal"]
    participant = built["participant"]
    assert personal != participant and personal.is_dir() and participant.is_dir()
    for directory in (personal, participant):
        for name in ("index.html", "r1a.css", "app.css", "app.js", "edition.json"):
            assert (directory / name).is_file(), (directory, name)
    personal_manifest = json.loads((personal / "edition.json").read_text(encoding="utf-8"))
    participant_manifest = json.loads((participant / "edition.json").read_text(encoding="utf-8"))
    assert personal_manifest["edition"] == "personal"
    assert participant_manifest["edition"] == "participant"
    assert participant_manifest["features"] == ["graph", "sync", "local_export"]
    assert set(participant_manifest["exports"]) == {"json", "csv", "svg", "png"}

    personal_blob = "\n".join((personal / name).read_text(encoding="utf-8") for name in ("index.html", "r1a.css", "app.css", "app.js", "edition.json"))
    participant_blob = "\n".join((participant / name).read_text(encoding="utf-8") for name in ("index.html", "r1a.css", "app.css", "app.js", "edition.json"))
    assert "research/screening" in personal_blob
    assert ".research{" in personal_blob
    match = FORBIDDEN_PARTICIPANT_PATTERN.search(participant_blob)
    assert match is None, "participant artifact retained forbidden token: {}".format(match.group(0) if match else "")
    assert ".research{" not in participant_blob and "hyp-band" not in participant_blob
    assert "personal build" not in participant_blob.lower()
    assert "participant build" in participant_blob.lower()
    for blob in (personal_blob, participant_blob):
        assert "Pairing and mobile adapters are not included" not in blob
        assert "accepted 26-check synthetic E2E" in blob
        assert "iOS source remains uncompiled and unverified on this host" in blob
        assert "camera QR scanner" in blob and "background or automatic sync" in blob and "cloud service" in blob
        assert "desktop-joining-Android/reverse pairing" in blob and "two-host physical LAN/firewall traversal" in blob

    # Participant keeps the real observation graph, pairing/sync and all local exports.
    for token in ("pair-create", "pair-join", "data-sync-now", "download-svg", "download-png", "download-json", "download-csv", "/api/export", "renderGrid", "sampling tape"):
        assert token.lower() in participant_blob.lower(), token
    # Generated bundles differ structurally and are not a runtime switch over identical assets.
    assert (personal / "r1a.css").read_bytes() != (participant / "r1a.css").read_bytes()
    assert (personal / "app.js").read_bytes() != (participant / "app.js").read_bytes()


def test_participant_artifact_is_served_without_personal_tokens_and_keeps_graph_sync_exports(tmp_path):
    participant = build_edition("participant", tmp_path / "participant")
    service = DigitalActogramService(
        ActogramStore(tmp_path / "store.sqlite3"),
        source_provider=lambda: [],
        live_sources_provider=lambda: [],
    )
    server = DigitalActogramHTTPServer(("127.0.0.1", 0), service, static_dir=participant)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:{}".format(server.server_address[1])
    try:
        with urllib.request.urlopen(base + "/", timeout=10) as res:
            html = res.read().decode("utf-8")
        assert "participant build" in html.lower()
        assert FORBIDDEN_PARTICIPANT_PATTERN.search(html) is None
        assert "wa-token" not in html and server.token not in html
        assert FORBIDDEN_PARTICIPANT_PATTERN.search(html) is None
        headers = {"X-WebActogram-Token": server.token}
        for path in ("/app.js", "/r1a.css", "/app.css"):
            with urllib.request.urlopen(base + path, timeout=10) as res:
                text = res.read().decode("utf-8")
            assert FORBIDDEN_PARTICIPANT_PATTERN.search(text) is None, path
        request = urllib.request.Request(base + "/api/state", headers=headers)
        with urllib.request.urlopen(request, timeout=10) as res:
            state = json.loads(res.read().decode("utf-8"))
        assert state["capabilities"]["pairing_sync"] is True
        assert state["storage"]["retention"] == "all_stored_history"
        request = urllib.request.Request(base + "/api/export?format=json", headers=headers)
        with urllib.request.urlopen(request, timeout=10) as res:
            exported = json.loads(res.read().decode("utf-8"))
        assert exported["scope"] == "all_stored_observations"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_digital_package_import_does_not_load_legacy_stack_or_browser_history():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    code = (
        "import sys; import webactogram.digital; "
        "bad=[m for m in ('webactogram.webactogram','pandas','browser_history','matplotlib','scipy','numpy') if m in sys.modules]; "
        "print(','.join(bad)); sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert SOURCE_DIR.is_dir()
