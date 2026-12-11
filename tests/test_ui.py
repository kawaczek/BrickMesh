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


# --- Ekran glowny (home): siatka kafelkow -------------------------------


def test_home_tiles_cover_all_tabs_once():
    from brickmesh_ui import HOME_TILES

    assert len(HOME_TILES) == 8
    assert sorted(t["tab"] for t in HOME_TILES) == list(range(8))
    assert HOME_TILES[0]["tab"] == 1  # Czat pierwszy
    assert all(t["icon"] and t["label_en"] and t["label_pl"] for t in HOME_TILES)


def test_home_tile_label_pl_en():
    from brickmesh_ui import HOME_TILES, home_tile_label

    assert home_tile_label(HOME_TILES[0], "PL") == "Czat"
    assert home_tile_label(HOME_TILES[0], "EN") == "Chat"
    assert home_tile_label(HOME_TILES[1], "PL") == "Węzły"
    assert home_tile_label(HOME_TILES[7], "PL") == "O aplikacji"


def test_home_tile_rects_grid_1024x768():
    from brickmesh_ui import home_tile_rects

    rects = home_tile_rects(1024, 768)
    assert len(rects) == 8
    # wszystkie w obrebie ekranu, bez nakladania sie
    for x, y, w, h in rects:
        assert x >= 14 and y >= 68
        assert x + w <= 1024 - 14 and y + h <= 768 - 76
        assert w > 200 and h > 100
    for i, (x1, y1, w1, h1) in enumerate(rects):
        for x2, y2, w2, h2 in rects[i + 1:]:
            assert x1 + w1 <= x2 or x2 + w2 <= x1 or y1 + h1 <= y2 or y2 + h2 <= y1
    # 3 kolumny: wiersz 0 to indeksy 0,1,2; wiersz 2 to 6,7
    assert rects[0][1] == rects[1][1] == rects[2][1]
    assert rects[0][0] < rects[1][0] < rects[2][0]
    assert rects[6][1] == rects[7][1] > rects[3][1]


def test_home_move_basic():
    from brickmesh_ui import home_move

    assert home_move(0, 1, 0) == 1
    assert home_move(1, 1, 0) == 2
    assert home_move(4, 0, 1) == 7
    assert home_move(7, 0, -1) == 4
    assert home_move(0, 0, 1) == 3
    assert home_move(6, 0, -1) == 3


def test_home_move_clamps_at_edges():
    from brickmesh_ui import home_move

    assert home_move(0, -1, 0) == 0  # lewa krawedz
    assert home_move(0, 0, -1) == 0  # gorna krawedz
    assert home_move(2, 1, 0) == 2  # prawa krawedz wiersza
    assert home_move(7, 1, 0) == 7  # ostatni kafelek
    assert home_move(7, 0, 1) == 7  # dolna krawedz
    assert home_move(6, -1, 0) == 6  # lewa krawedz wiersza 2


def test_home_move_snaps_to_last_tile_in_row():
    from brickmesh_ui import home_move

    # wiersz 2 ma tylko 2 kafelki (6, 7); zejscie z 5 laduje na 7
    assert home_move(5, 0, 1) == 7
    assert home_move(2, 0, 2) == 7
    assert home_move(4, 0, 1) == 7


def test_home_tile_status_chat_unread():
    from brickmesh_ui import HOME_TILES, home_tile_status

    app = _app(unread_dm={"Alice": 2, "#Public": 1}, lang="PL")
    assert home_tile_status(app, HOME_TILES[0]) == "3 nowe"
    assert home_tile_status(_app(unread_dm={}, lang="PL"), HOME_TILES[0]) == "Brak nowych"
    assert home_tile_status(_app(unread_dm={"Bob": 1}), HOME_TILES[0]) == "1 new"


def test_home_tile_status_nodes_device_radio():
    from brickmesh_ui import HOME_TILES, home_tile_status

    app = _app(
        nodes_list=["A", "B", "C"],
        xiao_status={"name": "FGW-TEST"},
        protocol="MeshCore",
        map_zoom=12,
        catalog=[1, 2],
        logs=["l1", "l2", "l3"],
        lang="PL",
    )
    assert home_tile_status(app, HOME_TILES[1]) == "3 węzłów"
    assert home_tile_status(app, HOME_TILES[3]) == "FGW-TEST"
    assert home_tile_status(app, HOME_TILES[2]) == "Zoom 12"
    assert home_tile_status(app, HOME_TILES[4]) == "MeshCore"
    assert home_tile_status(app, HOME_TILES[5]) == "2 firmware"
    assert home_tile_status(app, HOME_TILES[6]) == "3 wpisów"
    assert home_tile_status(app, HOME_TILES[7]) == ""
    assert home_tile_status(_app(xiao_status={"name": "--"}), HOME_TILES[3]) == "No radio"


def test_home_enter_sets_tab_and_state():
    from brickmesh_ui import HOME_TILES, home_enter

    app = _app(show_home=True, home_idx=2, tab_idx=1, selected_idx=5, focus="nicklist")
    assert home_enter(app) == HOME_TILES[2]["tab"] == 3
    assert app.show_home is False
    assert app.tab_idx == 3
    assert app.selected_idx == 0
    assert app.focus == "content"


def test_chat_context_hint_home():
    assert chat_context_hint(_app(show_home=True)) == (
        "[A] Open  [D-pad] Choose  [Sel+Start] Exit"
    )
