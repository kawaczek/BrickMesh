"""Testy monitu o hasło do pokoju, podpowiedzi w UI i L1/R1.

- Pokój (typ 3) bez logowania -> monit o hasło (OSK room_pw),
  pokój zalogowany -> brak monitu, kanał/DM -> brak monitu.
- osk_suggestions(): podpowiedzi w czacie, brak w trybach hasła/PIN-u.
- switch_tab / cycle_chat_window: L1/R1.
Uruchomienie: prosty runner wołający test_* (brak pytest).
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_rooms import RoomLoginState
from brickmesh_ui import (
    apply_osk_suggestion,
    cycle_chat_window,
    cycle_osk_suggestion,
    osk_suggestions,
    room_login_prompt_needed,
    set_chat_target,
    switch_tab,
)


ROOM_PK = "aa" * 32
USER_PK = "bb" * 32


def _app(**kw):
    app = SimpleNamespace(
        chat_channels=["Status", "#Public"],
        unread_dm={},
        tab_idx=1,
        focus="content",
        selected_idx=0,
        status_view=False,
        chat_target=None,
        node_targets={"Room1": ("Room1", ROOM_PK), "Alice": ("Alice", USER_PK)},
        nodes_list=["Room1", "Alice"],
        contact_types={ROOM_PK: 3, USER_PK: 1},
        room_logins=RoomLoginState(),
        messages=["[12-11 20:00] <You> cześć, jak zasięg?"],
        draft_text="",
        osk_mode="msg",
        osk_open=False,
        osk_row=0,
        osk_col=0,
        sugg_idx=0,
        show_home=False,
        logs=[],
    )
    app.log = lambda text: app.logs.append(text)
    for k, v in kw.items():
        setattr(app, k, v)
    return app


# --- Monit o hasło do pokoju ----------------------------------------------


def test_room_prompt_needed_only_for_unlogged_room():
    app = _app()
    assert room_login_prompt_needed(app, ROOM_PK) is True
    assert room_login_prompt_needed(app, USER_PK) is False
    assert room_login_prompt_needed(app, "unknown") is False


def test_room_prompt_not_needed_when_logged_in():
    app = _app()
    app.room_logins.mark_success(ROOM_PK, {"permissions": 2})
    assert room_login_prompt_needed(app, ROOM_PK) is False


def test_set_chat_target_room_opens_password_prompt():
    app = _app()
    assert set_chat_target(app, "Room1", ROOM_PK) is False
    assert app.chat_target == ("Room1", ROOM_PK)
    assert app.osk_open is True
    assert app.osk_mode == "room_pw"
    assert app.draft_text == ""


def test_set_chat_target_room_logged_in_no_prompt():
    app = _app()
    app.room_logins.mark_success(ROOM_PK, {"permissions": 2})
    assert set_chat_target(app, "Room1", ROOM_PK) is True
    assert app.chat_target == ("Room1", ROOM_PK)
    assert app.osk_open is False


def test_set_chat_target_dm_no_prompt():
    app = _app()
    assert set_chat_target(app, "Alice", USER_PK) is True
    assert app.chat_target == ("Alice", USER_PK)
    assert app.osk_open is False
    assert app.tab_idx == 1
    assert "Alice" in app.chat_channels


def test_set_chat_target_no_room_state_no_prompt():
    # Atrapa bez room_logins / contact_types: zachowanie jak dotąd.
    app = SimpleNamespace(
        chat_channels=["Status", "#Public"], unread_dm={}, tab_idx=2,
        focus="content", selected_idx=0, logs=[],
    )
    app.log = lambda text: app.logs.append(text)
    assert set_chat_target(app, "Room1", ROOM_PK) is True
    assert app.chat_target == ("Room1", ROOM_PK)


# --- Podpowiedzi w UI ------------------------------------------------------


def test_osk_suggestions_from_own_messages():
    app = _app(draft_text="cz")
    out = osk_suggestions(app)
    assert "cześć" in out


def test_osk_suggestions_contacts():
    app = _app(draft_text="ro")
    assert "Room1" in osk_suggestions(app)


def test_osk_suggestions_commands():
    app = _app(draft_text="/p")
    assert osk_suggestions(app) == ["/ping"]


def test_osk_suggestions_none_for_password_and_pin():
    assert osk_suggestions(_app(osk_mode="room_pw", draft_text="he")) == []
    assert osk_suggestions(_app(osk_mode="ble_pin", draft_text="12")) == []


def test_osk_suggestion_cycle_and_apply():
    app = _app(draft_text="cz")
    suggs = osk_suggestions(app)
    assert suggs
    assert cycle_osk_suggestion(app) == 1 % len(suggs)
    assert apply_osk_suggestion(app) is True
    assert app.draft_text == suggs[1 % len(suggs)] + " "
    assert app.sugg_idx == 0


def test_osk_suggestion_apply_none_when_empty():
    app = _app(draft_text="")
    assert apply_osk_suggestion(app) is False
    assert cycle_osk_suggestion(app) == 0


# --- L1/R1 -----------------------------------------------------------------


def test_switch_tab_cycles():
    app = _app(tab_idx=0)
    assert switch_tab(app, 1) == 1
    assert switch_tab(app, -1) == 0
    app.tab_idx = 7
    assert switch_tab(app, 1) == 0
    assert app.selected_idx == 0
    assert app.show_home is False


def test_cycle_chat_window_forward_and_back():
    app = _app(chat_channels=["Status", "#Public", "Alice"])
    assert cycle_chat_window(app, 1) == "Alice"
    assert app.chat_target == ("Alice", USER_PK)
    assert cycle_chat_window(app, 1) == "Status"
    assert app.chat_target is None
    assert cycle_chat_window(app, -1) == "Alice"


def test_cycle_chat_window_room_opens_prompt():
    app = _app(chat_channels=["Status", "#Public", "Room1"])
    assert cycle_chat_window(app, 1) == "Room1"
    assert app.osk_open is True
    assert app.osk_mode == "room_pw"
