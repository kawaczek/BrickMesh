"""Testy jednostkowe dla brickmesh_ui.py (krok 8 modularizacji).

Tylko czyste pomocniki bez pygame: osk_rows, nicklist_items,
nodes_tab_items, chat_context_hint. Reszta modulu (draw, handle_*,
draw_osk) wymaga pygame i jest weryfikowana harnessem rownowaznosci
(/tmp/equiv_check.py) porownujacym stary i nowy kod na falszywym pygame.
Uruchomienie:
    python3 -m pytest tests/test_ui.py
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_ui import (
    OSK_ROWS_LOWER,
    OSK_ROWS_UPPER,
    chat_context_hint,
    nicklist_items,
    nodes_tab_items,
    osk_rows,
)


def _app(**kw):
    app = SimpleNamespace(
        nodes_list=[],
        xiao_status={"name": "BrickMesh"},
        tab_idx=0,
        focus="content",
    )
    for k, v in kw.items():
        setattr(app, k, v)
    return app


def test_osk_rows_lower_by_default():
    assert osk_rows(False) is OSK_ROWS_LOWER
    assert osk_rows(False)[0] == list("1234567890")
    assert osk_rows(False)[-1] == ["SHIFT", "SPACE", "DEL", "SEND", "CLOSE"]


def test_osk_rows_upper_with_shift():
    assert osk_rows(True) is OSK_ROWS_UPPER
    assert osk_rows(True)[0] == list("!@#$%^&*()")
    assert osk_rows(True)[-1] == ["shift", "SPACE", "DEL", "SEND", "CLOSE"]


def test_nicklist_items_empty_nodes():
    assert nicklist_items(_app()) == ["Status", "#Public (Ch 0)", "@BrickMesh (You)"]


def test_nicklist_items_with_nodes_and_name():
    app = _app(nodes_list=["FGW-JNC1-RPT", "Alice"], xiao_status={"name": "MyNode"})
    assert nicklist_items(app) == [
        "Status",
        "#Public (Ch 0)",
        "FGW-JNC1-RPT",
        "Alice",
        "@MyNode (You)",
    ]


def test_nodes_tab_items_empty_nodes():
    assert nodes_tab_items(_app()) == [
        "Channel 0: Public",
        "Refresh",
        "Import",
        "Add",
        "Export",
    ]


def test_nodes_tab_items_with_nodes():
    app = _app(nodes_list=["NodeA", "NodeB"])
    assert nodes_tab_items(app) == [
        "Channel 0: Public",
        "NodeA",
        "NodeB",
        "Refresh",
        "Import",
        "Add",
        "Export",
    ]


def test_chat_context_hint_chat_content():
    assert chat_context_hint(_app(tab_idx=1, focus="content")) == (
        "[A] Send  [Right] Contacts  [X/Y] Win  [Menu] Tabs"
    )


def test_chat_context_hint_chat_nicklist():
    assert chat_context_hint(_app(tab_idx=1, focus="nicklist")) == (
        "[A] Open  [Y] Contact Menu  [Sel] Trace  [Menu] Tabs"
    )


def test_chat_context_hint_nodes():
    assert chat_context_hint(_app(tab_idx=2)) == (
        "[A] DM  [X] Refresh  [Y] Map  [Sel] Trace  [B] Back"
    )


def test_chat_context_hint_map():
    assert chat_context_hint(_app(tab_idx=3)) == (
        "[A] Cache  [X/Y] Zoom  [Start] Set Pos  [B] Back"
    )


def test_chat_context_hint_other_tabs():
    for tab in (0, 4, 5, 6, 7):
        assert chat_context_hint(_app(tab_idx=tab)) == (
            "[A] OK  [B] Back  [Menu] Tabs  [Sel+Start] Exit"
        )
