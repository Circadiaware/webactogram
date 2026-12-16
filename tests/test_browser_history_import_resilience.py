"""Regression tests for browser-history import resilience (issues #13 and #18)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from browser_history import browsers as browser_history_browsers
from browser_history import generic as browser_history_generic
import browser_history.utils as browser_history_utils
import pandas as pd
import pytest

from webactogram.webactogram import Actography


TZ = timezone(timedelta(hours=2))


def make_actography(**overrides):
    """Create an Actography instance without needing real CLI arguments."""
    defaults = dict(
        show=False,
        png=False,
        csv=False,
        freq="15T",
        normalize=True,
        daily_blur=0,
        hourly_blur=0,
        landscape=True,
        printer_friendly=False,
        legacy=False,
        start="available",
        end=None,
    )
    defaults.update(overrides)
    return Actography(SimpleNamespace(**defaults))


def make_fake_browser_class(
    browser_name, history_dir, history_paths, histories=(), error=None
):
    """Build a stand-in for a browser_history browser class.

    The real browser_history package reads the user's real browser profiles.
    These synthetic classes let the tests exercise per-browser isolation
    without touching any real profile on the machine.
    """

    class FakeBrowser:
        name = browser_name
        history_file = "History"

        @classmethod
        def is_supported(cls):
            return True

        def __init__(self):
            self.history_dir = Path(history_dir)
            self._history_paths = [Path(path) for path in history_paths]

        def paths(self, profile_file):
            assert profile_file == self.history_file
            return list(self._history_paths)

        def fetch_history(self, history_paths=None):
            if error is not None:
                raise error
            return SimpleNamespace(histories=list(histories))

    return FakeBrowser


def test_one_browser_fetch_failure_does_not_abort_other_browsers(
    tmp_path, monkeypatch, capsys
):
    """A FileNotFoundError for Opera must not prevent valid Edge rows being imported."""
    opera_dir = tmp_path / "Opera Stable"
    opera_dir.mkdir()
    opera_history = opera_dir / "History"
    opera_history.write_bytes(b"placeholder")

    firefox_dir = tmp_path / "Firefox"
    firefox_dir.mkdir()
    firefox_history = firefox_dir / "places.sqlite"
    firefox_history.write_bytes(b"placeholder")

    edge_history = tmp_path / "Edge History"
    edge_history.write_bytes(b"placeholder")

    valid_rows = [
        (datetime(2024, 1, 1, 9, 0, tzinfo=TZ), "https://example.com", "Example"),
        (datetime(2024, 1, 2, 10, 30, tzinfo=TZ), "https://example.org", "Example Org"),
    ]

    browser_classes = [
        make_fake_browser_class(
            "Opera",
            opera_dir,
            [opera_history],
            error=FileNotFoundError(str(opera_history)),
        ),
        make_fake_browser_class(
            "Firefox",
            firefox_dir,
            [firefox_history],
            error=PermissionError("access denied"),
        ),
        make_fake_browser_class("Edge", tmp_path, [edge_history], histories=valid_rows),
    ]
    monkeypatch.setattr(browser_history_utils, "get_browsers", lambda: browser_classes)

    act = make_actography()
    df = act.import_data_ext()

    assert list(df["visit_time"]) == [
        pd.Timestamp("2024-01-01 09:00:00"),
        pd.Timestamp("2024-01-02 10:30:00"),
    ]
    assert act.df is df

    output = capsys.readouterr().out
    assert "Imported: Edge (2 visits)" in output
    assert "Opera: could not read history: FileNotFoundError" in output
    assert "Firefox: could not read history: PermissionError" in output
    detected_line = next(
        line for line in output.splitlines() if line.strip().startswith("Detected:")
    )
    assert "Opera" in detected_line
    assert "Firefox" in detected_line
    assert "Edge" in detected_line


def test_missing_history_file_and_uninstalled_browsers_are_skipped_cleanly(
    tmp_path, monkeypatch, capsys
):
    """The Opera directory can exist while its History file is absent (the #13/#18 crash)."""
    opera_dir = tmp_path / "Opera Stable"
    opera_dir.mkdir()
    missing_opera_history = opera_dir / "History"

    chrome_dir = tmp_path / "Chrome User Data"
    chrome_dir.mkdir()
    firefox_dir = tmp_path / "Firefox (not installed)"

    edge_history = tmp_path / "Edge History"
    edge_history.write_bytes(b"placeholder")
    valid_rows = [
        (datetime(2024, 2, 5, 8, 15, tzinfo=TZ), "https://example.net", "Example Net")
    ]

    browser_classes = [
        make_fake_browser_class("Chrome", chrome_dir, []),
        make_fake_browser_class("Firefox", firefox_dir, []),
        make_fake_browser_class("Opera", opera_dir, [missing_opera_history]),
        make_fake_browser_class("Edge", tmp_path, [edge_history], histories=valid_rows),
    ]
    monkeypatch.setattr(browser_history_utils, "get_browsers", lambda: browser_classes)

    act = make_actography()
    df = act.import_data_ext()

    assert len(df) == 1
    assert df["visit_time"].iloc[0] == pd.Timestamp("2024-02-05 08:15:00")

    output = capsys.readouterr().out
    assert "Imported: Edge (1 visit)" in output
    assert f"Opera: history file not found: {missing_opera_history}" in output
    assert "Firefox: not installed (history directory not found)" in output
    assert f"Chrome: no history file found in {chrome_dir}" in output
    detected_line = next(
        line for line in output.splitlines() if line.strip().startswith("Detected:")
    )
    assert "Opera" in detected_line
    assert "Chrome" in detected_line
    assert "Edge" in detected_line
    assert "Firefox" not in detected_line


def test_no_importable_history_exits_with_actionable_message(
    tmp_path, monkeypatch, capsys
):
    """When no browser yields any history, fail clearly with a non-zero status."""
    opera_dir = tmp_path / "Opera Stable"
    opera_dir.mkdir()
    missing_opera_history = opera_dir / "History"

    broken_history = tmp_path / "broken History"
    broken_history.write_bytes(b"placeholder")

    browser_classes = [
        make_fake_browser_class("Opera", opera_dir, [missing_opera_history]),
        make_fake_browser_class("Firefox", tmp_path / "No Firefox", []),
        make_fake_browser_class(
            "Chrome",
            tmp_path,
            [broken_history],
            error=FileNotFoundError(str(broken_history)),
        ),
        make_fake_browser_class("Edge", tmp_path, [broken_history], histories=[]),
    ]
    monkeypatch.setattr(browser_history_utils, "get_browsers", lambda: browser_classes)

    act = make_actography()
    with pytest.raises(SystemExit) as excinfo:
        act.import_data_ext()

    assert excinfo.value.code == 1
    captured = capsys.readouterr()
    assert "No browser history could be imported" in captured.err
    assert "supported browser" in captured.err
    assert "Opera: history file not found" in captured.out
    assert "Firefox: not installed" in captured.out
    assert "Chrome: could not read history: FileNotFoundError" in captured.out
    assert "Edge: no history entries found" in captured.out
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err


def test_timezone_and_nat_cleanup_keeps_all_valid_rows(tmp_path, monkeypatch):
    """Dropping invalid timestamps must not misalign or discard valid rows."""
    history_file = tmp_path / "History"
    history_file.write_bytes(b"placeholder")
    histories = [
        (datetime(2024, 1, 1, 9, 0, tzinfo=TZ), "https://example.com", "Example"),
        (pd.NaT, "https://invalid.example", "Invalid"),
        (datetime(2024, 1, 3, 18, 45, tzinfo=TZ), "https://example.org", "Example Org"),
    ]

    browser_classes = [
        make_fake_browser_class(
            "Edge", tmp_path, [history_file], histories=histories
        )
    ]
    monkeypatch.setattr(browser_history_utils, "get_browsers", lambda: browser_classes)

    act = make_actography()
    df = act.import_data_ext()

    assert len(df) == 2
    assert list(df["visit_time"]) == [
        pd.Timestamp("2024-01-01 09:00:00"),
        pd.Timestamp("2024-01-03 18:45:00"),
    ]
    assert df["visit_time"].isna().sum() == 0
    assert not isinstance(df["visit_time"].dtype, pd.DatetimeTZDtype)


def test_empty_history_result_raises_clean_exit(tmp_path, monkeypatch, capsys):
    """An existing history file with zero rows is not a successful import."""
    history_file = tmp_path / "History"
    history_file.write_bytes(b"placeholder")
    browser_classes = [
        make_fake_browser_class("Firefox", tmp_path, [history_file], histories=[])
    ]
    monkeypatch.setattr(browser_history_utils, "get_browsers", lambda: browser_classes)

    act = make_actography()
    with pytest.raises(SystemExit) as excinfo:
        act.import_data_ext()

    assert excinfo.value.code == 1
    captured = capsys.readouterr()
    assert "No browser history could be imported" in captured.err
    assert "Firefox: no history entries found" in captured.out


def test_real_browser_history_classes_skip_missing_opera_history(
    tmp_path, monkeypatch, capsys
):
    """Use real browser_history browser classes against an isolated temporary home."""
    # Redirect Path.home and the platform so the real browser_history classes inspect only tmp_path and never the machine's real browser profiles.
    monkeypatch.setattr(
        browser_history_generic.Path,
        "home",
        classmethod(lambda cls: tmp_path),
    )
    monkeypatch.setattr(
        browser_history_utils,
        "get_platform",
        lambda: browser_history_utils.Platform.WINDOWS,
    )

    opera_dir = tmp_path / "AppData/Roaming/Opera Software/Opera Stable"
    opera_dir.mkdir(parents=True)

    edge_history = (
        tmp_path / "AppData/Local/Microsoft/Edge/User Data/Default/History"
    )
    edge_history.parent.mkdir(parents=True)
    conn = sqlite3.connect(edge_history)
    conn.execute(
        "CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT)"
    )
    conn.execute(
        "CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER, visit_duration INTEGER)"
    )
    chromium_epoch_microseconds = (1704106800 + 11644473600) * 1_000_000
    expected_local_time = conn.execute(
        "SELECT datetime(?/1000000-11644473600, 'unixepoch', 'localtime')",
        (chromium_epoch_microseconds,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO urls (id, url, title) VALUES (1, 'https://example.com', 'Example')"
    )
    conn.execute(
        "INSERT INTO visits (id, url, visit_time, visit_duration) VALUES (1, 1, ?, 1000000)",
        (chromium_epoch_microseconds,),
    )
    conn.commit()
    conn.close()

    real_browser_classes = [
        browser_history_browsers.Opera,
        browser_history_browsers.Firefox,
        browser_history_browsers.Chrome,
        browser_history_browsers.Chromium,
        browser_history_browsers.Edge,
    ]
    monkeypatch.setattr(
        browser_history_utils, "get_browsers", lambda: real_browser_classes
    )

    act = make_actography()
    df = act.import_data_ext()

    assert list(df["visit_time"]) == [pd.Timestamp(expected_local_time)]
    output = capsys.readouterr().out
    assert "Imported: Edge (1 visit)" in output
    assert "Opera: history file not found:" in output
    assert "Firefox: not installed (history directory not found)" in output
    assert "Chrome: not installed (history directory not found)" in output
    assert "Chromium: not installed (history directory not found)" in output


def test_legacy_importer_still_imports_chrome_history(tmp_path, monkeypatch):
    """The --legacy importer keeps working with its SQLite history path."""
    monkeypatch.chdir(tmp_path)
    history_db = tmp_path / "History"
    conn = sqlite3.connect(history_db)
    conn.execute("CREATE TABLE urls (last_visit_time INTEGER)")
    chromium_epoch_microseconds = (1704106800 + 11644473600) * 1_000_000
    expected_local_time = conn.execute(
        "SELECT datetime(?/1000000-11644473600, 'unixepoch', 'localtime')",
        (chromium_epoch_microseconds,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO urls (last_visit_time) VALUES (?)",
        (chromium_epoch_microseconds,),
    )
    conn.execute("INSERT INTO urls (last_visit_time) VALUES (NULL)")
    conn.commit()
    conn.close()

    def fake_lookup(self):
        self.history_loc_dict = {"chrome": [str(history_db)]}

    monkeypatch.setattr(Actography.ImportData, "lookup_history_filepaths", fake_lookup)

    act = make_actography(legacy=True)
    act.ImportData(act)

    assert list(act.df["visit_time"]) == [pd.Timestamp(expected_local_time)]
    assert not (tmp_path / "temp_history").exists()
