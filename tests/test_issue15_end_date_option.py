"""Regression tests for issue #15: the --end option must bound the actogram."""

import argparse
from datetime import date, datetime, time, timedelta

import pandas as pd
import pytest

import webactogram.webactogram as wa


def make_args(start="2024-01-01", end="2024-01-05", freq="15T"):
    """Build the same argument namespace that the CLI parser produces."""
    return argparse.Namespace(
        freq=freq,
        start=start,
        end=end,
        hourly_blur=False,
        daily_blur=False,
        normalize=True,
        png=False,
        csv=False,
        show=False,
        printer_friendly=False,
        landscape=True,
        legacy=False,
    )


def make_synthetic_visits():
    """Visits before and inside the requested 2024-01-01..2024-01-05 range."""
    return pd.DataFrame(
        {
            "visit_time": pd.to_datetime(
                [
                    "2023-12-31 12:00:00",  # before --start
                    "2024-01-02 10:00:00",  # inside
                    "2024-01-05 23:50:00",  # inside, near end of requested day
                ]
            )
        }
    )


def test_end_date_limits_plotted_days_inclusively():
    """--end YYYY-MM-DD keeps that whole day and excludes later days."""
    act = wa.Actography(make_args(start="2024-01-01", end="2024-01-05"))
    assert act.end == datetime(2024, 1, 5, 23, 59, 59, 999999)
    assert act.end.tzinfo is None

    act.df = make_synthetic_visits()
    # Work around the unrelated pandas 3 removal of the "T" alias (issue #16) so this test exercises --end behavior.
    act.freq = "15min"
    wa.Actography.ProcessData(act)
    wa.Actography.PlotData(act)

    plotted_dates = list(act.act["x"])
    assert plotted_dates[0] == date(2024, 1, 1)
    assert plotted_dates[-1] == date(2024, 1, 5)
    assert date(2024, 1, 6) not in plotted_dates
    assert date(2024, 1, 7) not in plotted_dates

    # The returned data must also be clipped, not only the plotted x axis.
    assert act.binned_df.index.min().date() == date(2024, 1, 1)
    assert act.binned_df.index.max().date() == date(2024, 1, 5)
    assert act.binned_df.loc["2024-01-05", "z"].sum() == 1


@pytest.mark.parametrize(
    ("start", "end", "freq", "last_visit", "expected_last_day"),
    [
        ("2024-01-01", "2024-01-05", "15min", "2024-01-05 00:00:00", date(2024, 1, 5)),
        ("2024-01-01", "2024-01-05", "15min", "2024-01-03 12:00:00", date(2024, 1, 3)),
        ("2024-01-05", "2024-01-05", "15min", "2024-01-05 23:50:00", date(2024, 1, 5)),
        ("2024-01-01", "2024-01-05", "D", "2024-01-05 23:50:00", date(2024, 1, 5)),
    ],
)
def test_preallocation_covers_last_visit_day(start, end, freq, last_visit, expected_last_day):
    """Data preparation must cover the whole final visit day for any fixed grid and range boundary."""
    act = wa.Actography(make_args(start=start, end=end, freq=freq))
    act.df = pd.DataFrame(
        {
            "visit_time": pd.to_datetime(
                [
                    "2024-01-02 10:00:00",
                    last_visit,
                ]
            )
        }
    )
    wa.Actography.ProcessData(act)
    wa.Actography.PlotData(act)

    plotted_dates = list(act.act["x"])
    assert plotted_dates[-1] == expected_last_day
    assert act.binned_df.index.max().date() == expected_last_day
    assert act.binned_df.loc[expected_last_day.isoformat(), "z"].sum() == 1


def test_end_date_defaults_to_yesterday_end_of_day(monkeypatch):
    """Omitting --end preserves the historical default of yesterday 23:59:59.999999."""
    fixed_now = datetime(2026, 12, 15, 10, 30, 0)

    class FixedDateTime(datetime):
        @classmethod
        def today(cls):
            return fixed_now

    monkeypatch.setattr(wa, "dt", FixedDateTime)
    act = wa.Actography(make_args(start="2021-08-01", end=None))

    assert act.end == datetime.combine(fixed_now.date() - timedelta(days=1), time.max)
    assert act.end.tzinfo is None


def fail_if_called(act):
    raise AssertionError("invalid --end must fail before data is loaded or plotted")


@pytest.mark.parametrize(
    "bad_end",
    [
        "2024/01/05",
        "2024-01-05T12:00",
        "2024-01-05T12:00:00+02:00",
    ],
)
def test_malformed_end_exits_with_readable_message(bad_end, capsys, monkeypatch):
    """--end must be exactly YYYY-MM-DD; malformed and datetime forms exit with code 2."""
    monkeypatch.setattr(wa.Actography, "__call__", fail_if_called)
    with pytest.raises(SystemExit) as exc_info:
        wa.main(["--end", bad_end])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "--end must be an ISO date (YYYY-MM-DD)" in captured.err
    assert repr(bad_end) in captured.err


def test_end_before_start_exits_with_readable_message(capsys, monkeypatch):
    """An inverted date range is rejected before data is loaded or plotted."""
    monkeypatch.setattr(wa.Actography, "__call__", fail_if_called)
    with pytest.raises(SystemExit) as exc_info:
        wa.main(["--start", "2024-01-10", "--end", "2024-01-05"])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "--end" in captured.err
    assert "--start" in captured.err
    assert "earlier" in captured.err
    assert "2024-01-10" in captured.err
    assert "2024-01-05" in captured.err
