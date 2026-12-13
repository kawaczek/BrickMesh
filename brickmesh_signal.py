#!/usr/bin/env python3
"""BrickMesh — historia sygnału (SNR) i wykres słupkowy.

Czysty moduł, bez UI i bez dotykania innych plików. MeshCore eventy
dają tylko SNR (dB) w payload["SNR"] (parse_rx_event w brickmesh_chat.py),
NIE dają RSSI dBm — dlatego historia trzyma SNR, a nie RSSI.

Istniejące self.rssi_history to lista stringów ("Trace ...",
"Stats: RX=..") przycinana do 10 — ten moduł jej NIE rusza i nie
zmienia jej formatu. To osobna, liczbowa historia SNR do wykresu.

Tylko stdlib (time). Bez pygame, bez meshcore, bez I/O.
"""

import time

SIGNAL_HISTORY_LIMIT = 50

# Próg trendu: różnica średnich musi przekroczyć 0.5 dB.
TREND_THRESHOLD_DB = 0.5

# Liczba pomiarów brana do każdej ze średnich przy liczeniu trendu.
TREND_WINDOW = 3


def _is_number(value):
    """True dla int/float (bez bool — bool to nie pomiar SNR)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def record_signal(history, snr, ts=None, source="rx"):
    """Dopisz pomiar SNR do historii i zwróć NOWĄ listę.

    Pomiar to dict {"ts": float, "snr": float, "source": str}.
    ts domyślnie time.time(). Lista jest przycinana do ostatnich
    SIGNAL_HISTORY_LIMIT pomiarów. Wejściowa lista nie jest zmieniana.

    snr=None albo snr nie-liczba (np. string, bool): pomiar jest
    ignorowany, zwracana jest lista bez zmian (ta sama zawartość).
    """
    if not _is_number(snr):
        return list(history)
    if ts is None:
        ts = time.time()
    entry = {"ts": float(ts), "snr": float(snr), "source": source}
    return (list(history) + [entry])[-SIGNAL_HISTORY_LIMIT:]


def signal_stats(history):
    """Statystyki historii SNR.

    Zwraca dict:
        count   — liczba pomiarów
        last    — ostatni SNR (float) albo None
        min     — najmniejszy SNR albo None
        max     — największy SNR albo None
        avg     — średnia SNR albo None (pusta historia)
        trend   — "up" / "down" / "flat": średnia ostatnich 3 pomiarów
                  vs średnia poprzednich 3; próg 0.5 dB; przy
                  mniej niż 6 pomiarach zawsze "flat"
        last_ts — ts ostatniego pomiaru albo None
    """
    if not history:
        return {
            "count": 0,
            "last": None,
            "min": None,
            "max": None,
            "avg": None,
            "trend": "flat",
            "last_ts": None,
        }
    values = [entry["snr"] for entry in history]
    trend = "flat"
    if len(values) >= 2 * TREND_WINDOW:
        recent = values[-TREND_WINDOW:]
        previous = values[-2 * TREND_WINDOW:-TREND_WINDOW]
        diff = sum(recent) / len(recent) - sum(previous) / len(previous)
        if diff > TREND_THRESHOLD_DB:
            trend = "up"
        elif diff < -TREND_THRESHOLD_DB:
            trend = "down"
    return {
        "count": len(values),
        "last": values[-1],
        "min": min(values),
        "max": max(values),
        "avg": sum(values) / len(values),
        "trend": trend,
        "last_ts": history[-1]["ts"],
    }


def chart_bars(history, width=20):
    """Wysokości słupków 0.0-1.0 dla ostatnich `width` pomiarów.

    Normalizacja min..max z branych pomiarów: najniższy SNR -> 0.0,
    najwyższy -> 1.0. Gdy wszystkie równe (min == max), każdy słupek
    to 0.5. Pusta historia -> [].
    """
    entries = list(history)[-width:] if width > 0 else []
    if not entries:
        return []
    values = [entry["snr"] for entry in entries]
    lo, hi = min(values), max(values)
    if lo == hi:
        return [0.5] * len(values)
    span = hi - lo
    return [(value - lo) / span for value in values]


def signal_label(stats):
    """Krótki tekst statusu sygnału, np. "SNR -2.5dB min -8.0 max 4.0 ↑".

    Trend jako strzałka: up -> ↑, down -> ↓, flat -> →.
    Brak danych (count == 0) -> "SNR --".
    """
    if not stats or not stats.get("count"):
        return "SNR --"
    arrow = {"up": "↑", "down": "↓", "flat": "→"}.get(stats.get("trend"), "→")
    return (
        "SNR {last:.1f}dB min {min:.1f} max {max:.1f} {arrow}".format(
            last=stats["last"],
            min=stats["min"],
            max=stats["max"],
            arrow=arrow,
        )
    )
