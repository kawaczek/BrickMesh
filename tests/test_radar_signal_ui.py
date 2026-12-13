"""Testy integracji radaru i wykresu SNR z UI/aplikacja.

Tylko czyste funkcje + sprawdzenie podpiecia (bez pygame, bez
sprzetu, bez sieci). Rysowanie na falszywym pygame weryfikuje
osobny smoke test na leszym.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_radar import radar_entries
from brickmesh_signal import chart_bars, record_signal, signal_label, signal_stats

# Gorzow — domyslne centrum mapy w brickmesh.py.
LAT, LON = 52.731, 15.228

# Wezly z eksportu MeshCore Lukasz (2026-12-06).
# Nazwy jak w aplikacji: dname z _format_node_name() — repeatery
# z prefiksem "-", pokoje z "#". Bez prefiksu typ bylby "user".
NODE_COORDS = {
    "Max": (52.741276, 15.221378),
    "-FGW-JNC1-RPT": (52.77078, 15.34449),
    "-FG CHESTER KLIMEK": (52.739895, 15.252549),
    "-BOG-SZYMPAK-RPT": (52.693401, 15.07658),
}


def test_radar_entries_from_real_gorzow_nodes():
    entries = radar_entries(LAT, LON, NODE_COORDS)
    assert len(entries) == 4
    # Najblizszy to Max (ok. 1,2 km), najdalej BOG (ok. 11 km).
    assert entries[0]["name"] == "Max"
    assert 1.0 < entries[0]["dist_km"] < 1.5
    assert entries[-1]["name"] == "-BOG-SZYMPAK-RPT"
    assert 10.0 < entries[-1]["dist_km"] < 12.0
    # FGW-JNC1 jest na ENE od Gorzowa (namiar ok. 60 stopni).
    jnc = [e for e in entries if e["name"] == "-FGW-JNC1-RPT"][0]
    assert 0 < jnc["bearing_deg"] < 90
    assert jnc["compass"] == "ENE"
    assert jnc["type_label"] == "repeater"


def test_radar_entries_empty_and_no_self_pos():
    assert radar_entries(LAT, LON, {}) == []
    assert radar_entries(LAT, LON, None) == []


def test_signal_history_from_rx_snr_sequence():
    hist = []
    for snr in (-8.0, -5.0, -2.0, 0.0, 3.0, 4.0):
        hist = record_signal(hist, snr, ts=1000.0 + len(hist), source="rx")
    stats = signal_stats(hist)
    assert stats["count"] == 6
    assert stats["last"] == 4.0
    assert stats["min"] == -8.0
    assert stats["max"] == 4.0
    assert stats["trend"] == "up"
    assert chart_bars(hist, width=20)[0] == 0.0
    assert chart_bars(hist, width=20)[-1] == 1.0
    assert "4.0dB" in signal_label(stats)


def test_signal_history_ignores_missing_snr():
    hist = record_signal([], -2.0, ts=1.0)
    hist2 = record_signal(hist, None, ts=2.0)
    assert hist2 == hist
    assert signal_stats(hist2)["count"] == 1


def test_beta_update_list_includes_new_modules():
    path = os.path.join(os.path.dirname(__file__), "..", "brickmesh.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    assert "brickmesh_radar.py" in src
    assert "brickmesh_signal.py" in src
    assert "record_signal" in src
    assert "signal_history" in src


def test_ui_imports_radar_and_signal():
    path = os.path.join(os.path.dirname(__file__), "..", "brickmesh_ui.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    assert "from brickmesh_radar import" in src
    assert "from brickmesh_signal import" in src
    assert "radar_entries" in src
    assert "signal_label" in src
    assert "Radar na zywo" in src
    assert "Wykres SNR" in src
