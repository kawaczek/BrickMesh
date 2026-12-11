"""Testy jednostkowe dla brickmesh_settings.py (krok 3a modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Ustawienia są testowane na plikach tymczasowych (tempfile),
nigdy na prawdziwych plikach aplikacji.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_settings.py
albo prostym runnerem wołającym funkcje test_*.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_settings import (
    BLE_CONFIG_PATH,
    DEFAULT_BLE_CONFIG,
    DEFAULT_SETTINGS,
    SETTINGS_PATH,
    load_ble_config,
    load_settings,
    save_ble_config,
    save_settings,
)


def _tmp(tmp, name):
    return os.path.join(tmp, name)


def test_load_settings_defaults_when_missing():
    with tempfile.TemporaryDirectory() as tmp:
        got = load_settings(_tmp(tmp, "settings.json"))
        assert got == {
            "protocol": "MeshCore", "preset_idx": 0, "lang": "EN",
            "connection_mode": "usb",
        }


def test_load_settings_defaults_are_fresh_copies():
    with tempfile.TemporaryDirectory() as tmp:
        a = load_settings(_tmp(tmp, "settings.json"))
        a["protocol"] = "Meshtastic"
        b = load_settings(_tmp(tmp, "settings.json"))
        assert b["protocol"] == "MeshCore"
        assert DEFAULT_SETTINGS["protocol"] == "MeshCore"


def test_save_then_load_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "settings.json")
        save_settings(
            "Meshtastic", 2, lang="PL", self_lat=52.7, self_lon=15.2,
            font_delta=3, flood_scope="#gorzow", path_hash_mode=1,
            connection_mode="ble", path=p,
        )
        got = load_settings(p)
        assert got == {
            "protocol": "Meshtastic",
            "preset_idx": 2,
            "lang": "PL",
            "self_lat": 52.7,
            "self_lon": 15.2,
            "font_delta": 3,
            "flood_scope": "#gorzow",
            "path_hash_mode": 1,
            "connection_mode": "ble",
            "screensaver_timeout": 60,
        }


def test_save_settings_preserves_omitted_fields():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "settings.json")
        save_settings(
            "MeshCore", 0, lang="EN", self_lat=52.7, self_lon=15.2,
            font_delta=2, flood_scope="#gorzow", path_hash_mode=2,
            connection_mode="ble", path=p,
        )
        # Wołający nie podaje lokalizacji, czcionki, regionu, hasha
        # ani trybu — mają zostać zachowane z poprzedniego zapisu.
        save_settings("Meshtastic", 1, lang="PL", path=p)
        got = load_settings(p)
        assert got["self_lat"] == 52.7
        assert got["self_lon"] == 15.2
        assert got["font_delta"] == 2
        assert got["flood_scope"] == "#gorzow"
        assert got["path_hash_mode"] == 2
        assert got["connection_mode"] == "ble"
        assert got["protocol"] == "Meshtastic"
        assert got["preset_idx"] == 1
        assert got["lang"] == "PL"


def test_save_settings_overwrites_provided_fields():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "settings.json")
        save_settings("MeshCore", 0, path=p)
        save_settings(
            "MeshCore", 0, self_lat=1.0, self_lon=2.0, font_delta=-1,
            flood_scope="", path_hash_mode=0, path=p,
        )
        got = load_settings(p)
        assert got["self_lat"] == 1.0
        assert got["self_lon"] == 2.0
        assert got["font_delta"] == -1
        assert got["flood_scope"] == ""
        assert got["path_hash_mode"] == 0


def test_save_settings_connection_mode_roundtrip_and_invalid():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "settings.json")
        save_settings("MeshCore", 0, connection_mode="BLE", path=p)
        assert load_settings(p)["connection_mode"] == "ble"
        save_settings("MeshCore", 0, connection_mode="wifi", path=p)
        assert load_settings(p)["connection_mode"] == "usb"
        save_settings("MeshCore", 0, connection_mode=None, path=p)
        assert load_settings(p)["connection_mode"] == "usb"


def test_save_settings_path_hash_mode_coerced_to_int():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "settings.json")
        save_settings("MeshCore", 0, path_hash_mode="2", path=p)
        assert load_settings(p)["path_hash_mode"] == 2
        assert isinstance(load_settings(p)["path_hash_mode"], int)


def test_save_settings_writes_valid_json():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "settings.json")
        save_settings("MeshCore", 0, path=p)
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert data["protocol"] == "MeshCore"
        assert data["preset_idx"] == 0


def test_load_ble_config_defaults_when_missing():
    with tempfile.TemporaryDirectory() as tmp:
        got = load_ble_config(_tmp(tmp, "ble_config.json"))
        assert got == {"address": "", "pin": "123456"}


def test_load_ble_config_defaults_are_fresh_copies():
    with tempfile.TemporaryDirectory() as tmp:
        a = load_ble_config(_tmp(tmp, "ble_config.json"))
        a["pin"] = "000000"
        b = load_ble_config(_tmp(tmp, "ble_config.json"))
        assert b["pin"] == "123456"
        assert DEFAULT_BLE_CONFIG["pin"] == "123456"


def test_save_ble_config_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "ble_config.json")
        save_ble_config("AA:BB:CC:DD:EE:FF", pin="654321", path=p)
        assert load_ble_config(p) == {"address": "AA:BB:CC:DD:EE:FF", "pin": "654321"}


def test_save_ble_config_default_pin():
    with tempfile.TemporaryDirectory() as tmp:
        p = _tmp(tmp, "ble_config.json")
        save_ble_config("AA:BB:CC:DD:EE:FF", path=p)
        assert load_ble_config(p)["pin"] == "123456"


def test_module_paths_point_at_app_dir():
    assert SETTINGS_PATH.endswith(os.path.join("BrickMesh", "settings.json")) or SETTINGS_PATH.endswith("settings.json")
    assert BLE_CONFIG_PATH.endswith("ble_config.json")
    assert os.path.dirname(SETTINGS_PATH) == os.path.dirname(BLE_CONFIG_PATH)
