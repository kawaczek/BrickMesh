"""Testy jednostkowe dla brickmesh_radar.py.

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez radia.
Namiary sprawdzane na znanych kierunkach z Gorzowa, z tolerancja
+/-2 deg (wzor na namiar jest VERBATIM z draw_tab_nodes
w brickmesh_ui.py).
Uruchomienie (recznie, jak pozostale testy):
    python3 -m pytest tests/test_radar.py
albo prostym runnerem wolajacym funkcje test_*.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_radar import (
    bearing_deg,
    compass_point,
    radar_entries,
    radar_summary,
    type_label,
)

# Gorzow Wielkopolski — domyslne centrum mapy w brickmesh.py.
# (W module radaru ta pozycja NIE jest zahardkodowana — testy ja podaja.)
LAT, LON = 52.731, 15.228


def _close(a, b, tol=2.0):
    assert abs(a - b) <= tol, f"{a} != {b} (tol {tol})"


# --- bearing_deg -----------------------------------------------------------

def test_bearing_north():
    # Wyzsza lat, ten sam lon -> 0 deg (N).
    _close(bearing_deg(LAT, LON, LAT + 0.1, LON), 0.0)


def test_bearing_east():
    # Wyzszy lon, ta sama lat -> 90 deg (E).
    _close(bearing_deg(LAT, LON, LAT, LON + 0.1), 90.0)


def test_bearing_south():
    # Nizsza lat, ten sam lon -> 180 deg (S).
    _close(bearing_deg(LAT, LON, LAT - 0.1, LON), 180.0)


def test_bearing_west():
    # Nizszy lon, ta sama lat -> 270 deg (W).
    _close(bearing_deg(LAT, LON, LAT, LON - 0.1), 270.0)


def test_bearing_diagonals():
    # NE / SE / SW / NW — okolice 45 / 135 / 225 / 315 deg.
    # Na szerokosci Gorzowa 0.1 deg lon to tylko ~6.7 km (cos 52.7 deg),
    # wiec rowny dystans w obu osiach wymaga dlon = dlat / cos(lat).
    import math
    dlon = 0.1 / math.cos(math.radians(LAT))
    _close(bearing_deg(LAT, LON, LAT + 0.1, LON + dlon), 45.0)
    _close(bearing_deg(LAT, LON, LAT - 0.1, LON + dlon), 135.0)
    _close(bearing_deg(LAT, LON, LAT - 0.1, LON - dlon), 225.0)
    _close(bearing_deg(LAT, LON, LAT + 0.1, LON - dlon), 315.0)


def test_bearing_same_point_is_zero():
    assert bearing_deg(LAT, LON, LAT, LON) == 0.0


def test_bearing_range_0_360():
    for lat2, lon2 in ((LAT + 0.5, LON), (LAT, LON - 0.5),
                       (LAT - 0.5, LON + 0.5), (LAT + 0.5, LON - 0.5)):
        b = bearing_deg(LAT, LON, lat2, lon2)
        assert 0.0 <= b < 360.0


# --- compass_point ---------------------------------------------------------

def test_compass_point_cardinal():
    assert compass_point(0) == "N"
    assert compass_point(90) == "E"
    assert compass_point(180) == "S"
    assert compass_point(270) == "W"
    assert compass_point(45) == "NE"
    assert compass_point(135) == "SE"
    assert compass_point(225) == "SW"
    assert compass_point(315) == "NW"


def test_compass_point_boundaries():
    # Granice co 22.5 deg; N dla 348.75-11.25.
    assert compass_point(0) == "N"
    assert compass_point(11) == "N"
    assert compass_point(11.25) == "NNE"
    assert compass_point(12) == "NNE"
    assert compass_point(348) == "NNW"
    assert compass_point(348.75) == "N"
    assert compass_point(349) == "N"
    assert compass_point(359) == "N"


def test_compass_point_all_sixteen():
    # Srodki przedzialow co 22.5 deg pokrywaja wszystkie 16 wiatrow.
    assert [compass_point(22.5 * i) for i in range(16)] == [
        "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
    ]
    assert compass_point(33.75) == "NE"
    assert compass_point(337.5) == "NNW"


def test_compass_point_normalizes():
    assert compass_point(360) == "N"
    assert compass_point(720 + 90) == "E"
    assert compass_point(-10) == "N"    # -10 deg = 350 deg, sektor N
    assert compass_point(-20) == "NNW"  # -20 deg = 340 deg, sektor NNW


# --- type_label ------------------------------------------------------------

def test_type_label_known():
    assert type_label(1) == "user"
    assert type_label(2) == "repeater"
    assert type_label(3) == "room"
    assert type_label(4) == "sensor"


def test_type_label_unknown():
    assert type_label(0) == "unknown"
    assert type_label(5) == "unknown"
    assert type_label(99) == "unknown"
    assert type_label(None) == "unknown"
    assert type_label("xyz") == "unknown"


# --- radar_entries ---------------------------------------------------------

def test_radar_entries_sorted_by_distance():
    coords = {
        "Daleki": (LAT + 0.2, LON),    # ~22 km na polnoc
        "Bliski": (LAT + 0.01, LON),   # ~1.1 km na polnoc
        "Sredni": (LAT + 0.1, LON),    # ~11 km na polnoc
    }
    entries = radar_entries(LAT, LON, coords)
    assert [e["name"] for e in entries] == ["Bliski", "Sredni", "Daleki"]
    assert entries[0]["dist_km"] < entries[1]["dist_km"] < entries[2]["dist_km"]


def test_radar_entries_fields():
    entries = radar_entries(LAT, LON, {"Polnoc": (LAT + 0.1, LON)})
    assert len(entries) == 1
    e = entries[0]
    assert e["name"] == "Polnoc"
    assert e["type"] == 1
    assert e["type_label"] == "user"
    _close(e["bearing_deg"], 0.0)
    assert e["compass"] == "N"
    # 0.1 deg lat ~ 11.1 km.
    assert 11.0 < e["dist_km"] < 11.3


def test_radar_entries_skips_nodes_without_coords():
    coords = {
        "ZGPS": (LAT + 0.1, LON),
        "BezGPS": None,
        "ZleGPS": "brak",
        "PusteGPS": (),
    }
    entries = radar_entries(LAT, LON, coords)
    assert [e["name"] for e in entries] == ["ZGPS"]


def test_radar_entries_empty():
    assert radar_entries(LAT, LON, {}) == []
    assert radar_entries(LAT, LON, None) == []


def test_radar_entries_type_from_prefix():
    # Prefiks z _format_node_name: # = pokoj (3), - = repeater (2).
    coords = {
        "#pokoj": (LAT + 0.1, LON),
        "-repeater": (LAT + 0.2, LON),
        "user": (LAT + 0.3, LON),
    }
    entries = radar_entries(LAT, LON, coords)
    by_name = {e["name"]: e for e in entries}
    assert by_name["#pokoj"]["type"] == 3
    assert by_name["#pokoj"]["type_label"] == "room"
    assert by_name["-repeater"]["type"] == 2
    assert by_name["-repeater"]["type_label"] == "repeater"
    assert by_name["user"]["type"] == 1
    assert by_name["user"]["type_label"] == "user"


def test_radar_entries_type_from_contact_types():
    # contact_types ma pierwszenstwo przed prefiksem nazwy.
    coords = {
        "#pokoj": (LAT + 0.1, LON),
        "Janek": (LAT + 0.2, LON),
    }
    ct = {"#pokoj": 2, "janek": 4}
    entries = radar_entries(LAT, LON, coords, contact_types=ct)
    by_name = {e["name"]: e for e in entries}
    assert by_name["#pokoj"]["type"] == 2  # z contact_types, nie z #
    assert by_name["Janek"]["type"] == 4
    assert by_name["Janek"]["type_label"] == "sensor"


def test_radar_entries_type_from_stripped_name():
    # Klucz w contact_types bez prefiksu (#pokoj -> pokoj).
    coords = {"#pokoj": (LAT + 0.1, LON)}
    entries = radar_entries(LAT, LON, coords, contact_types={"pokoj": 3})
    assert entries[0]["type"] == 3


def test_radar_entries_compass_east():
    entries = radar_entries(LAT, LON, {"Wschod": (LAT, LON + 0.1)})
    assert entries[0]["compass"] == "E"
    _close(entries[0]["bearing_deg"], 90.0)


# --- radar_summary ---------------------------------------------------------

def test_radar_summary():
    entries = radar_entries(LAT, LON, {
        "Bliski": (LAT + 0.01, LON),
        "Daleki": (LAT + 0.2, LON),
    })
    s = radar_summary(entries)
    assert s["count"] == 2
    assert s["nearest"] is entries[0]
    assert s["nearest"]["name"] == "Bliski"
    assert s["max_km"] == entries[-1]["dist_km"]


def test_radar_summary_empty():
    s = radar_summary([])
    assert s == {"count": 0, "nearest": None, "max_km": 0.0}
