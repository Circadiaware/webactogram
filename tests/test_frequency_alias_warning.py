"""Regression tests for issue #16: deprecated pandas frequency aliases."""

import os
import subprocess
import sys
import warnings
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from webactogram import webactogram as wa


def _make_args(freq):
    """Build the argument namespace consumed by Actography.__init__."""
    return SimpleNamespace(
        show=False,
        png=False,
        csv=False,
        freq=freq,
        normalize=False,
        daily_blur=False,
        hourly_blur=False,
        landscape=True,
        printer_friendly=False,
        legacy=False,
        start='available',
        end=None,
    )


def _synthetic_visits():
    """Create a small multi-day visit history so binning spans several days."""
    return pd.DataFrame(
        {
            'visit_time': pd.to_datetime(
                [
                    '2024-01-01 12:07:00',
                    '2024-01-01 12:20:00',
                    '2024-01-02 03:45:00',
                    '2024-01-03 12:00:00',
                ]
            )
        }
    )


def _run_process_data(freq):
    """Run the full processing path, turning any FutureWarning into an error."""
    args = _make_args(freq)
    with warnings.catch_warnings():
        warnings.filterwarnings('error', category=FutureWarning)
        act = wa.Actography(args)
        act.df = _synthetic_visits()
        wa.Actography.ProcessData(act)
    return act


@pytest.mark.parametrize(
    ('legacy', 'expected'),
    [
        ('15T', '15min'),
        ('15min', '15min'),
        ('1H', '1h'),
        ('1h', '1h'),
        ('D', 'D'),
        ('30S', '30s'),
        ('500L', '500ms'),
        ('MS', 'MS'),
    ],
)
def test_normalize_freq_translates_legacy_aliases(legacy, expected):
    assert wa.normalize_freq(legacy) == expected


def test_aggregation_accepts_modern_and_legacy_frequency_without_warnings():
    modern = _run_process_data('15min')
    legacy = _run_process_data('15T')

    assert modern.freq == '15min'
    assert legacy.freq == '15min'
    assert modern.freq_no == 96
    assert legacy.freq_no == 96
    assert len(modern.binned_df) == 288
    assert len(legacy.binned_df) == len(modern.binned_df)


def test_cli_default_frequency_is_non_deprecated(monkeypatch):
    captured = {}

    class FakeActography:
        def __init__(self, args):
            captured['freq'] = args.freq

        def __call__(self):
            return None

    monkeypatch.setattr(wa, 'Actography', FakeActography)
    assert wa.main([]) == 0
    assert captured['freq'] == '15min'


def test_cli_help_smoke_runs_without_future_warnings():
    src_dir = Path(__file__).resolve().parents[1] / 'src'
    env = os.environ.copy()
    env['PYTHONPATH'] = str(src_dir) + os.pathsep + env.get('PYTHONPATH', '')

    result = subprocess.run(
        [sys.executable, '-W', 'error::FutureWarning', str(src_dir / 'webactogram' / 'webactogram.py'), '--help'],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert 'usage:' in result.stdout.lower()
    assert '--freq' in result.stdout
    assert '15min' in result.stdout
