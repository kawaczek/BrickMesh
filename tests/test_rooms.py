"""Testy jednostkowe dla brickmesh_rooms.py (pokoje MeshCore).

Tylko czyste asserty, bez sprzętu i sieci. Plik z hasłami testowany
na pliku tymczasowym w /tmp.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_rooms import (
    RoomLoginState,
    RoomPasswordStore,
    login_outcome_text,
    parse_login_success,
    room_post_precheck,
)

ROOM_KEY = "d83f4f3b3fe9712e8039c6ef457d62d5984a5c44e8650a2719eb4743e52ac465"


def test_parse_login_success_admin():
    can_write, is_admin, perms = parse_login_success(
        {"permissions": 1, "is_admin": True}
    )
    assert can_write is True
    assert is_admin is True
    assert perms == 1


def test_parse_login_success_guest_can_write():
    can_write, is_admin, perms = parse_login_success(
        {"permissions": 2, "is_admin": False}
    )
    assert can_write is True
    assert is_admin is False


def test_parse_login_success_read_only():
    can_write, is_admin, perms = parse_login_success(
        {"permissions": 0, "is_admin": False}
    )
    assert can_write is False
    assert perms == 0


def test_parse_login_success_no_payload_assumes_write():
    can_write, is_admin, perms = parse_login_success({})
    assert can_write is True
    assert perms is None


def test_room_login_state_success_and_write():
    st = RoomLoginState()
    assert not st.is_logged_in(ROOM_KEY)
    st.mark_success(ROOM_KEY, {"permissions": 2, "is_admin": False})
    assert st.is_logged_in(ROOM_KEY)
    assert st.can_write(ROOM_KEY)
    assert st.outcome(ROOM_KEY) == "success"
    assert room_post_precheck(st, ROOM_KEY, "#Pokój") is None


def test_room_login_state_read_only_blocks_post():
    st = RoomLoginState()
    st.mark_success(ROOM_KEY, {"permissions": 0, "is_admin": False})
    assert st.is_logged_in(ROOM_KEY)
    assert not st.can_write(ROOM_KEY)
    warn = room_post_precheck(st, ROOM_KEY, "#Pokój")
    assert warn and "odczytu" in warn


def test_room_post_precheck_not_logged_in():
    st = RoomLoginState()
    warn = room_post_precheck(st, ROOM_KEY, "#Pokój")
    assert warn and "login" in warn.lower()


def test_room_login_failed():
    st = RoomLoginState()
    st.mark_failed(ROOM_KEY)
    assert not st.is_logged_in(ROOM_KEY)
    assert st.outcome(ROOM_KEY) == "failed"
    assert room_post_precheck(st, ROOM_KEY, "#Pokój") is not None


def test_room_login_timeout_keeps_previous_session():
    st = RoomLoginState()
    st.mark_success(ROOM_KEY, {"permissions": 2})
    st.mark_timeout(ROOM_KEY)
    # Timeout != pewna porażka: wcześniejsza sesja zostaje.
    assert st.is_logged_in(ROOM_KEY)
    assert st.outcome(ROOM_KEY) == "timeout"


def test_room_login_timeout_without_session():
    st = RoomLoginState()
    st.mark_timeout(ROOM_KEY)
    assert not st.is_logged_in(ROOM_KEY)
    assert st.outcome(ROOM_KEY) == "timeout"


def test_login_outcome_texts():
    assert "TYLKO DO ODCZYTU" in login_outcome_text(
        "success", "#Pokój", can_write=False, permissions=0
    )
    assert "Możesz pisać" in login_outcome_text(
        "success", "#Pokój", can_write=True, permissions=2
    )
    assert "złe hasło" in login_outcome_text("failed", "#Pokój")
    t = login_outcome_text("timeout", "#Pokój")
    assert "timeout" in t.lower()
    assert "NIE znaczy" in t


def test_room_password_store_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "room_passwords.json")
        store = RoomPasswordStore(path)
        assert store.get(ROOM_KEY) is None
        assert store.set(ROOM_KEY, "tajne123")
        assert store.get(ROOM_KEY) == "tajne123"
        # Klucz case-insensitive, odczyt z nowego obiektu z pliku.
        store2 = RoomPasswordStore(path)
        assert store2.get(ROOM_KEY.upper()) == "tajne123"
        store2.forget(ROOM_KEY)
        assert store2.get(ROOM_KEY) is None


def test_room_password_store_bad_file_is_empty():
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "room_passwords.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("to nie jest json {")
        store = RoomPasswordStore(path)
        assert store.get(ROOM_KEY) is None
