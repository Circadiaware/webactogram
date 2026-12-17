"""Compile and run pure JVM Android contract tests with installed JDK only (no device or Android runtime)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mobile" / "tools"))
from build_android import find_jdk


def main():
    jdk = find_jdk()
    javac = jdk / "bin" / ("javac.exe" if sys.platform == "win32" else "javac")
    java = jdk / "bin" / ("java.exe" if sys.platform == "win32" else "java")
    out = ROOT / "build" / "mobile" / "tests" / "classes"
    out.mkdir(parents=True, exist_ok=True)
    source_root = ROOT / "mobile" / "android" / "src" / "org" / "webactogram" / "mobile"
    tests_root = ROOT / "mobile" / "android" / "tests"
    sources = [
        source_root / "ObservationContract.java",
        source_root / "LanCrypto.java",
        source_root / "QrSvg.java",
        source_root / "SyncRules.java",
        tests_root / "ObservationContractTest.java",
        tests_root / "MobileLanContractTest.java",
    ]
    compile_result = subprocess.run([str(javac), "-encoding", "UTF-8", "-d", str(out)] + [str(s) for s in sources], capture_output=True, text=True, check=False)
    if compile_result.returncode != 0:
        sys.stderr.write(compile_result.stdout + compile_result.stderr)
        return compile_result.returncode
    for test_class in ("org.webactogram.mobile.ObservationContractTest", "org.webactogram.mobile.MobileLanContractTest"):
        run = subprocess.run([str(java), "-cp", str(out), test_class], capture_output=True, text=True, check=False)
        print(run.stdout, end="")
        if run.returncode != 0:
            sys.stderr.write(run.stderr)
            return run.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
