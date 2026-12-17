"""Deterministic offline Android build using only installed JDK 21 and Android SDK build-tools (no Gradle/downloads).

Builds signed debug APKs for separate personal and participant editions, embeds only the generated local WebView assets, verifies signatures and computes SHA-256 hashes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "mobile" / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "mobile" / "tools"))

from build_mobile_editions import build_mobile_edition, FORBIDDEN_PARTICIPANT_PATTERN

ANDROID_SRC = ROOT / "mobile" / "android"
PACKAGE = "org.webactogram.mobile"
VERSION_NAME = "0.10.2"


def find_jdk(explicit=None):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("JAVA_HOME"):
        candidates.append(Path(os.environ["JAVA_HOME"]))
    try:
        out = subprocess.run(["java", "-XshowSettings:properties", "-version"], capture_output=True, text=True, timeout=15, check=False)
        match = re.search(r"java\.home\s*=\s*(.+)", out.stdout + out.stderr)
        if match:
            candidates.append(Path(match.group(1).strip()))
    except Exception:
        pass
    which = shutil.which("javac")
    if which:
        candidates.append(Path(which).resolve().parent.parent)
    for home in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if home:
            java_dir = Path(home) / "Java"
            if java_dir.is_dir():
                for child in sorted(java_dir.iterdir(), reverse=True):
                    candidates.append(child)
    for candidate in candidates:
        if (candidate / "bin" / ("javac.exe" if os.name == "nt" else "javac")).is_file():
            return candidate
    raise SystemExit("JDK with javac/keytool not found; pass --jdk <path>")


def find_sdk(explicit=None):
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    for env_name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(env_name):
            candidates.append(Path(os.environ[env_name]))
    home = Path.home()
    candidates.extend([
        home / "AppData" / "Local" / "Android" / "Sdk",
        home / "Android" / "Sdk",
        home / "Library" / "Android" / "sdk",
        Path("/usr/lib/android-sdk"),
    ])
    for candidate in candidates:
        if (candidate / "platforms").is_dir() and (candidate / "build-tools").is_dir():
            return candidate
    raise SystemExit("Android SDK with platforms/ and build-tools/ not found; pass --sdk <path>")


def pick_platform(sdk):
    versions = []
    for child in (sdk / "platforms").iterdir():
        if child.is_dir() and (child / "android.jar").is_file():
            match = re.match(r"android-(\d+(?:\.\d+)?)$", child.name)
            if match:
                versions.append((float(match.group(1)), child))
    if not versions:
        raise SystemExit("no Android platform with android.jar found")
    # Prefer API 35 when present for stable compile behavior; otherwise newest installed.
    for version, path in sorted(versions, reverse=True):
        if int(version) == 35:
            return path
    return sorted(versions, reverse=True)[0][1]


def pick_build_tools(sdk):
    dirs = []
    for child in (sdk / "build-tools").iterdir():
        if child.is_dir() and (child / "aapt2.exe").exists() or (child / "aapt2").exists():
            dirs.append(child)
    if not dirs:
        raise SystemExit("no Android build-tools with aapt2 found")
    for path in sorted(dirs, key=lambda p: [int(x) if x.isdigit() else 0 for x in re.split(r"[.]", p.name)], reverse=True):
        if path.name == "35.0.0":
            return path
    return sorted(dirs, reverse=True)[0]


def tool(build_tools, name):
    for suffix in (".exe", ".bat", ""):
        candidate = build_tools / (name + suffix)
        if candidate.is_file():
            return candidate
    raise SystemExit("missing build tool {}".format(name))


def run_command(command, cwd=None, timeout=120):
    if os.name == "nt" and str(command[0]).lower().endswith(".bat"):
        command = ["cmd.exe", "/c"] + [str(c) for c in command]
    result = subprocess.run([str(c) for c in command], cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode != 0:
        sys.stderr.write(result.stdout[-3000:])
        sys.stderr.write(result.stderr[-3000:])
        raise SystemExit("command failed ({})".format(result.returncode))
    return result


def build_edition(edition, sdk, jdk, platform, build_tools):
    work = ROOT / "build" / "mobile" / "android" / edition
    assets_root = work / "assets"
    assets_web = assets_root / "web"
    build_mobile_edition(edition, assets_web)
    generated = ROOT / "build" / "mobile" / "android" / "generated" / PACKAGE.replace(".", "/")
    generated.mkdir(parents=True, exist_ok=True)
    (generated / "BuildConfig.java").write_text(
        "package {};\npublic final class BuildConfig {{\n    public static final String EDITION = \"{}\";\n    public static final String VERSION_NAME = \"{}\";\n    public static final boolean DEBUG = true;\n}}\n".format(PACKAGE, edition, VERSION_NAME),
        encoding="utf-8",
    )
    manifest_template = (ANDROID_SRC / "AndroidManifest.xml").read_text(encoding="utf-8")
    application_id = "org.webactogram.digital.personal" if edition == "personal" else "org.webactogram.digital.participant"
    app_label = "WebActogram" if edition == "personal" else "WebActogram Participant"
    manifest = manifest_template.replace("__APPLICATION_ID__", application_id).replace("__APP_LABEL__", app_label)
    manifest_path = work / "AndroidManifest.xml"
    manifest_path.write_text(manifest, encoding="utf-8", newline="\n")
    classes = work / "classes"
    classes.mkdir(parents=True, exist_ok=True)
    for stale in classes.rglob("*.class"):
        stale.unlink()
    sources = sorted((ANDROID_SRC / "src" / "org" / "webactogram" / "mobile").glob("*.java")) + [generated / "BuildConfig.java"]
    android_jar = platform / "android.jar"
    javac = jdk / "bin" / ("javac.exe" if os.name == "nt" else "javac")
    keytool = jdk / "bin" / ("keytool.exe" if os.name == "nt" else "keytool")
    run_command([javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options", "-classpath", android_jar, "-d", classes] + sources)
    class_files = sorted(classes.rglob("*.class"))
    dex_dir = work / "dex"
    dex_dir.mkdir(parents=True, exist_ok=True)
    for stale in dex_dir.glob("*.dex"):
        stale.unlink()
    run_command([tool(build_tools, "d8"), "--release", "--lib", android_jar, "--output", dex_dir] + class_files)
    base_apk = work / "base-unaligned.apk"
    run_command([
        tool(build_tools, "aapt2"), "link",
        "-o", base_apk,
        "--manifest", manifest_path,
        "-I", android_jar,
        "-A", assets_root,
        "--min-sdk-version", "28",
        "--target-sdk-version", "35",
        "--version-code", "1",
        "--version-name", VERSION_NAME,
    ])
    unaligned = work / "unaligned.apk"
    dex_bytes = (dex_dir / "classes.dex").read_bytes()
    with zipfile.ZipFile(base_apk, "r") as zin, zipfile.ZipFile(unaligned, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr("classes.dex", dex_bytes)
    aligned = work / "aligned.apk"
    run_command([tool(build_tools, "zipalign"), "-f", "4", unaligned, aligned])
    keystore = ROOT / "build" / "mobile" / "android" / "debug.keystore"
    if not keystore.is_file():
        run_command([
            keytool, "-genkeypair", "-keystore", keystore, "-storepass", "android", "-keypass", "android",
            "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=WebActogram Debug,O=WebActogram,C=US",
        ])
    final_apk = work / ("WebActogram-{}-debug.apk".format(edition))
    run_command([
        tool(build_tools, "apksigner"), "sign",
        "--ks", keystore, "--ks-pass", "pass:android", "--key-pass", "pass:android",
        "--ks-key-alias", "androiddebugkey", "--out", final_apk, aligned,
    ])
    verify = run_command([tool(build_tools, "apksigner"), "verify", "--verbose", "--print-certs", final_apk])
    # Participant package check: every bundled web asset must be free of personal-only tokens.
    with zipfile.ZipFile(final_apk, "r") as apk:
        for name in apk.namelist():
            if name.startswith("assets/web/"):
                text = apk.read(name).decode("utf-8", errors="strict")
                if edition == "participant":
                    match = FORBIDDEN_PARTICIPANT_PATTERN.search(text)
                    if match:
                        raise SystemExit("participant APK retained forbidden token in {}: {}".format(name, match.group(0)))
                if edition == "personal":
                    pass
    digest = hashlib.sha256(final_apk.read_bytes()).hexdigest()
    return {
        "edition": edition,
        "path": str(final_apk),
        "bytes": final_apk.stat().st_size,
        "sha256": digest,
        "applicationId": application_id,
        "verify": verify.stdout.strip(),
        "sdk": str(sdk),
        "build_tools": build_tools.name,
        "platform": platform.name,
        "jdk": str(jdk),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build offline signed debug APKs using installed JDK and Android SDK tools.")
    parser.add_argument("--sdk", default=None)
    parser.add_argument("--jdk", default=None)
    parser.add_argument("--edition", choices=["personal", "participant", "both"], default="both")
    args = parser.parse_args(argv)
    sdk = find_sdk(args.sdk)
    jdk = find_jdk(args.jdk)
    platform = pick_platform(sdk)
    build_tools = pick_build_tools(sdk)
    editions = ["personal", "participant"] if args.edition == "both" else [args.edition]
    results = []
    for edition in editions:
        info = build_edition(edition, sdk, jdk, platform, build_tools)
        results.append(info)
        print("Built {} APK: {}".format(edition, info["path"]))
        print("  bytes={} sha256={} package={} platform={} build-tools={}".format(info["bytes"], info["sha256"], info["applicationId"], info["platform"], info["build_tools"]))
    (ROOT / "build" / "mobile" / "android" / "build-info.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
