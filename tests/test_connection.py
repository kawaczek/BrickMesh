"""Testy jednostkowe dla brickmesh_connection.py (tryb USB/BLE).

Tylko czysta logika i mock sesji — bez pygame, bez sprzetu, bez sieci.
Uruchomienie:
    python3 -m pytest tests/test_connection.py
albo prostym runnerem wolajacym funkcje test_*.
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_connection import (
    connection_mode_label,
    connection_status_pill,
    disconnect_session,
    needs_disconnect_before_connect,
    normalize_connection_mode,
    should_auto_connect_usb,
    should_clear_session_on_usb_loss,
)


def test_normalize_connection_mode():
    assert normalize_connection_mode("usb") == "usb"
    assert normalize_connection_mode("ble") == "ble"
    assert normalize_connection_mode("BLE") == "ble"
    assert normalize_connection_mode(" Usb ") == "usb"
    assert normalize_connection_mode(None) == "usb"
    assert normalize_connection_mode("") == "usb"
    assert normalize_connection_mode("wifi") == "usb"
    assert normalize_connection_mode(123) == "usb"


def test_connection_mode_label():
    assert connection_mode_label("usb") == "USB"
    assert connection_mode_label("ble") == "BLE"
    assert connection_mode_label("zle") == "USB"


def test_connection_status_pill():
    # BLE + polaczony: ikona BT, zielony.
    p = connection_status_pill("ble", busy=False, connected=True)
    assert p == {
        "mode": "ble", "state": "connected",
        "label": "BLE · Connected", "icon": "ble", "color": "accent",
    }
    # USB + nic: wtyczka USB, czerwony.
    p = connection_status_pill("usb", busy=False, connected=False)
    assert p["label"] == "USB · Disconnected"
    assert p["icon"] == "device"
    assert p["color"] == "error"
    # Busy ma pierwszenstwo nad Connected (zolty).
    p = connection_status_pill("ble", busy=True, connected=True)
    assert p["state"] == "busy"
    assert p["label"] == "BLE · Busy"
    assert p["color"] == "warn"
    # Zly tryb -> USB.
    p = connection_status_pill("wifi", busy=False, connected=False)
    assert p["mode"] == "usb"
    assert p["label"] == "USB · Disconnected"


def test_should_auto_connect_usb():
    # Tryb usb + porty -> auto-lacz. Tryb ble -> NIGDY, nawet z kablem.
    assert should_auto_connect_usb("usb", ["usb:1234:5678"]) is True
    assert should_auto_connect_usb("usb", []) is False
    assert should_auto_connect_usb("ble", ["usb:1234:5678"]) is False
    assert should_auto_connect_usb("ble", []) is False
    assert should_auto_connect_usb(None, ["usb:1234:5678"]) is True
    assert should_auto_connect_usb("zle", ["usb:1234:5678"]) is True


def test_needs_disconnect_before_connect():
    assert needs_disconnect_before_connect(None, "ble") is False
    assert needs_disconnect_before_connect(None, "usb") is False
    # Ta sama droga: nie trzeba rozlaczac.
    assert needs_disconnect_before_connect("usb", "usb") is False
    assert needs_disconnect_before_connect("ble", "ble") is False
    # Inna droga: trzeba rozlaczyc stara sesje.
    assert needs_disconnect_before_connect("usb", "ble") is True
    assert needs_disconnect_before_connect("ble", "usb") is True


def test_should_clear_session_on_usb_loss():
    # Odlaczenie kabla kasuje tylko sesje USB.
    assert should_clear_session_on_usb_loss("usb", "usb") is True
    assert should_clear_session_on_usb_loss("ble", "ble") is False
    assert should_clear_session_on_usb_loss("ble", "usb") is True
    assert should_clear_session_on_usb_loss("usb", None) is False
    assert should_clear_session_on_usb_loss("usb", "ble") is False


def _state(mc=None, mt=None, transport=None):
    return SimpleNamespace(
        mc=mc, mt=mt, _loop=None, _mc_transport=transport,
        log=lambda *a: None,
    )


def test_disconnect_session_usb_mock():
    mc = Mock()
    mc.disconnect.return_value = Mock()  # nie-korutyna: mock bez petli
    st = _state(mc=mc, transport="usb")
    assert disconnect_session(st) is True
    mc.disconnect.assert_called_once()
    assert st.mc is None
    assert st._mc_transport is None


def test_disconnect_session_ble_mock_before_connect():
    # Scenariusz z hipotezy: aktywna sesja USB, laczymy BLE —
    # najpierw rozlaczamy USB, dopiero potem create_ble.
    mc = Mock()
    st = _state(mc=mc, transport="usb")
    assert needs_disconnect_before_connect(st._mc_transport, "ble") is True
    assert disconnect_session(st) is True
    assert st.mc is None
    assert st._mc_transport is None


def test_disconnect_session_disconnect_error_is_swallowed():
    mc = Mock()
    mc.disconnect.side_effect = RuntimeError("boom")
    st = _state(mc=mc, transport="ble")
    assert disconnect_session(st) is True
    assert st.mc is None
    assert st._mc_transport is None


def test_disconnect_session_nothing_connected():
    st = _state(transport=None)
    assert disconnect_session(st) is False
    assert st.mc is None
    assert st._mc_transport is None


def test_disconnect_session_clears_meshtastic_too():
    st = _state(mt=Mock(), transport="usb")
    assert disconnect_session(st) is True
    assert st.mt is None
    assert st._mc_transport is None
