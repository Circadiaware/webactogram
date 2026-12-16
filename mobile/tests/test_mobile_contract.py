"""Static and contract tests for native mobile sources, edition generation and built Android APKs (no device access)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "mobile" / "tools"))
from webactogram.digital.editions import FORBIDDEN_PARTICIPANT_PATTERN
from build_mobile_editions import build_mobile_edition
from build_android import find_jdk, find_sdk, pick_build_tools, tool


def test_android_manifest_is_offline_usage_access_only_and_no_internet():
    manifest = (ROOT / "mobile" / "android" / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert "android.permission.PACKAGE_USAGE_STATS" in manifest
    assert "INTERNET" not in manifest and "ACCESS_NETWORK_STATE" not in manifest
    assert "android:allowBackup=\"false\"" in manifest
    assert "android:usesCleartextTraffic=\"false\"" in manifest
    assert "android:minSdkVersion=\"28\"" in manifest and "android:targetSdkVersion=\"35\"" in manifest
    assert manifest.count("<activity") == 1 and manifest.count("<service") == 0 and manifest.count("<receiver") == 0
    assert 'android:exported="true"' in manifest and "android.intent.category.LAUNCHER" in manifest
    assert 'android:debuggable="true"' in manifest
    assert 'android:name="org.webactogram.mobile.MainActivity"' in manifest
    java_dir = ROOT / "mobile" / "android" / "src" / "org" / "webactogram" / "mobile"
    assert "class MainActivity" in (java_dir / "MainActivity.java").read_text(encoding="utf-8")


def test_android_java_sources_are_framework_only_and_never_read_content_or_event_identities():
    java_dir = ROOT / "mobile" / "android" / "src" / "org" / "webactogram" / "mobile"
    sources = {p.name: p.read_text(encoding="utf-8") for p in java_dir.glob("*.java")}
    all_java = "\n".join(sources.values())
    for forbidden in ("okhttp", "HttpURLConnection", "java.net.", "android.util.Log", "Log.d(", "Log.i(", "Log.e("):
        assert forbidden not in all_java, forbidden
    reader = sources["UsageAccessReader.java"]
    for forbidden_event_call in (".getPackageName()", ".getClassName()", ".getExtras()", ".getApplicationInfo()", "getTaskRoot"):
        if forbidden_event_call == ".getPackageName()":
            # Only context.getPackageName() for the app's own AppOps check is allowed; event.getPackageName() is not.
            assert "event.getPackageName" not in reader
            package_lines = [line for line in reader.splitlines() if ".getPackageName()" in line]
            assert package_lines and all("context.getPackageName()" in line for line in package_lines)
        else:
            assert forbidden_event_call not in reader, forbidden_event_call
    assert "UsageEvents.Event.USER_INTERACTION" in reader
    assert "queryEvents(0L, nowMs)" in reader
    assert "event.getTimeStamp()" in reader
    store = sources["AndroidStore.java"]
    assert "observations_no_update" in store and "observations_no_delete" in store
    assert "CREATE TABLE observations" in store
    schema = store.lower().split("create table observations", 1)[1].split("without rowid", 1)[0]
    for forbidden_col in ("title", "url", "package_name", "class_name", "extras"):
        assert forbidden_col not in schema
    bridge = sources["NativeBridge.java"]
    for method in ("getState", "attestSoleUser", "setConsent", "openUsageAccessSettings", "refreshSource", "recordInAppTimestamp", "getObservationsBetween", "exportObservations", "saveExport"):
        assert "@JavascriptInterface\n    public String " + method in bridge
    activity = sources["MainActivity.java"]
    assert "setAllowFileAccess(false)" in activity and "setAllowContentAccess(false)" in activity
    assert "MIXED_CONTENT_NEVER_ALLOW" in activity and "shouldOverrideUrlLoading" in activity
    assert "getAssets().open(\"web/\"" in activity


def test_shared_mobile_ui_has_offline_contract_and_no_inline_style_attributes():
    html = (ROOT / "mobile" / "shared" / "web" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "mobile" / "shared" / "web" / "app.js").read_text(encoding="utf-8")
    assert "connect-src 'none'" in html and "https://" not in html.replace("http://www.w3.org/2000/svg", "")
    assert "style=" not in html and 'style="' not in js
    for token in ("renderGrid", "buildGraphSvg", "download-json", "download-csv", "download-svg", "download-png", "attestSoleUser", "setConsent", "recordInAppTimestamp", "openUsageAccessSettings", "refreshSource", "getObservationsBetween", "saveExport"):
        assert token in js, token
    assert "window.WebActogramNative" in js
    assert "Optional research/screening layers are later milestones." in js


def test_personal_and_participant_mobile_assets_are_separately_generated_and_participant_is_clean(tmp_path):
    personal = build_mobile_edition("personal", tmp_path / "personal")
    participant = build_mobile_edition("participant", tmp_path / "participant")
    for directory in (personal, participant):
        for name in ("index.html", "app.js", "r1a.css", "mobile.css", "edition.json"):
            assert (directory / name).is_file()
    p_blob = "\n".join((participant / name).read_text(encoding="utf-8") for name in ("index.html", "app.js", "r1a.css", "mobile.css", "edition.json"))
    match = FORBIDDEN_PARTICIPANT_PATTERN.search(p_blob)
    assert match is None, match.group(0) if match else ""
    assert "research/screening" not in p_blob and ".research{" not in p_blob and "personal build" not in p_blob.lower()
    assert "participant build" in p_blob.lower()
    assert (personal / "app.js").read_bytes() != (participant / "app.js").read_bytes()
    assert (personal / "index.html").read_bytes() != (participant / "index.html").read_bytes()
    assert (personal / "r1a.css").read_bytes() != (participant / "r1a.css").read_bytes()
    assert json.loads((participant / "edition.json").read_text(encoding="utf-8"))["edition"] == "participant"
    for token in ("renderGrid", "download-json", "download-svg", "refreshSource", "recordInAppTimestamp", "attestSoleUser"):
        assert token in p_blob


def test_ios_source_project_adds_statements_are_negative_only_and_static_contract_matches(tmp_path):
    ios = ROOT / "mobile" / "ios" / "WebActogram"
    for name in ("AppDelegate.swift", "ViewController.swift", "NativeBridge.swift", "ObservationStore.swift", "Info.plist", "InfoParticipant.plist"):
        assert (ios / name).is_file(), name
    project_yml = (ROOT / "mobile" / "ios" / "project.yml").read_text(encoding="utf-8")
    assert "WebActogramPersonal:" in project_yml and "WebActogramParticipant:" in project_yml
    assert "schemes:" in project_yml and "WebActogramPersonal:" in project_yml
    assert "PersonalWeb" in project_yml and "ParticipantWeb" in project_yml
    assert project_yml.count("verify_ios_edition.py") == 2
    assert "preBuildScripts:" in project_yml
    swift = "\n".join((ios / name).read_text(encoding="utf-8") for name in ("AppDelegate.swift", "ViewController.swift", "NativeBridge.swift", "ObservationStore.swift"))
    for method in ("getState", "attestSoleUser", "setConsent", "openUsageAccessSettings", "refreshSource", "recordInAppTimestamp", "getObservationsBetween", "exportObservations", "saveExport"):
        assert '"' + method + '"' in swift, method
    assert "WKWebView" in swift and "WKScriptMessageHandler" in swift and "WebActogramNative" in swift
    assert "loadFileURL" in swift and ".cancel" in swift
    assert "import HealthKit" not in swift and "import FamilyControls" not in swift and "import DeviceActivity" not in swift
    assert "HKHealthStore" not in swift and "DeviceActivityCenter" not in swift and "AuthorizationCenter" not in swift
    plist = (ios / "Info.plist").read_text(encoding="utf-8")
    participant_plist = (ios / "InfoParticipant.plist").read_text(encoding="utf-8")
    assert "UIFileSharingEnabled" in plist and "LSSupportsOpeningDocumentsInPlace" in plist and "WebActogramEdition" in plist
    assert "<string>personal</string>" in plist and "<string>PersonalWeb</string>" in plist
    assert "<string>participant</string>" in participant_plist and "<string>ParticipantWeb</string>" in participant_plist
    assert "import HealthKit" not in plist and "NSHealth" not in plist and "com.apple.developer.family-controls" not in plist
    store = (ios / "ObservationStore.swift").read_text(encoding="utf-8")
    assert "ios:in_app:foreground" in store and "foreground-only" in store.lower() and "device-wide" in store.lower()
    # Corrupt/unreadable store must be quarantined and writes fail closed; save errors must surface, not be swallowed.
    assert "actogram.unreadable-" in store and "moveItem(at: fileURL, to: quarantine)" in store
    assert "storageError" in store and "write_blocked" in store and "private func save() throws" in store
    assert "try? raw.write" not in store and "if let raw = try? encoder.encode" not in store
    assert store.count("do { try save() } catch { data = previous; throw error }") >= 2
    # Build-phase script enforces asset/plist edition match and participant token exclusion.
    sys.path.insert(0, str(ROOT / "mobile" / "tools"))
    from verify_ios_edition import verify
    personal_web = build_mobile_edition("personal", tmp_path / "PersonalWeb")
    participant_web = build_mobile_edition("participant", tmp_path / "ParticipantWeb")
    assert verify("personal", personal_web, ios / "Info.plist") is True
    assert verify("participant", participant_web, ios / "InfoParticipant.plist") is True
    with pytest.raises(RuntimeError):
        verify("participant", personal_web, ios / "InfoParticipant.plist")
    with pytest.raises(RuntimeError):
        verify("personal", participant_web, ios / "Info.plist")
    tampered = tmp_path / "TamperedWeb"
    tampered.mkdir()
    for item in participant_web.iterdir():
        (tampered / item.name).write_text(item.read_text(encoding="utf-8"), encoding="utf-8")
    (tampered / "app.js").write_text((tampered / "app.js").read_text(encoding="utf-8") + "\n// research\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        verify("participant", tampered, ios / "InfoParticipant.plist")
    readme = (ROOT / "mobile" / "README.md").read_text(encoding="utf-8")
    assert "uncompiled and unverified" in readme.lower() and "no xcode/swift toolchain" in readme.lower()
    assert "not implemented" in readme.lower() and "wa-lan://" in readme


def test_android_pure_contract_jvm_tests_run_with_installed_jdk():
    jdk = find_jdk()
    assert (jdk / "bin").is_dir()
    result = subprocess.run([sys.executable, str(ROOT / "mobile" / "tools" / "run_android_tests.py")], cwd=str(ROOT), capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "CHECKS 17" in result.stdout
    assert result.stdout.count("PASS ") == 17


def test_built_apks_signature_manifest_assets_privacy_and_participant_omission():
    android_root = ROOT / "build" / "mobile" / "android"
    personal = android_root / "personal" / "WebActogram-personal-debug.apk"
    participant = android_root / "participant" / "WebActogram-participant-debug.apk"
    if not personal.is_file() or not participant.is_file():
        pytest.skip("APK artifacts not built yet; run mobile/tools/build_android.py")
    sdk = find_sdk()
    bt = pick_build_tools(sdk)
    for apk, edition in ((personal, "personal"), (participant, "participant")):
        verify = subprocess.run([str(tool(bt, "apksigner")), "verify", "--verbose", "--print-certs", str(apk)], capture_output=True, text=True, timeout=60, check=False)
        assert verify.returncode == 0 and "Verifies" in verify.stdout
        badging = subprocess.run([str(tool(bt, "aapt2")), "dump", "badging", str(apk)], capture_output=True, text=True, timeout=60, check=False)
        assert badging.returncode == 0
        assert "INTERNET" not in badging.stdout and "PACKAGE_USAGE_STATS" in badging.stdout
        assert "minSdkVersion:'28'" in badging.stdout and "targetSdkVersion:'35'" in badging.stdout
        assert "org.webactogram.digital." + edition in badging.stdout
        data = apk.read_bytes()
        raw = data.decode("latin1")
        for leaked in ("C:\\Users\\", "/home/", ".worktrees", "OPENCODE", "SENTINEL"):
            assert leaked not in raw, (edition, leaked)
        with zipfile.ZipFile(apk, "r") as z:
            names = z.namelist()
            assert "classes.dex" in names and "AndroidManifest.xml" in names
            assert "assets/web/index.html" in names and "assets/web/app.js" in names and "assets/web/edition.json" in names
            assert all(not n.startswith("assets/web/../") for n in names)
            assert not any("test" in n.lower() and n.startswith("assets/") for n in names)
            for name in names:
                if name.startswith("assets/web/"):
                    text = z.read(name).decode("utf-8")
                    if edition == "participant":
                        match = FORBIDDEN_PARTICIPANT_PATTERN.search(text)
                        assert match is None, (name, match.group(0) if match else "")
                    else:
                        pass
            if edition == "participant":
                dex_text = z.read("classes.dex").decode("latin1")
                match = FORBIDDEN_PARTICIPANT_PATTERN.search(dex_text)
                assert match is None, ("classes.dex", match.group(0) if match else "")
    info = json.loads((android_root / "build-info.json").read_text(encoding="utf-8"))
    by_edition = {item["edition"]: item for item in info}
    for apk, edition in ((personal, "personal"), (participant, "participant")):
        assert hashlib.sha256(apk.read_bytes()).hexdigest() == by_edition[edition]["sha256"]
