"""Testy jednostkowe dla brickmesh_utils.py (krok 1 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez plików.
Uruchomienie (NIE wykonywane automatycznie, tylko ręcznie na komputerze):
    python3 -m pytest tests/test_utils.py
albo:
    python3 -m pytest tests/test_utils.py -v
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_utils import (
    ROLE_DESCRIPTIONS,
    _format_last_seen,
    _format_node_name,
    _node_group_key,
    get_role_description,
    haversine_km,
)


def test_haversine_same_point_is_zero():
    assert haversine_km(52.731, 15.228, 52.731, 15.228) == 0.0


def test_haversine_one_degree_at_equator():
    # 1 stopien dlugosci na rowniku to ok. 111,19 km.
    d = haversine_km(0.0, 0.0, 0.0, 1.0)
    assert abs(d - 111.195) < 0.5


def test_haversine_antipodes_is_half_circumference():
    # Polowa obwodu Ziemi: pi * 6371 km.
    d = haversine_km(0.0, 0.0, 0.0, 180.0)
    assert abs(d - 20015.0) < 1.0


def test_haversine_is_symmetric():
    a = haversine_km(52.731, 15.228, 52.406, 16.925)
    b = haversine_km(52.406, 16.925, 52.731, 15.228)
    assert a == b
    assert 100.0 < a < 150.0  # Gorzow -> Poznan


def test_get_role_description_known_roles():
    assert "Bluetooth" in get_role_description("companion_radio_ble")
    assert "USB" in get_role_description("Companion_Radio_USB")
    assert "relay" in get_role_description("repeater")
    assert "chat server" in get_role_description("room_server")


def test_get_role_description_unknown_returns_default():
    assert get_role_description("something-else") == (
        "MeshCore firmware for XIAO ESP32-S3 + Wio-SX1262."
    )
    assert set(ROLE_DESCRIPTIONS) == {
        "companion_radio_ble",
        "companion_radio_usb",
        "repeater",
        "room_server",
    }


def test_node_group_key_order():
    # # pokoje (0) < - repeatery (1) < uzytkownicy (2).
    assert _node_group_key("#Gorzow Room") < _node_group_key("-Repeater")
    assert _node_group_key("-Repeater") < _node_group_key("Janek")
    assert _node_group_key("#A") == (0, "#a")
    assert _node_group_key("-B") == (1, "-b")
    assert _node_group_key("C") == (2, "c")
    names = ["Janek", "#Gorzow Room", "-Repeater", "Ania"]
    assert sorted(names, key=_node_group_key) == [
        "#Gorzow Room",
        "-Repeater",
        "Ania",
        "Janek",
    ]


def test_format_node_name():
    assert _format_node_name("Gorzow Room", 3) == "#Gorzow Room"
    assert _format_node_name("#Gorzow Room", 3) == "#Gorzow Room"
    assert _format_node_name("Repeater", 2) == "-Repeater"
    assert _format_node_name("-Repeater", 2) == "-Repeater"
    assert _format_node_name("Janek", 1) == "Janek"
    assert _format_node_name("Janek") == "Janek"
    # ctype jako string i niepoprawny ctype (domyslnie typ 1).
    assert _format_node_name("Pokoj", "3") == "#Pokoj"
    assert _format_node_name("Janek", "nie-liczba") == "Janek"
    assert _format_node_name("Janek", None) == "Janek"


def test_format_last_seen_empty_and_zero():
    assert _format_last_seen(0) == "?"
    assert _format_last_seen(None) == "?"
    assert _format_last_seen(-5) == "?"


def test_format_last_seen_recent():
    now = time.time()
    assert _format_last_seen(now - 30) == "30s ago"
    assert _format_last_seen(now - 5 * 60) == "5m ago"
    assert _format_last_seen(now - 3 * 3600) == "3h ago"
    assert _format_last_seen(now - 2 * 86400) == "2d ago"


def test_format_last_seen_old_timestamp():
    # Timestamp z 2020 r. (>1500000000, ale starszy niz 365 dni):
    # zwraca date w formacie MM-DD HH:MM, a nie "t=...".
    ts = 1600000000
    expected = time.strftime("%m-%d %H:%M", time.localtime(ts))
    assert _format_last_seen(ts) == expected


def test_format_last_seen_very_old_timestamp():
    # Timestamp ponizej 1500000000: surowy format "t=<ts>".
    assert _format_last_seen(1000) == "t=1000"
