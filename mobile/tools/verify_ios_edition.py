"""Build-phase verification for separate iOS personal/participant targets (runs without Xcode on any Python 3 host)."""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_PARTICIPANT = re.compile(
    r"research|screening|analysis|hypothes|\blens\b|model\s+a|model\s+b|diagnos|medical|sleep|health|inference",
    re.IGNORECASE,
)
REQUIRED_WEB_FILES = ("index.html", "app.js", "r1a.css", "mobile.css", "edition.json")


def verify(edition, web_dir, plist_path):
    if edition not in ("personal", "participant"):
        raise ValueError("unsupported edition")
    web = Path(web_dir)
    plist = Path(plist_path)
    expected_folder = "ParticipantWeb" if edition == "participant" else "PersonalWeb"
    for name in REQUIRED_WEB_FILES:
        if not (web / name).is_file():
            raise RuntimeError("missing generated Web asset {} in {}".format(name, web))
    manifest = json.loads((web / "edition.json").read_text(encoding="utf-8"))
    if manifest.get("edition") != edition:
        raise RuntimeError("Web asset edition mismatch: expected {}, found {}".format(edition, manifest.get("edition")))
    if not plist.is_file():
        raise RuntimeError("missing plist {}".format(plist))
    info = plistlib.loads(plist.read_bytes())
    if info.get("WebActogramEdition") != edition:
        raise RuntimeError("Info.plist edition mismatch: expected {}, found {}".format(edition, info.get("WebActogramEdition")))
    if info.get("WebActogramWebFolder") != expected_folder:
        raise RuntimeError("Info.plist Web folder mismatch: expected {}, found {}".format(expected_folder, info.get("WebActogramWebFolder")))
    if edition == "participant":
        for name in REQUIRED_WEB_FILES:
            text = (web / name).read_text(encoding="utf-8")
            match = FORBIDDEN_PARTICIPANT.search(text)
            if match:
                raise RuntimeError("participant Web asset {} retained forbidden token: {}".format(name, match.group(0)))
        if info.get("WebActogramEdition") != "participant":
            raise RuntimeError("participant Info.plist is not marked participant")
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fail the iOS build when edition assets/plist mismatch or participant tokens remain.")
    parser.add_argument("--edition", required=True, choices=["personal", "participant"])
    parser.add_argument("--web", required=True)
    parser.add_argument("--plist", required=True)
    args = parser.parse_args(argv)
    try:
        verify(args.edition, args.web, args.plist)
    except Exception as exc:
        sys.stderr.write("WebActogram iOS edition verification failed: {}\n".format(exc))
        return 1
    print("WebActogram iOS {} edition verified".format(args.edition))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
