"""Testy jednostkowe dla brickmesh_nodes.py (krok 5 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez radia.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_nodes.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_nodes import (
    build_meshcore_node_rows,
    build_meshtastic_node_rows,
    format_path,
    format_stats_line,
    nodes_items,
    traceroute_popup_lines,
    trim_rssi_history,
)
from brickmesh_utils import _format_last_seen, _format_node_name


def _seen(ts):
    """Deterministyczny zamiennik _format_last_seen do testów."""
    return f"seen{ts}"


# --- build_meshcore_node_rows --------------------------------------------

def test_meshcore_rows_room_repeater_user_groups_and_prefixes():
    contacts = {
        "aabbccddeeff0011": {"adv_name": "Pokoj", "type": 3, "last_advert": 100, "out_path_len": 0},
        "1122334455667788": {"adv_name": "Rep", "type": 2, "last_advert": 200, "out_path_len": 2},
        "deadbeefcafe1234": {"adv_name": "User", "type": 1, "last_advert": 300, "out_path_len": 1},
    }
    rows, types, paths = build_meshcore_node_rows(contacts, _format_node_name, _seen)
    assert [r[3] for r in rows] == ["#Pokoj", "-Rep", "User"]
    assert [r[0] for r in rows] == [0, 1, 2]
    assert rows[0][2] == "#Pokoj (aabbcc) 0h - seen100"
    assert rows[1][2] == "-Rep (112233) 2h - seen200"
    assert rows[2][2] == "User (deadbe) 1h - seen300"
    assert types == {
        "aabbccddeeff0011": 3,
        "1122334455667788": 2,
        "deadbeefcafe1234": 1,
    }
    assert paths == {
        "aabbccddeeff0011": 0,
        "1122334455667788": 2,
        "deadbeefcafe1234": 1,
    }


def test_meshcore_rows_sort_newest_first_within_group():
    contacts = {
        "aaaaaaaaaaaaaaaa": {"adv_name": "Stary", "type": 1, "last_advert": 10, "out_path_len": -1},
        "bbbbbbbbbbbbbbbb": {"adv_name": "Nowy", "type": 1, "last_advert": 50, "out_path_len": -1},
    }
    rows, _, _ = build_meshcore_node_rows(contacts, _format_node_name, _seen)
    assert [r[3] for r in rows] == ["Nowy", "Stary"]


def test_meshcore_rows_lastmod_fallback_and_no_hop_suffix():
    contacts = {
        "aabbccddeeff0011": {"adv_name": "BezAdvertu", "type": 1, "lastmod": 77},
        "1122334455667788": {"adv_name": "ZlaTrasa", "type": 1, "last_advert": 5, "out_path_len": 99},
    }
    rows, _, paths = build_meshcore_node_rows(contacts, _format_node_name, _seen)
    assert rows[0][2] == "BezAdvertu (aabbcc) - seen77"
    assert rows[1][2] == "ZlaTrasa (112233) - seen5"
    assert paths["aabbccddeeff0011"] == -1
    assert paths["1122334455667788"] == 99


def test_meshcore_rows_skip_non_dict_values():
    contacts = {
        "aabbccddeeff0011": {"adv_name": "Ok", "type": 1, "last_advert": 1},
        "1122334455667788": "nie-dict",
        "deadbeefcafe1234": None,
    }
    rows, types, paths = build_meshcore_node_rows(contacts, _format_node_name, _seen)
    assert len(rows) == 1
    assert list(types) == ["aabbccddeeff0011"]
    assert list(paths) == ["aabbccddeeff0011"]


def test_meshcore_rows_bad_path_len_defaults_to_minus_1():
    contacts = {
        "aabbccddeeff0011": {"adv_name": "Dziwny", "type": 1, "last_advert": 1, "out_path_len": "y"},
    }
    rows, types, paths = build_meshcore_node_rows(contacts, _format_node_name, _seen)
    assert types == {"aabbccddeeff0011": 1}
    assert paths == {"aabbccddeeff0011": -1}
    assert rows[0][3] == "Dziwny"


def test_meshcore_rows_bad_type_raises_like_original():
    # Verbatim z oryginału: int(v.get("type", 1) or 1) w budowie
    # wierszy NIE jest w try/except — zły typ rzuca ValueError,
    # który w delegacie _refresh_nodes_async() łapie zewnętrzny
    # except ("Nodes fetch error"). Tu sprawdzamy tylko, że
    # zachowanie jest identyczne, nie "naprawione".
    contacts = {
        "aabbccddeeff0011": {"adv_name": "Dziwny", "type": "x", "last_advert": 1},
    }
    try:
        build_meshcore_node_rows(contacts, _format_node_name, _seen)
    except ValueError:
        pass
    else:
        raise AssertionError("oczekiwano ValueError dla type='x'")


def test_meshcore_rows_real_last_seen_zero_is_question_mark():
    contacts = {
        "aabbccddeeff0011": {"adv_name": "Nigdy", "type": 1, "last_advert": 0},
    }
    rows, _, _ = build_meshcore_node_rows(contacts, _format_node_name, _format_last_seen)
    assert rows[0][2] == "Nigdy (aabbcc) - ?"


# --- build_meshtastic_node_rows ------------------------------------------

def test_meshtastic_rows_sorted_by_last_heard_desc():
    nodes = {
        111: {"user": {"longName": "Stary", "shortName": "ST"}, "lastHeard": 100},
        222: {"user": {"longName": "Nowy", "shortName": "NW"}, "lastHeard": 900},
        333: {"user": {"longName": "Srodek", "shortName": "SR"}, "lastHeard": 500},
    }
    rows = build_meshtastic_node_rows(nodes, _seen)
    assert [r[2] for r in rows] == ["Nowy", "Srodek", "Stary"]
    assert rows[0][1] == "Nowy (NW) - seen900"
    assert rows[0][3] == 222


def test_meshtastic_rows_missing_user_fields():
    nodes = {
        42: {"lastHeard": 0},
    }
    rows = build_meshtastic_node_rows(nodes, _seen)
    assert rows == [(0, "42 (?) - seen0", "42", 42)]


# --- nodes_items ----------------------------------------------------------

def test_nodes_items_full_list():
    items = nodes_items(["Węzeł A", "Węzeł B"], 3)
    assert items == [
        "Channel 0: Public",
        "Węzeł A",
        "Węzeł B",
        "Refresh Nodes",
        "Import Contacts (contacts_import.txt)",
        "Add Contact (OSK)",
        "Export My Contact (my_contact.txt)",
        "Show My QR Code",
        "Traceroute",
        "Pending Contacts (3)",
    ]


def test_nodes_items_empty_nodes():
    items = nodes_items([], 0)
    assert items[0] == "Channel 0: Public"
    assert items[-1] == "Pending Contacts (0)"
    assert items[-2] == "Traceroute"
    assert len(items) == 8


# --- format_path ----------------------------------------------------------

def test_format_path_empty_is_direct():
    assert format_path("", 1, {}) == "Direct (0 hops)"
    assert format_path(None, 1, {}) == "Direct (0 hops)"


def test_format_path_resolves_names_by_prefix():
    targets = {
        "Rep (aabb) - 1h ago": ("Rep", "aabbccddeeff0011"),
        "User (1122) - 2h ago": ("User", "1122334455667788"),
    }
    assert format_path("aabb1122", 2, targets) == "Rep(aabb) -> User(1122)"


def test_format_path_unknown_hop_stays_hex():
    assert format_path("ff00", 1, {}) == "ff -> 00"


def test_format_path_case_insensitive_prefix():
    targets = {"X": ("Node", "AABBCCDDEEFF0011")}
    assert format_path("aabb", 2, targets) == "Node(aabb)"


def test_format_path_hash_len_zero_uses_step_2():
    assert format_path("aabbcc", 0, {}) == "aa -> bb -> cc"


# --- traceroute_popup_lines -----------------------------------------------

def test_traceroute_popup_lines():
    targets = {"Rep": ("Rep", "aabbccddeeff0011")}
    payload = {
        "out_path": "aabb",
        "out_path_hash_len": 2,
        "out_path_len": 1,
        "in_path": "",
        "in_path_hash_len": 1,
        "in_path_len": 0,
    }
    lines, out_s = traceroute_popup_lines("Rep", payload, targets)
    assert lines == [
        "Traceroute: Rep",
        "OUT (1h): Rep(aabb)",
        "IN  (0h): Direct (0 hops)",
    ]
    assert out_s == "Rep(aabb)"


def test_traceroute_popup_lines_missing_keys_default():
    lines, out_s = traceroute_popup_lines("X", {}, {})
    assert lines == [
        "Traceroute: X",
        "OUT (0h): Direct (0 hops)",
        "IN  (0h): Direct (0 hops)",
    ]
    assert out_s == "Direct (0 hops)"


# --- format_stats_line -----------------------------------------------------

def test_format_stats_line():
    assert format_stats_line({"recv": 12, "sent": 34}) == "Stats: RX=12 TX=34"


def test_format_stats_line_missing_keys():
    assert format_stats_line({"recv": 1}) == "Stats: RX=1 TX=?"


def test_format_stats_line_empty_or_not_dict_is_none():
    assert format_stats_line({}) is None
    assert format_stats_line(None) is None
    assert format_stats_line("x") is None


# --- trim_rssi_history ------------------------------------------------------

def test_trim_rssi_history_over_limit():
    hist = [f"h{i}" for i in range(13)]
    assert trim_rssi_history(hist) == [f"h{i}" for i in range(3, 13)]


def test_trim_rssi_history_at_or_under_limit_unchanged():
    assert trim_rssi_history(["a", "b"]) == ["a", "b"]
    assert trim_rssi_history([str(i) for i in range(10)]) == [str(i) for i in range(10)]


def test_trim_rssi_history_custom_limit():
    assert trim_rssi_history(["a", "b", "c", "d"], limit=2) == ["c", "d"]
