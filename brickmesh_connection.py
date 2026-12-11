#!/usr/bin/env python3
"""BrickMesh — tryb polaczenia USB / BLE (naprawa auto-USB blokujacego BLE).

Hipoteza potwierdzona w kodzie: aplikacja przy starcie bez pytania
laczyla sie przez USB (`__init__` + `connect_usb_meshcore`), a
`connect_ble_device()` nigdy nie rozlaczalo wczesniejszego polaczenia
USB — nadpisywalo tylko `self.mc`. Do tego petla `run()` co 1.5 s
sprawdzala porty USB i przy odlaczeniu kabla kasowala `self.mc`
nawet wtedy, gdy aktywna sesja byla BLE.

Ten modul trzyma czysta logike trybu, bez pygame i bez sprzetu:
- `connection_mode` = "usb" | "ble", zapisywany w settings.json
  (domyslnie "usb", zeby nic nie zepsuc u obecnych uzytkownikow).
- Tryb "ble": przy starcie NIE auto-lacz USB, nawet jak kabel jest
  podpiety (USB wtedy tylko zasilanie).
- Przed laczeniem w druga strone zawsze rozlacz biezaca sesje.

Tylko stdlib (asyncio) — nic, czego mogloby nie byc w Pythonie
3.12.8 na cegle (Knulli).
"""

import asyncio

CONNECTION_MODES = ("usb", "ble")
DEFAULT_CONNECTION_MODE = "usb"


def normalize_connection_mode(value):
    """Zwroc "usb" albo "ble"; wszystko inne (None, "", zle) -> "usb"."""
    if isinstance(value, str) and value.strip().lower() in CONNECTION_MODES:
        return value.strip().lower()
    return DEFAULT_CONNECTION_MODE


def connection_mode_label(mode):
    """Etykieta trybu do UI."""
    return "BLE" if normalize_connection_mode(mode) == "ble" else "USB"


def should_auto_connect_usb(mode, has_ports):
    """Czy przy starcie auto-laczyc USB? Tylko w trybie usb i gdy sa porty."""
    return normalize_connection_mode(mode) == "usb" and bool(has_ports)


def needs_disconnect_before_connect(current_transport, target_transport):
    """Czy przed laczeniem `target` trzeba rozlaczyc biezaca sesje?

    current_transport: "usb" | "ble" | None (brak sesji).
    target_transport: "usb" | "ble".
    """
    if current_transport is None:
        return False
    return normalize_connection_mode(current_transport) != normalize_connection_mode(target_transport)


def should_clear_session_on_usb_loss(mode, transport):
    """Czy odlaczenie kabla USB ma kasowac biezaca sesje?

    Nie — gdy aktywna sesja jest BLE (transport == "ble"): kabel
    USB to wtedy tylko zasilanie, a sesja BLE ma dalej dzialac.
    """
    if transport is None:
        return False
    return normalize_connection_mode(transport) == "usb"


CONNECTION_STATE_LABELS = {
    "connected": "Connected",
    "busy": "Busy",
    "disconnected": "Disconnected",
}
CONNECTION_STATE_COLORS = {
    "connected": "accent",  # zielony
    "busy": "warn",  # zolty
    "disconnected": "error",  # czerwony
}


def connection_status_pill(mode, busy, connected):
    """Pigulka statusu polaczenia do Ustawien (czysta, testowalna).

    Zwraca: mode ("usb"/"ble"), state ("connected"/"busy"/"disconnected"),
    label np. "BLE · Connected", icon ("ble" = symbol Bluetooth,
    "device" = wtyczka USB) i color ("accent"/"warn"/"error").
    Busy ma pierwszenstwo nad Connected — operacja w toku to nie
    jest stabilne polaczenie.
    """
    mode = normalize_connection_mode(mode)
    if busy:
        state = "busy"
    elif connected:
        state = "connected"
    else:
        state = "disconnected"
    return {
        "mode": mode,
        "state": state,
        "label": f"{'BLE' if mode == 'ble' else 'USB'} · {CONNECTION_STATE_LABELS[state]}",
        "icon": "ble" if mode == "ble" else "device",
        "color": CONNECTION_STATE_COLORS[state],
    }


def disconnect_session(state, timeout=5.0):
    """Rozlacz biezaca sesje MeshCore/Meshtastic (best-effort).

    `state` to dowolny obiekt z atrybutami: mc, mt, _loop,
    _mc_transport i metoda log(). Uzywane przez BrickMeshApp
    (_disconnect_current) oraz przed laczeniem w druga strone.
    Zwraca True, gdy cokolwiek bylo do rozlaczenia.
    """
    disconnected = False
    mc = getattr(state, "mc", None)
    if mc is not None:
        try:
            res = mc.disconnect()
            loop = getattr(state, "_loop", None)
            if loop is not None and asyncio.iscoroutine(res):
                fut = asyncio.run_coroutine_threadsafe(res, loop)
                fut.result(timeout=timeout)
        except Exception as exc:
            try:
                state.log(f"Radio disconnect: {exc}")
            except Exception:
                pass
        state.mc = None
        disconnected = True
    if getattr(state, "mt", None) is not None:
        state.mt = None
        disconnected = True
    state._mc_transport = None
    return disconnected
