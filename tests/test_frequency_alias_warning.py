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


def _pandas_recognizes_offset(freq):
    """Return whether the installed pandas version recognizes this frequency alias.

    Calendar aliases such as ME, QE and YE were only added in newer pandas releases, so tests for them must skip on older supported versions in the declared pandas>=1.3.4 range instead of failing as invalid syntax.
    """
    try:
        pd.tseries.frequencies.to_offset(freq)
    except (TypeError, ValueError):
        return False
    return True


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


@pytest.mark.parametrize(
    ('legacy', 'expected'),
    [
        ('1.5T', '1.5min'),
        ('.5T', '.5min'),
        ('0.5H', '0.5h'),
        ('1H30T', '1h30min'),
        ('1h30T', '1h30min'),
        ('1.5H30T', '1.5h30min'),
        ('1H30T15S', '1h30min15s'),
        ('1H30min', '1h30min'),
        ('1H 30T', '1h 30min'),
        ('1H30T500L', '1h30min500ms'),
        ('1.5S', '1.5s'),
        ('1.5L', '1.5ms'),
        ('1.5U', '1.5us'),
        ('1.5D', '1.5D'),
        ('1h30min', '1h30min'),
        ('1.5h30min', '1.5h30min'),
        ('W-SUN', 'W-SUN'),
        ('BMS', 'BMS'),
    ],
)
def test_normalize_freq_rewrites_every_legacy_component(legacy, expected):
    """Compound and decimal aliases must have every legacy token rewritten, while modern and anchored aliases stay untouched."""
    assert wa.normalize_freq(legacy) == expected


@pytest.mark.parametrize(
    ('legacy', 'modern', 'expected_interval'),
    [
        ('1.5T', '1.5min', pd.Timedelta(minutes=1, seconds=30)),
        ('.5T', '.5min', pd.Timedelta(seconds=30)),
        ('0.5H', '0.5h', pd.Timedelta(minutes=30)),
        ('1H30T', '1h30min', pd.Timedelta(minutes=90)),
        ('1h30T', '1h30min', pd.Timedelta(minutes=90)),
        ('1.5H30T', '1.5h30min', pd.Timedelta(minutes=120)),
        ('1H30T15S', '1h30min15s', pd.Timedelta(minutes=90, seconds=15)),
        ('1H 30T', '1h 30min', pd.Timedelta(minutes=90)),
        ('1H30T500L', '1h30min500ms', pd.Timedelta(minutes=90, milliseconds=500)),
        ('1.5S', '1.5s', pd.Timedelta(seconds=1.5)),
        ('1.5L', '1.5ms', pd.Timedelta(milliseconds=1.5)),
        ('1.5U', '1.5us', pd.Timedelta(microseconds=1.5)),
        ('500L', '500ms', pd.Timedelta(milliseconds=500)),
    ],
)
def test_normalized_legacy_aliases_match_pandas_modern_equivalents(legacy, modern, expected_interval):
    """Every normalized alias must be accepted by pandas and resolve to the same fixed interval as its modern spelling."""
    normalized = wa.normalize_freq(legacy)
    assert normalized == modern
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        legacy_interval = pd.Timedelta(pd.tseries.frequencies.to_offset(normalized))
        modern_interval = pd.Timedelta(pd.tseries.frequencies.to_offset(modern))
    assert legacy_interval == expected_interval
    assert modern_interval == expected_interval


@pytest.mark.parametrize(
    ('legacy', 'modern', 'expected_freq', 'expected_bins'),
    [
        ('1H30T', '1h30min', '1h30min', 16),
        ('1.5H', '1.5h', '1.5h', 16),
        ('1.5T', '1.5min', '1.5min', 960),
    ],
)
def test_process_data_accepts_legacy_compound_and_decimal_aliases_without_warnings(
    legacy, modern, expected_freq, expected_bins
):
    """The full processing path must handle compound/decimal legacy aliases exactly like their modern equivalents."""
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        legacy_act = _run_process_data(legacy)
        modern_act = _run_process_data(modern)

    assert legacy_act.freq == expected_freq
    assert modern_act.freq == expected_freq
    assert legacy_act.freq_no == expected_bins
    assert modern_act.freq_no == expected_bins
    assert len(legacy_act.binned_df) == len(modern_act.binned_df)
    assert legacy_act.act['z'].shape == modern_act.act['z'].shape


@pytest.mark.parametrize(
    ('freq', 'expected_bins'),
    [
        ('15min', 96),
        ('15T', 96),
        ('30min', 48),
        ('0.5h', 48),
        ('1h', 24),
        ('90min', 16),
        ('1.5h', 16),
        ('1h30min', 16),
        ('1H30T', 16),
        ('1.5H', 16),
        ('1.5T', 960),
        ('D', 1),
        ('24h', 1),
    ],
)
def test_actography_builds_matching_daily_bin_grid(freq, expected_bins):
    """Accepted fixed frequencies must produce a whole number of bins per day and matching plotting arrays."""
    act = wa.Actography(_make_args(freq))

    assert act.freq_no == expected_bins
    assert len(act.h1) == expected_bins
    assert len(act.h2) == 2 * expected_bins
    assert len(act.h1) * 2 == len(act.h2)


