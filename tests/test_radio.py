"""Testy jednostkowe dla brickmesh_radio.py (krok 6 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez radia.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_radio.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import struct
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_radio import (
    ble_display_name,
    build_relogin_list,
    build_xiao_status,
    check_flood_scope,
    check_radio_connected,
    format_ble_devices,
    format_ble_scan,
    next_manual_add_value,
    parse_raw_self_info_packet,
    resolve_self_info,
    self_position_from_info,
)


# --- build_xiao_status -----------------------------------------------------

_FULL_INFO = {
    "name": "XIAO-1",
    "radio_freq": 869.618,
    "radio_bw": 62.5,
    "radio_sf": 8,
    "radio_cr": 8,
    "tx_power": 22,
    "public_key": "aabbccddeeff00112233445566778899",
}


def test_build_xiao_status_full_info():
    st = build_xiao_status(_FULL_INFO)
    assert st == {
        "name": "XIAO-1",
        "freq": "869.618 MHz",
        "bw": "62.5",
        "sf": "8",
        "cr": "8",
        "tx": "22 dBm",
        "key": "aabbccddeeff0011...",
    }


def test_build_xiao_status_missing_keys_use_defaults():
    st = build_xiao_status({"name": "BezRadia"})
    assert st["freq"] == "-- MHz"
    assert st["bw"] == "--"
    assert st["tx"] == "-- dBm"
    assert st["key"] == "--..."


def test_build_xiao_status_key_truncated_to_16_chars():
    st = build_xiao_status({"public_key": "0123456789abcdef0123"})
    assert st["key"] == "0123456789abcdef..."


def test_build_xiao_status_not_dict_or_empty_is_none():
    assert build_xiao_status(None) is None
    assert build_xiao_status("x") is None
    assert build_xiao_status({}) is None


# --- resolve_self_info -----------------------------------------------------

def test_resolve_self_info_prefers_event_payload():
    ev = SimpleNamespace(payload={"name": "ZEventu"})
    assert resolve_self_info(ev, {"name": "ZFallbacku"}) == {"name": "ZEventu"}


def test_resolve_self_info_falls_back_when_payload_empty():
    ev = SimpleNamespace(payload=None)
    assert resolve_self_info(ev, {"name": "ZFallbacku"}) == {"name": "ZFallbacku"}
    ev2 = SimpleNamespace(payload={})
    assert resolve_self_info(ev2, {"name": "ZFallbacku"}) == {"name": "ZFallbacku"}


def test_resolve_self_info_none_event_and_no_fallback_is_empty_dict():
    assert resolve_self_info(None, None) == {}
    assert resolve_self_info(SimpleNamespace(), None) == {}


# --- parse_raw_self_info_packet --------------------------------------------

def _make_packet(name=b"XIAO-TEST", tx=22, freq_hz=869618000, bw_hz=62500,
                 sf=8, cr=8, first=0x05):
    p = bytearray(80)
    p[0] = first
    p[2] = tx
    p[4:12] = bytes.fromhex("0102030405060708")
    struct.pack_into("<I", p, 48, freq_hz)
    struct.pack_into("<I", p, 52, bw_hz)
    p[56] = sf
    p[57] = cr
    p[58:58 + len(name)] = name
    return bytes(p)


def test_parse_raw_self_info_packet_valid():
    st = parse_raw_self_info_packet("RX", _make_packet())
    assert st == {
        "name": "XIAO-TEST",
        "freq": "869618.000 MHz",
        "bw": "62.5",
        "sf": "8",
        "cr": "8",
        "tx": "22 dBm",
        "key": "0102030405060708...",
    }


def test_parse_raw_self_info_packet_name_cut_at_nul():
    p = _make_packet(name=b"AB\x00GARBAGE")
    assert parse_raw_self_info_packet("RX", p)["name"] == "AB"


def test_parse_raw_self_info_packet_empty_name_is_unnamed():
    p = _make_packet(name=b"\x00")
    assert parse_raw_self_info_packet("RX", p)["name"] == "Unnamed"


def test_parse_raw_self_info_packet_rejects_non_rx_short_or_wrong_type():
    pkt = _make_packet()
    assert parse_raw_self_info_packet("TX", pkt) is None
    assert parse_raw_self_info_packet("RX", pkt[:57]) is None
    assert parse_raw_self_info_packet("RX", _make_packet(first=0x06)) is None
    assert parse_raw_self_info_packet("RX", b"") is None


# --- self_position_from_info ------------------------------------------------

def test_self_position_from_info_valid():
    assert self_position_from_info({"adv_lat": 52.73, "adv_lon": 15.23}) == (52.73, 15.23)


def test_self_position_from_info_rejects_zero_or_tiny_lat():
    assert self_position_from_info({"adv_lat": 0.0, "adv_lon": 15.23}) is None
    assert self_position_from_info({"adv_lat": 0.005, "adv_lon": 15.23}) is None
    assert self_position_from_info({"adv_lat": 52.73, "adv_lon": 0.0}) is None
    assert self_position_from_info({}) is None
    assert self_position_from_info(None) is None


# --- build_relogin_list ------------------------------------------------------

def test_build_relogin_list_matches_case_insensitive():
    saved = {"AABBCC": "haslo1", "ddeeff": "haslo2"}
    targets = {
        "e1": ("PokojA", "aabbcc"),
        "e2": ("PokojB", "DDEEFF"),
        "e3": ("Inny", "112233"),
    }
    assert build_relogin_list(saved, targets) == [
        ("PokojA", "AABBCC", "haslo1"),
        ("PokojB", "ddeeff", "haslo2"),
    ]


def test_build_relogin_list_no_match_or_empty():
    assert build_relogin_list({"aabbcc": "pw"}, {"e": ("X", "112233")}) == []
    assert build_relogin_list({}, {"e": ("X", "aabbcc")}) == []
    # Klucz nie-string w node_targets nie pasuje (isinstance guard).
    assert build_relogin_list({"aabbcc": "pw"}, {"e": ("X", 123)}) == []


# --- format_ble_devices ------------------------------------------------------

def test_format_ble_devices_names_and_unknown():
    devs = [
        SimpleNamespace(name="XIAO S3", address="AA:BB:CC:DD:EE:01"),
        SimpleNamespace(name=None, address="AA:BB:CC:DD:EE:02"),
        SimpleNamespace(name="", address="AA:BB:CC:DD:EE:03"),
    ]
    assert format_ble_devices(devs) == [
        ("XIAO S3", "AA:BB:CC:DD:EE:01"),
        ("Unknown", "AA:BB:CC:DD:EE:02"),
        ("Unknown", "AA:BB:CC:DD:EE:03"),
    ]


def test_format_ble_devices_empty():
    assert format_ble_devices([]) == []


# --- format_ble_scan ---------------------------------------------------------

def _adv(uuids, rssi):
    return SimpleNamespace(service_uuids=uuids, rssi=rssi)


def test_format_ble_scan_flags_meshcore_and_sorts_by_rssi():
    found = {
        "AA:BB:CC:DD:EE:02": (
            SimpleNamespace(name=None, address="AA:BB:CC:DD:EE:02"),
            _adv(["0000fef3-0000-1000-8000-00805f9b34fb"], -51),
        ),
        "AA:BB:CC:DD:EE:01": (
            SimpleNamespace(name="Sluchawki", address="AA:BB:CC:DD:EE:01"),
            _adv([], -40),
        ),
        "AA:BB:CC:DD:EE:03": (
            SimpleNamespace(name="", address="AA:BB:CC:DD:EE:03"),
            _adv(["FEF3"], -70),
        ),
    }
    res = format_ble_scan(found)
    # Najsilniejszy sygnal pierwszy, bez wzgledu na to, czy to MeshCore.
    assert [r[1] for r in res] == [
        "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02", "AA:BB:CC:DD:EE:03",
    ]
    assert res[0] == ("Sluchawki", "AA:BB:CC:DD:EE:01", -40, False)
    assert res[1] == ("Unknown", "AA:BB:CC:DD:EE:02", -51, True)
    assert res[2] == ("Unknown", "AA:BB:CC:DD:EE:03", -70, True)


def test_format_ble_scan_flags_meshcore_by_uart_service_and_name():
    # Swiezy firmware companion BLE: nazwa "MeshCore-..." + usluga
    # Nordic UART, bez 0xFEF3 w reklamie. Sama nazwa albo sama usluga
    # UART to za malo — dopiero razem znacza "radio MeshCore".
    uart = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
    found = {
        "1C:DB:D4:5C:48:45": (
            SimpleNamespace(name="MeshCore-7383DEDA", address="1C:DB:D4:5C:48:45"),
            _adv([uart], -48),
        ),
        "AA:BB:CC:DD:EE:09": (
            SimpleNamespace(name="MeshCore-falszywy", address="AA:BB:CC:DD:EE:09"),
            _adv([], -50),
        ),
        "AA:BB:CC:DD:EE:08": (
            SimpleNamespace(name="JakisUART", address="AA:BB:CC:DD:EE:08"),
            _adv([uart], -55),
        ),
    }
    res = format_ble_scan(found)
    by_addr = {r[1]: r for r in res}
    assert by_addr["1C:DB:D4:5C:48:45"][3] is True
    assert by_addr["AA:BB:CC:DD:EE:09"][3] is False
    assert by_addr["AA:BB:CC:DD:EE:08"][3] is False


def test_format_ble_scan_prefers_advertised_local_name():
    # Cegla 2026-12-12: radio rozglasza "MeshCore-Meshbrick"
    # (nazwa wezla), telefon pokazuje "MeshCore-7383DEDA"
    # (poczatek klucza publicznego), a BlueZ moze trzymac stary
    # alias w dev.name. Biezaca nazwa z reklamy wygrywa.
    uart = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
    adv = SimpleNamespace(
        service_uuids=[uart], rssi=-33, local_name="MeshCore-Meshbrick"
    )
    found = {
        "1C:DB:D4:5C:48:45": (
            SimpleNamespace(name="MeshCore-7383DEDA", address="1C:DB:D4:5C:48:45"),
            adv,
        ),
    }
    assert format_ble_scan(found) == [
        ("MeshCore-Meshbrick", "1C:DB:D4:5C:48:45", -33, True)
    ]


def test_format_ble_scan_empty_and_no_adv():
    assert format_ble_scan({}) == []
    devs = [SimpleNamespace(name="X", address="AA:BB")]
    assert format_ble_scan(devs) == [("X", "AA:BB", None, False)]


# --- ble_display_name --------------------------------------------------------

def test_ble_display_name_from_self_info_or_fallback():
    assert ble_display_name({"name": "Radio"}, "Skan") == "Radio"
    assert ble_display_name({}, "Skan") == "Skan"
    assert ble_display_name(None, "Skan") == "Skan"


# --- check_radio_connected / check_flood_scope -------------------------------

def test_check_radio_connected():
    assert check_radio_connected(None) == "Connect to XIAO first."
    assert check_radio_connected(object()) is None


def test_check_flood_scope_no_radio():
    assert check_flood_scope(None, "#gorzow") == "Connect to XIAO first."


def test_check_flood_scope_empty_scope():
    assert check_flood_scope(object(), "") == "Brak regionu — nic do ustawienia (puste pole)."
    assert check_flood_scope(object(), None) == "Brak regionu — nic do ustawienia (puste pole)."


def test_check_flood_scope_valid_is_none():
    assert check_flood_scope(object(), "#gorzow") is None


# --- next_manual_add_value ---------------------------------------------------

def test_next_manual_add_value():
    assert next_manual_add_value(None) is True
    assert next_manual_add_value(True) is False
    assert next_manual_add_value(False) is True
    assert next_manual_add_value(0) is True
    assert next_manual_add_value(1) is False
