"""Deterministic offline Android build using only installed JDK 21 and Android SDK build-tools (no Gradle/downloads).

Builds signed debug APKs and operator-keystore non-debuggable release APKs for separate personal and participant editions, embeds only the generated local WebView assets, verifies signatures and computes SHA-256 hashes. Release passwords are read from files passed to apksigner; no release secret is hard-coded or printed.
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
VERSION_NAME = "0.10.4"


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


def build_edition(edition, sdk, jdk, platform, build_tools, release=False, release_signing=None):
    variant = "release" if release else "debug"
    work = ROOT / "build" / "mobile" / "android" / (edition + "-release" if release else edition)
    assets_root = work / "assets"
    assets_web = assets_root / "web"
    build_mobile_edition(edition, assets_web)
    generated = ROOT / "build" / "mobile" / "android" / "generated" / PACKAGE.replace(".", "/")
    generated.mkdir(parents=True, exist_ok=True)
    debug_value = "false" if release else "true"
    (generated / "BuildConfig.java").write_text(
        "package {};\npublic final class BuildConfig {{\n    public static final String EDITION = \"{}\";\n    public static final String VERSION_NAME = \"{}\";\n    public static final boolean DEBUG = {};\n}}\n".format(PACKAGE, edition, VERSION_NAME, debug_value),
        encoding="utf-8",
    )
    manifest_template = (ANDROID_SRC / "AndroidManifest.xml").read_text(encoding="utf-8")
    application_id = "org.webactogram.digital.personal" if edition == "personal" else "org.webactogram.digital.participant"
    app_label = "WebActogram" if edition == "personal" else "WebActogram Participant"
    manifest = manifest_template.replace("__APPLICATION_ID__", application_id).replace("__APP_LABEL__", app_label)
    if release:
        if 'android:debuggable="true"' not in manifest:
            raise SystemExit("release manifest template must declare debuggable before override")
        manifest = manifest.replace('android:debuggable="true"', 'android:debuggable="false"')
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
    final_apk = work / ("WebActogram-{}-{}.apk".format(edition, variant))
    if release:
        if not release_signing:
            raise SystemExit("release signing configuration is required")
        keystore = Path(release_signing["keystore"])
        pass_file = Path(release_signing["keystore_pass_file"])
        key_pass_file = Path(release_signing["key_pass_file"])
        alias = release_signing["key_alias"]
        sign_command = [
            tool(build_tools, "apksigner"), "sign",
            "--ks", str(keystore), "--ks-pass", "file:" + str(pass_file),
            "--key-pass", "file:" + str(key_pass_file),
            "--ks-key-alias", alias, "--out", final_apk, aligned,
        ]
    else:
        keystore = ROOT / "build" / "mobile" / "android" / "debug.keystore"
        if not keystore.is_file():
            run_command([
                keytool, "-genkeypair", "-keystore", keystore, "-storepass", "android", "-keypass", "android",
                "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                "-dname", "CN=WebActogram Debug,O=WebActogram,C=US",
            ])
        sign_command = [
            tool(build_tools, "apksigner"), "sign",
            "--ks", str(keystore), "--ks-pass", "pass:android", "--key-pass", "pass:android",
            "--ks-key-alias", "androiddebugkey", "--out", final_apk, aligned,
        ]
    run_command(sign_command)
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
        "variant": variant,
        "debuggable": not release,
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


def _release_value(cli_value, env_name):
    if cli_value is not None and str(cli_value).strip():
        return str(cli_value).strip()
    value = os.environ.get(env_name, "").strip()
    return value


def _require_secret_file(path_text, option, env_name):
    path = Path(path_text).expanduser().resolve()
    if not path.is_file() or path.stat().st_size == 0:
        raise SystemExit("{} (or {}) must point to an existing non-empty password file".format(option, env_name))
    return str(path)


def resolve_release_signing(args):
    """Resolve operator keystore paths and alias for a release build without embedding secrets."""
    keystore_text = _release_value(args.keystore, "WEBACTOGRAM_ANDROID_KEYSTORE")
    if not keystore_text:
        raise SystemExit("Release signing requires --keystore <path> or WEBACTOGRAM_ANDROID_KEYSTORE; no debug keystore fallback is allowed")
    keystore = Path(keystore_text).expanduser().resolve()
    if not keystore.is_file() or keystore.stat().st_size == 0:
        raise SystemExit("Release keystore file not found or empty: {}".format(args.keystore or "WEBACTOGRAM_ANDROID_KEYSTORE"))
    pass_text = _release_value(args.keystore_pass_file, "WEBACTOGRAM_ANDROID_KEYSTORE_PASSWORD_FILE")
    if not pass_text:
        raise SystemExit("Release signing requires --keystore-pass-file <path> or WEBACTOGRAM_ANDROID_KEYSTORE_PASSWORD_FILE")
    pass_file = _require_secret_file(pass_text, "--keystore-pass-file", "WEBACTOGRAM_ANDROID_KEYSTORE_PASSWORD_FILE")
    key_pass_text = _release_value(args.key_pass_file, "WEBACTOGRAM_ANDROID_KEY_PASSWORD_FILE")
    key_pass_file = _require_secret_file(key_pass_text, "--key-pass-file", "WEBACTOGRAM_ANDROID_KEY_PASSWORD_FILE") if key_pass_text else pass_file
    alias = _release_value(args.key_alias, "WEBACTOGRAM_ANDROID_KEY_ALIAS")
    if not alias:
        raise SystemExit("Release signing requires --key-alias <alias> or WEBACTOGRAM_ANDROID_KEY_ALIAS")
    return {
        "keystore": str(keystore),
        "keystore_pass_file": pass_file,
        "key_pass_file": key_pass_file,
        "key_alias": alias,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build offline signed debug or operator-keystore release APKs using installed JDK and Android SDK tools.")
    parser.add_argument("--sdk", default=None)
    parser.add_argument("--jdk", default=None)
    parser.add_argument("--edition", choices=["personal", "participant", "both"], default="both")
    parser.add_argument("--release", action="store_true", help="Build non-debuggable release APKs (requires operator-supplied keystore and password files)")
    parser.add_argument("--keystore", default=None, help="Release keystore path (or WEBACTOGRAM_ANDROID_KEYSTORE)")
    parser.add_argument("--keystore-pass-file", default=None, help="File containing keystore password (or WEBACTOGRAM_ANDROID_KEYSTORE_PASSWORD_FILE)")
    parser.add_argument("--key-pass-file", default=None, help="Optional file containing key password (or WEBACTOGRAM_ANDROID_KEY_PASSWORD_FILE); defaults to keystore password file")
    parser.add_argument("--key-alias", default=None, help="Release key alias (or WEBACTOGRAM_ANDROID_KEY_ALIAS)")
    args = parser.parse_args(argv)
    release_signing = resolve_release_signing(args) if args.release else None
    sdk = find_sdk(args.sdk)
    jdk = find_jdk(args.jdk)
    platform = pick_platform(sdk)
    build_tools = pick_build_tools(sdk)
    editions = ["personal", "participant"] if args.edition == "both" else [args.edition]
    results = []
    for edition in editions:
        info = build_edition(edition, sdk, jdk, platform, build_tools, release=args.release, release_signing=release_signing)
        results.append(info)
        print("Built {} APK: {}".format(edition, info["path"]))
        print("  variant={} debuggable={} bytes={} sha256={} package={} platform={} build-tools={}".format(info["variant"], info["debuggable"], info["bytes"], info["sha256"], info["applicationId"], info["platform"], info["build_tools"]))
    info_name = "build-info-release.json" if args.release else "build-info.json"
    (ROOT / "build" / "mobile" / "android" / info_name).write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
