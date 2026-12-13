"""Testy jednostkowe dla brickmesh_battery.py (krok 2 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Odczyt sysfs jest testowany na katalogach tymczasowych (tempfile)
udających /sys/class/power_supply, nigdy na prawdziwym sysfs.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_battery.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_battery import BatteryMonitor, read_battery_pct


def _fake_power_supply(tmp, value):
    base = os.path.join(tmp, "power_supply")
    bat = os.path.join(base, "BAT0")
    os.makedirs(bat, exist_ok=True)
    with open(os.path.join(bat, "capacity"), "w", encoding="utf-8") as f:
        f.write(value)
    return base


def test_read_battery_pct_ok():
    with tempfile.TemporaryDirectory() as tmp:
        base = _fake_power_supply(tmp, "73\n")
        assert read_battery_pct(base) == 73


def test_read_battery_pct_clamps():
    with tempfile.TemporaryDirectory() as tmp:
        assert read_battery_pct(_fake_power_supply(tmp, "150\n")) == 100
    with tempfile.TemporaryDirectory() as tmp:
        assert read_battery_pct(_fake_power_supply(tmp, "-5\n")) == 0


def test_read_battery_pct_missing():
    with tempfile.TemporaryDirectory() as tmp:
        assert read_battery_pct(os.path.join(tmp, "nothing")) is None


def test_read_battery_pct_garbage():
    with tempfile.TemporaryDirectory() as tmp:
        base = _fake_power_supply(tmp, "abc\n")
        assert read_battery_pct(base) is None


def test_monitor_caches_for_10s():
    now = [1000.0]
    values = [42, 99]
    m = BatteryMonitor(reader=lambda: values.pop(0), clock=lambda: now[0])
    assert m.pct() == 42
    now[0] = 1005.0
    assert m.pct() == 42  # w cache, reader nie wołany
    now[0] = 1010.5
    assert m.pct() == 99  # po 10 s odczyt od nowa


def test_monitor_keeps_last_on_failed_read():
    now = [0.0]
    values = [55, None]
    m = BatteryMonitor(reader=lambda: values.pop(0), clock=lambda: now[0])
    assert m.pct() == 55
    now[0] = 20.0
    assert m.pct() == 55  # nieudany odczyt nie zeruje ostatniej wartości


def test_monitor_initial_is_none():
    m = BatteryMonitor(reader=lambda: None, clock=lambda: 0.0)
    assert m.pct() is None
