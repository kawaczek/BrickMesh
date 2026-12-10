#!/usr/bin/env python3
"""BrickMesh — czyste funkcje pomocnicze (krok 1 modularizacji).

Ten moduł zawiera TYLKO funkcje, które nie używają self, pygame, I/O,
sieci ani stanu globalnego aplikacji. Logika jest przeniesiona VERBATIM
z brickmesh.py — bez zmiany nazw, sygnatur ani zachowania, w tym
edge-case'ów. Funkcje są tu po to, żeby dało się je testować bez
sprzętu i żeby brickmesh.py przestał być jednym monolitem.

Przeniesione w kroku 1:
- haversine_km() — odległość po wielkim kole (WGS84)
- get_role_description() (+ stała ROLE_DESCRIPTIONS) — opis roli firmware
- _node_group_key() — klucz sortowania węzłów (# pokoje, - repeatery, użytkownicy)
- _format_node_name() — prefiks # / - wg typu węzła (styl mIRC)
- _format_last_seen() — etykieta „ostatnio widziany" z timestampu Unix

Nie ma tu importów pygame, meshcore, meshtastic, usb ani plików.
"""

import time

ROLE_DESCRIPTIONS = {
    "companion_radio_ble": "Personal radio over Bluetooth (great with a powerbank).",
    "companion_radio_usb": "Personal radio over USB-C cable (no BLE pairing needed).",
    "repeater": "Fixed network relay node (extends mesh coverage).",
    "room_server": "Local chat server (stores and forwards messages).",
}


def haversine_km(lat1, lon1, lat2, lon2):
    """Return great-circle distance in km between two WGS84 coordinates."""
    import math
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def get_role_description(name):
    """Return a short English description for a firmware role."""
    low = name.lower()
    for key, desc in ROLE_DESCRIPTIONS.items():
        if key in low:
            return desc
    return "MeshCore firmware for XIAO ESP32-S3 + Wio-SX1262."


def _node_group_key(entry):
    """Sort key: #Rooms (0), -Repeaters (1), Users (2)."""
    if entry.startswith("#"):
        return (0, entry.lower())
    if entry.startswith("-"):
        return (1, entry.lower())
    return (2, entry.lower())


def _format_node_name(nm, ctype=1):
    """Prefix Room Servers with # and Repeaters with - (mIRC style)."""
    try:
        t = int(ctype)
    except Exception:
        t = 1
    if t == 3:
        return nm if nm.startswith("#") else f"#{nm}"
    if t == 2:
        return nm if nm.startswith("-") else f"-{nm}"
    return nm


def _format_last_seen(ts):
    """Format Unix timestamp into a compact last-seen label."""
    if not ts or ts <= 0:
        return "?"
    now = time.time()
    diff = int(now - ts)
    if now > 1700000000 and 0 <= diff < 365 * 86400:
        if diff < 60:
            return f"{diff}s ago"
        if diff < 3600:
            return f"{diff // 60}m ago"
        if diff < 86400:
            return f"{diff // 3600}h ago"
        return f"{diff // 86400}d ago"
    if ts > 1500000000:
        return time.strftime("%m-%d %H:%M", time.localtime(ts))
    return f"t={ts}"
