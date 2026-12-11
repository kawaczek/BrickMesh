#!/usr/bin/env python3
"""BrickMesh — bateria TrimUI Brick (krok 2 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metoda BrickMeshApp):
- _get_battery_pct() -> read_battery_pct() + BatteryMonitor

Logika jest ta sama: pierwszy plik capacity z sysfs, wartość
przycięta do 0–100, przy braku baterii zwracana ostatnia znana
wartość (początkowo None), odczyt cache'owany na 10 s. Ścieżka
sysfs i zegar są wstrzykiwane, żeby dało się testować bez sprzętu.

Przeniesione w kroku 2:
- read_battery_pct() — jednorazowy odczyt % baterii z sysfs
  (None, gdy nie ma baterii albo odczyt się nie powiódł)
- BatteryMonitor — odczyt z cache 10 s (ten sam interwał co stary kod)

Nie ma tu importów pygame ani meshcore.
"""

import glob
import os
import time


def read_battery_pct(base="/sys/class/power_supply"):
    """Read TrimUI Brick battery percentage from sysfs (0-100 or None)."""
    try:
        for p in glob.glob(os.path.join(base, "*/capacity")):
            with open(p, "r", encoding="utf-8") as f:
                val = int(f.read().strip())
                return max(0, min(100, val))
    except Exception:
        pass
    return None


class BatteryMonitor:
    """Battery percentage reader with a 10 s cache (as in the old code)."""

    def __init__(self, reader=None, clock=None, cache_secs=10.0):
        self._reader = reader if reader is not None else read_battery_pct
        self._clock = clock if clock is not None else time.monotonic
        self._cache_secs = cache_secs
        self._pct = None
        # -inf, nie 0.0: pierwszy odczyt ma nastąpić zawsze, nawet gdyby
        # zegar monotoniczny startował od zera (stary kod liczył na to,
        # że monotonic() w chwili startu aplikacji jest już duże).
        self._ts = float("-inf")

    def pct(self):
        """Return cached battery percentage, re-reading at most every cache_secs."""
        now = self._clock()
        if now - self._ts < self._cache_secs:
            return self._pct
        self._ts = now
        val = self._reader()
        if val is not None:
            self._pct = val
        return self._pct
