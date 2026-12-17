"""Build-time generator for separate personal and participant mobile WebView assets (no runtime toggle)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from webactogram.digital.editions import FORBIDDEN_PARTICIPANT_PATTERN, _strip_research_css

SHARED = ROOT / "mobile" / "shared" / "web"
R1A_SOURCE = SRC / "webactogram" / "digital" / "web" / "r1a.css"

PARTICIPANT_JS_REPLACEMENTS = (
    (
        "Optional research/screening layers are later milestones. ",
        "",
    ),
    (
        "WebActogram is not a medical device and does not diagnose, score or validate sleep. Missing periods and gaps are unavailable, not quiet.",
        "Missing periods and gaps are unavailable, not quiet.",
    ),
)
PARTICIPANT_HTML_REPLACEMENTS = (
    ('<body class="personal-build">', '<body class="participant-build">'),
    (
        "<strong>WebActogram digital actogram &middot; personal build.</strong> Native on-device timestamp-only evidence; not a medical device and not a validated sleep assessment. No content is collected.",
        "<strong>WebActogram digital actogram &middot; participant build.</strong> Native on-device timestamp-only evidence. Missing periods are unavailable, not quiet. No content is collected.",
    ),
)


def _must_replace(text, old, new, filename):
    if old not in text:
        raise RuntimeError("mobile edition build expected source text missing in {}".format(filename))
    return text.replace(old, new)


def build_mobile_edition(edition, out_dir):
    if edition not in ("personal", "participant"):
        raise ValueError("unsupported mobile edition")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html = (SHARED / "index.html").read_text(encoding="utf-8")
    js = (SHARED / "app.js").read_text(encoding="utf-8")
    css_mobile = (SHARED / "mobile.css").read_text(encoding="utf-8")
    css_r1a = R1A_SOURCE.read_text(encoding="utf-8")
    html = _must_replace(html, "__WA_EDITION__", edition, "index.html")
    if edition == "participant":
        for old, new in PARTICIPANT_HTML_REPLACEMENTS:
            html = _must_replace(html, old, new, "index.html")
        for old, new in PARTICIPANT_JS_REPLACEMENTS:
            js = _must_replace(js, old, new, "app.js")
        css_r1a = _strip_research_css(css_r1a)
    files = {
        "index.html": html,
        "app.js": js,
        "r1a.css": css_r1a,
        "mobile.css": css_mobile,
    }
    manifest = {
        "schema": "webactogram.mobile.edition.v1",
        "edition": edition,
        "features": ["graph", "local_store", "exports", "lan_pairing_sync"],
        "exports": ["json", "csv", "svg", "png"],
    }
    if edition == "participant":
        for name, text in files.items():
            match = FORBIDDEN_PARTICIPANT_PATTERN.search(text)
            if match:
                raise RuntimeError("participant mobile asset retained forbidden token in {}: {}".format(name, match.group(0)))
    for name, text in files.items():
        (out_dir / name).write_text(text, encoding="utf-8", newline="\n")
    (out_dir / "edition.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return out_dir


def build_both(root, android_assets_root=None):
    root = Path(root)
    result = {}
    for edition in ("personal", "participant"):
        target = root / edition
        if android_assets_root is not None:
            target = Path(android_assets_root) / edition / "web"
        result[edition] = build_mobile_edition(edition, target)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate separate personal and participant mobile WebView assets.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--edition", choices=["personal", "participant", "both"], default="both")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if args.edition == "both":
        built = build_both(out)
        for name, path in built.items():
            print("{} mobile edition: {}".format(name, path))
    else:
        path = build_mobile_edition(args.edition, out / args.edition)
        print("{} mobile edition: {}".format(args.edition, path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