def _assert_non_fixed_calendar_rejection(freq):
    """Assert that Actography rejects a non-fixed calendar alias with the actionable non-fixed message."""
    with pytest.raises(ValueError) as exc_info:
        wa.Actography(_make_args(freq))

    message = str(exc_info.value)
    assert f"Unsupported --freq value {freq!r}" in message
    assert 'non-fixed calendar alias' in message
    assert 'fixed frequency' in message
    assert 'divides 24 hours evenly' in message


# These calendar aliases exist across the declared pandas>=1.3.4 range, so they are always exercised.
@pytest.mark.parametrize('freq', ['MS', 'QS', 'YS', 'W', '2W', 'B', '1B', 'BMS'])
def test_non_fixed_calendar_aliases_raise_clear_error(freq):
    """Calendar aliases with variable-length intervals must be rejected with an actionable error, not a pandas conversion crash."""
    _assert_non_fixed_calendar_rejection(freq)


@pytest.mark.parametrize('freq', ['ME', 'QE', 'YE'])
def test_newer_pandas_calendar_aliases_are_rejected_when_supported(freq):
    """ME, QE and YE were added in newer pandas releases; verify their rejection when available without breaking older supported pandas versions."""
    if not _pandas_recognizes_offset(freq):
        pytest.skip(f"{freq} is not recognized by pandas {pd.__version__}")
    _assert_non_fixed_calendar_rejection(freq)


@pytest.mark.parametrize(
    ('freq', 'expected_bin_count'),
    [
        ('50min', '28.8'),
        ('7h', '3.42857'),
        ('1h10min', '20.5714'),
        ('2D', '0.5'),
        ('7D', '0.142857'),
    ],
)
def test_non_divisible_frequencies_raise_clear_error(freq, expected_bin_count):
    """Frequencies that do not tile a 24-hour day evenly must fail at construction before reshaping."""
    with pytest.raises(ValueError) as exc_info:
        wa.Actography(_make_args(freq))

    message = str(exc_info.value)
    assert f"Unsupported --freq value {freq!r}" in message
    assert 'a 24-hour day is not a whole multiple' in message
    assert f"{expected_bin_count} bins per day" in message
    assert 'divides 24 hours evenly' in message


def test_legacy_non_divisible_frequency_error_mentions_normalized_alias():
    with pytest.raises(ValueError) as exc_info:
        wa.Actography(_make_args('50T'))

    message = str(exc_info.value)
    assert "Unsupported --freq value '50T'" in message
    assert "'50min'" in message
    assert '28.8 bins per day' in message


@pytest.mark.parametrize('freq', ['0h', '0min'])
def test_zero_length_frequency_is_rejected(freq):
    with pytest.raises(ValueError) as exc_info:
        wa.Actography(_make_args(freq))

    message = str(exc_info.value)
    assert f"Unsupported --freq value {freq!r}" in message
    assert 'positive' in message


def test_invalid_frequency_syntax_raises_clear_error():
    with pytest.raises(ValueError) as exc_info:
        wa.Actography(_make_args('not-a-frequency'))

    message = str(exc_info.value)
    assert "Invalid --freq value 'not-a-frequency'" in message


def _fail_if_actography_runs(act):
    raise AssertionError('invalid frequency must fail before data is imported or plotted')


@pytest.mark.parametrize(
    ('freq', 'expected_fragments'),
    [
        (
            'MS',
            [
                "Unsupported --freq value 'MS'",
                'non-fixed calendar alias',
                'fixed frequency',
                'divides 24 hours evenly',
            ],
        ),
        (
            '50min',
            [
                "Unsupported --freq value '50min'",
                'a 24-hour day is not a whole multiple',
                '28.8 bins per day',
                'divides 24 hours evenly',
            ],
        ),
        (
            '50T',
            [
                "Unsupported --freq value '50T'",
                "'50min'",
                '28.8 bins per day',
            ],
        ),
        (
            'not-a-frequency',
            [
                "Invalid --freq value 'not-a-frequency'",
                'Invalid frequency',
            ],
        ),
    ],
)
def test_cli_rejects_invalid_or_unusable_frequency_with_exit_code_2(
    freq, expected_fragments, capsys, monkeypatch
):
    """CLI frequency errors must exit with argparse's status 2 and a readable message before import."""
    monkeypatch.setattr(wa.Actography, '__call__', _fail_if_actography_runs)
    with pytest.raises(SystemExit) as exc_info:
        wa.main(['--freq', freq])

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    for fragment in expected_fragments:
        assert fragment in captured.err


def test_cli_accepts_legacy_compound_frequency(capsys, monkeypatch):
    """Valid legacy compound aliases must still construct the same daily grid through the CLI."""
    monkeypatch.setattr(wa.Actography, '__call__', lambda act: None)
    assert wa.main(['--freq', '1H30T']) == 0
    assert capsys.readouterr().err == ''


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
