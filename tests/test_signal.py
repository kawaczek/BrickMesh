"""Testy jednostkowe dla brickmesh_signal.py.

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez radia.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_signal.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_signal import (
    SIGNAL_HISTORY_LIMIT,
    chart_bars,
    record_signal,
    signal_label,
    signal_stats,
)


def _history(values, ts0=1000.0):
    """Historia z kolejnych pomiarów, ts rosnące od ts0."""
    history = []
    for i, value in enumerate(values):
        history = record_signal(history, value, ts=ts0 + i)
    return history


# --- record_signal ---


def test_record_appends_entry_with_ts_and_source():
    history = record_signal([], -2.5, ts=1234.5, source="rx")
    assert len(history) == 1
    assert history[0] == {"ts": 1234.5, "snr": -2.5, "source": "rx"}


def test_record_default_ts_and_source():
    history = record_signal([], 1.0)
    assert len(history) == 1
    assert history[0]["snr"] == 1.0
    assert history[0]["source"] == "rx"
    assert isinstance(history[0]["ts"], float)
    assert history[0]["ts"] > 0


def test_record_returns_new_list_and_keeps_input():
    history = _history([1.0, 2.0])
    new = record_signal(history, 3.0, ts=2000.0)
    assert len(new) == 3
    assert len(history) == 2  # wejściowa lista nietknięta
    assert new is not history


def test_record_limit_keeps_last_50():
    assert SIGNAL_HISTORY_LIMIT == 50
    history = []
    for i in range(60):
        history = record_signal(history, float(i), ts=1000.0 + i)
    assert len(history) == 50
    # Zostało ostatnich 50 pomiarów: wartości 10..59.
    assert history[0]["snr"] == 10.0
    assert history[-1]["snr"] == 59.0


def test_record_ignores_none():
    history = _history([1.0, 2.0])
    result = record_signal(history, None, ts=2000.0)
    assert result == history
    assert len(result) == 2


def test_record_ignores_non_number():
    history = _history([1.0])
    for bad in ("-3.5", True, [1.0], {"snr": 1.0}):
        assert record_signal(history, bad, ts=2000.0) == history


def test_record_accepts_int_snr():
    history = record_signal([], -3, ts=1000.0)
    assert history[0]["snr"] == -3.0
    assert isinstance(history[0]["snr"], float)


# --- signal_stats ---


def test_stats_empty():
    stats = signal_stats([])
    assert stats == {
        "count": 0,
        "last": None,
        "min": None,
        "max": None,
        "avg": None,
        "trend": "flat",
        "last_ts": None,
    }


def test_stats_min_max_avg_last():
    history = _history([-8.0, -2.0, 4.0, 0.0])
    stats = signal_stats(history)
    assert stats["count"] == 4
    assert stats["last"] == 0.0
    assert stats["min"] == -8.0
    assert stats["max"] == 4.0
    assert stats["avg"] == (-8.0 - 2.0 + 4.0 + 0.0) / 4
    assert stats["last_ts"] == 1003.0


def test_stats_single_value():
    stats = signal_stats(_history([5.0]))
    assert stats["count"] == 1
    assert stats["last"] == 5.0
    assert stats["min"] == 5.0
    assert stats["max"] == 5.0
    assert stats["avg"] == 5.0
    assert stats["trend"] == "flat"


def test_trend_up():
    # Poprzednie 3: 0,0,0 (śr. 0); ostatnie 3: 2,2,2 (śr. 2) -> up.
    stats = signal_stats(_history([0.0, 0.0, 0.0, 2.0, 2.0, 2.0]))
    assert stats["trend"] == "up"


def test_trend_down():
    # Poprzednie 3: 2,2,2 (śr. 2); ostatnie 3: 0,0,0 (śr. 0) -> down.
    stats = signal_stats(_history([2.0, 2.0, 2.0, 0.0, 0.0, 0.0]))
    assert stats["trend"] == "down"


def test_trend_flat_small_change():
    # Różnica średnich 0.4 dB < próg 0.5 -> flat.
    stats = signal_stats(_history([0.0, 0.0, 0.0, 0.4, 0.4, 0.4]))
    assert stats["trend"] == "flat"


def test_trend_flat_below_threshold_boundary():
    # Różnica dokładnie 0.5 dB to jeszcze nie trend (próg: > 0.5).
    stats = signal_stats(_history([0.0, 0.0, 0.0, 0.5, 0.5, 0.5]))
    assert stats["trend"] == "flat"


def test_trend_flat_under_six_measurements():
    for values in ([1.0], [1.0, 5.0], [0.0, 0.0, 0.0, 5.0, 5.0]):
        assert signal_stats(_history(values))["trend"] == "flat"


# --- chart_bars ---


def test_chart_bars_normalization():
    bars = chart_bars(_history([-8.0, -2.0, 4.0]))
    assert bars == [0.0, 0.5, 1.0]


def test_chart_bars_range_0_to_1():
    bars = chart_bars(_history([-5.0, -1.0, 0.0, 3.0, 9.0]))
    assert len(bars) == 5
    assert min(bars) == 0.0
    assert max(bars) == 1.0
    assert all(0.0 <= bar <= 1.0 for bar in bars)


def test_chart_bars_equal_values_are_half():
    bars = chart_bars(_history([2.0, 2.0, 2.0]))
    assert bars == [0.5, 0.5, 0.5]


def test_chart_bars_empty():
    assert chart_bars([]) == []


def test_chart_bars_width_takes_last():
    history = _history([0.0, 1.0, 2.0, 3.0, 4.0])
    bars = chart_bars(history, width=2)
    assert len(bars) == 2
    # Ostatnie dwa pomiary 3.0 i 4.0 -> 0.0 i 1.0.
    assert bars == [0.0, 1.0]


def test_chart_bars_width_larger_than_history():
    bars = chart_bars(_history([0.0, 10.0]), width=20)
    assert bars == [0.0, 1.0]


# --- signal_label ---


def test_label_no_data():
    assert signal_label(signal_stats([])) == "SNR --"
    assert signal_label({"count": 0}) == "SNR --"


def test_label_with_data_up():
    label = signal_label(signal_stats(_history([0.0, 0.0, 0.0, 2.0, 2.0, 2.0])))
    assert label == "SNR 2.0dB min 0.0 max 2.0 ↑"


def test_label_with_data_down():
    label = signal_label(signal_stats(_history([2.0, 2.0, 2.0, 0.0, 0.0, 0.0])))
    assert label == "SNR 0.0dB min 0.0 max 2.0 ↓"


def test_label_with_data_flat():
    label = signal_label(signal_stats(_history([-8.0, -2.5, 4.0])))
    assert label == "SNR 4.0dB min -8.0 max 4.0 →"
