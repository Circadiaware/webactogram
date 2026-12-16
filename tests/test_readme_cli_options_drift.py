"""Regression tests keeping README CLI documentation in sync with argparse (issue #14)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
README_PATH = REPO_ROOT / "README.md"

# Matches argparse's rendered option names in `--help`, including the automatic `--help` on the `-h, --help` line.
HELP_OPTION_RE = re.compile(r"(?m)^\s+(?:-[A-Za-z],\s+)?(--[a-z][a-z0-9_-]*)")
# Matches every long `--option` token written anywhere in README.md (prose, option list and examples).
README_OPTION_RE = re.compile(r"(?<![\w-])--[a-z][a-z0-9_-]*")


def _argparse_options_from_help() -> tuple[str, set[str]]:
    """Run the real module with --help and return its output plus the option strings argparse renders."""
    env = os.environ.copy()
    src_dir = str(REPO_ROOT / "src")
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src_dir + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    result = subprocess.run(
        [sys.executable, "-m", "webactogram.webactogram", "--help"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, f"--help failed with exit code {result.returncode}: {result.stderr}"
    return result.stdout, set(HELP_OPTION_RE.findall(result.stdout))


def _readme_options() -> set[str]:
    """Return every long --option token documented in README.md."""
    return set(README_OPTION_RE.findall(README_PATH.read_text(encoding="utf-8")))


def test_readme_cli_options_match_argparse() -> None:
    """README must document exactly the long options exposed by argparse, so any future drift fails this test."""
    help_text, argparse_options = _argparse_options_from_help()
    readme_options = _readme_options()
    assert argparse_options, f"No options parsed from --help output:\n{help_text}"
    assert readme_options == argparse_options, (
        "README options and argparse options differ; "
        f"missing from README: {sorted(argparse_options - readme_options)}; "
        f"documented but absent from argparse: {sorted(readme_options - argparse_options)}"
    )
