#!/usr/bin/env python3
"""BrickMesh — ustawienia aplikacji (krok 3a modularizacji).

Przeniesione VERBATIM z brickmesh.py (funkcje modułowe):
- load_settings() / save_settings() — settings.json (protokół,
  preset radia, język, własna lokalizacja, rozmiar czcionki,
  region MeshCore, tryb hash ścieżki i tryb połączenia USB/BLE)
- load_ble_config() / save_ble_config() — ble_config.json
  (adres MAC i PIN BLE do automatycznego ponownego łączenia)

Funkcje są czyste względem UI: czytają i zapisują tylko pliki JSON
w katalogu aplikacji. Ścieżkę pliku można nadpisać parametrem
`path`, żeby dało się je testować na katalogach tymczasowych,
nigdy na prawdziwych plikach aplikacji.

Tylko stdlib (json, os) — nic, czego mogłoby nie być w Pythonie
3.12.8 na cegle (Knulli). Lekcja z kroku 2: ryzykowne importy
tylko leniwe, wewnątrz funkcji — tu nie ma żadnych.
"""

import json
import os

from brickmesh_connection import (
    DEFAULT_CONNECTION_MODE,
    normalize_connection_mode,
)
from brickmesh_screensaver import (
    DEFAULT_SCREENSAVER_TIMEOUT,
    normalize_screensaver_timeout,
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
BLE_CONFIG_PATH = os.path.join(APP_DIR, "ble_config.json")

DEFAULT_SETTINGS = {
    "protocol": "MeshCore",
    "preset_idx": 0,
    "lang": "EN",
    "connection_mode": DEFAULT_CONNECTION_MODE,
}
DEFAULT_BLE_CONFIG = {"address": "", "pin": "123456"}


def load_ble_config(path=None):
    """Load saved BLE MAC and PIN from ble_config.json."""
    path = BLE_CONFIG_PATH if path is None else path
    if not os.path.exists(path):
        return dict(DEFAULT_BLE_CONFIG)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_ble_config(address, pin="123456", path=None):
    """Save BLE MAC and PIN for automatic reconnection."""
    path = BLE_CONFIG_PATH if path is None else path
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"address": address, "pin": pin}, f, indent=2)


def load_settings(path=None):
    """Load persisted app settings from settings.json."""
    path = SETTINGS_PATH if path is None else path
    if not os.path.exists(path):
        return dict(DEFAULT_SETTINGS)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_settings(protocol, preset_idx, lang="EN", self_lat=None, self_lon=None, font_delta=None, flood_scope=None, path_hash_mode=None, connection_mode=None, screensaver_timeout=None, path=None):
    """Persist app settings to settings.json (preserving manual location & font size if omitted)."""
    cur = load_settings(path)
    data = {
        "protocol": protocol,
        "preset_idx": preset_idx,
        "lang": lang,
        "self_lat": cur.get("self_lat") if self_lat is None else self_lat,
        "self_lon": cur.get("self_lon") if self_lon is None else self_lon,
        "font_delta": cur.get("font_delta", 0) if font_delta is None else font_delta,
        # Region MeshCore ("#nazwa" albo "") i tryb hash ścieżki (0/1/2)
        # — zachowywane, gdy wołający ich nie poda.
        "flood_scope": cur.get("flood_scope", "") if flood_scope is None else flood_scope,
        "path_hash_mode": cur.get("path_hash_mode", 0) if path_hash_mode is None else int(path_hash_mode),
        # Tryb polaczenia USB/BLE — zachowywany, gdy wolajacy go nie poda;
        # zla wartosc normalizowana do "usb" (domyslny).
        "connection_mode": (
            normalize_connection_mode(cur.get("connection_mode", DEFAULT_CONNECTION_MODE))
            if connection_mode is None
            else normalize_connection_mode(connection_mode)
        ),
        # Wygaszacz ekranu (sekundy bezczynnosci; 0 = wyl) —
        # zachowywany, gdy wolajacy go nie poda.
        "screensaver_timeout": (
            normalize_screensaver_timeout(
                cur.get("screensaver_timeout", DEFAULT_SCREENSAVER_TIMEOUT)
            )
            if screensaver_timeout is None
            else normalize_screensaver_timeout(screensaver_timeout)
        ),
    }
    path = SETTINGS_PATH if path is None else path
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
