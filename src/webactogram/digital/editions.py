"""Build-time edition generator for personal and participant bundles.

Editions are separate generated directories, not a runtime toggle. The participant bundle omits personal-only interpretation/screening/research text and stale reference-only research CSS; if any forbidden personal-only token remains, the build fails.
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parent / "web"
FORBIDDEN_PARTICIPANT_PATTERN = re.compile(
    r"research|screening|analysis|hypothes|\blens\b|model\s+a|model\s+b|diagnos|medical|sleep|health|inference",
    re.IGNORECASE,
)

PARTICIPANT_JS_REPLACEMENTS = (
    (
        "LAN/TLS peer transport, mobile editions, Android Usage Access and iOS report-extension adapters, a foreground-launched background service option, and optional personal-only research/screening layers are later milestones.",
        "LAN/TLS peer transport, mobile editions, Android Usage Access and iOS report-extension adapters and a foreground-launched background service option are later milestones.",
    ),
    (
        "WebActogram is not a medical device and does not diagnose, score or validate sleep. Missing browser periods and live sampling gaps are unavailable, not quiet.",
        "WebActogram is a timestamp-only observation record. Missing browser periods and live sampling gaps are unavailable, not quiet.",
    ),
)

PARTICIPANT_HTML_REPLACEMENTS = (
    ('Personal activity record &middot; digital actogram', 'Participant activity record &middot; digital actogram'),
    (
        "<strong>WebActogram digital actogram &middot; personal build.</strong> Timestamp-only local evidence; not a medical device and not a validated sleep assessment. No content is collected.",
        "<strong>WebActogram digital actogram &middot; participant build.</strong> Timestamp-only local evidence. Missing periods and gaps are unavailable, not quiet. No content is collected.",
    ),
)

CSS_STRIP_LINE = re.compile(
    r"research|\blens|hyp-|seq-step|only-badge|concept|screening|analysis|Personal build only",
    re.IGNORECASE,
)


def _strip_research_css(css_text):
    """Remove stale reference-only research/screening rule blocks from participant CSS."""

    lines = []
    in_research_section = False
    for line in css_text.splitlines():
        if "/* Personal build only - downstream lenses." in line:
            in_research_section = True
            continue
        if in_research_section:
            if line.strip().startswith("/* Setup dialog */"):
                in_research_section = False
                lines.append(line)
            continue
        if CSS_STRIP_LINE.search(line):
            continue
        lines.append(line)
    return "\n".join(lines) + "\n"


def _must_replace(text, old, new, filename):
    if old not in text:
        raise RuntimeError("edition build expected source text missing in {}".format(filename))
    return text.replace(old, new)


def build_edition(edition, out_dir, source_dir=None):
    """Generate one self-contained static bundle for ``personal`` or ``participant``."""

    if edition not in ("personal", "participant"):
        raise ValueError("unsupported edition")
    source = Path(source_dir) if source_dir is not None else SOURCE_DIR
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html = (source / "index.html").read_text(encoding="utf-8")
    css_r1a = (source / "r1a.css").read_text(encoding="utf-8")
    css_app = (source / "app.css").read_text(encoding="utf-8")
    js = (source / "app.js").read_text(encoding="utf-8")
    if edition == "participant":
        for old, new in PARTICIPANT_HTML_REPLACEMENTS:
            html = _must_replace(html, old, new, "index.html")
        for old, new in PARTICIPANT_JS_REPLACEMENTS:
            js = _must_replace(js, old, new, "app.js")
        css_r1a = _strip_research_css(css_r1a)
    files = {
        "index.html": html,
        "r1a.css": css_r1a,
        "app.css": css_app,
        "app.js": js,
    }
    manifest = {
        "schema": "webactogram.edition.v1",
        "edition": edition,
        "features": ["graph", "sync", "local_export"],
        "exports": ["json", "csv", "svg", "png"],
    }
    if edition == "participant":
        for name, text in files.items():
            match = FORBIDDEN_PARTICIPANT_PATTERN.search(text)
            if match:
                raise RuntimeError("participant build retained forbidden token in {}: {}".format(name, match.group(0)))
    for name, text in files.items():
        (out_dir / name).write_text(text, encoding="utf-8", newline="\n")
    import json as _json

    (out_dir / "edition.json").write_text(_json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return out_dir


def build_all(out_root, source_dir=None):
    out_root = Path(out_root)
    return {
        "personal": build_edition("personal", out_root / "personal", source_dir=source_dir),
        "participant": build_edition("participant", out_root / "participant", source_dir=source_dir),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate separate personal and participant static edition artifacts (no runtime toggle).")
    parser.add_argument("--out", required=True, help="Output root directory.")
    parser.add_argument("--edition", choices=["personal", "participant", "both"], default="both")
    args = parser.parse_args(argv)
    root = Path(args.out)
    if args.edition == "both":
        built = build_all(root)
        for name, path in built.items():
            print("{} edition: {}".format(name, path))
    else:
        path = build_edition(args.edition, root / args.edition)
        print("{} edition: {}".format(args.edition, path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
