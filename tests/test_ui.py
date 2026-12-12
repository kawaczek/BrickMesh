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
    ble_scan_label,
    ble_scan_window,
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


def test_ble_scan_label_meshcore_radio_vs_unknown():
    assert ble_scan_label("XIAO S3", True) == "XIAO S3"
    assert ble_scan_label("XIAO S3", False) == "XIAO S3"
    assert ble_scan_label("Unknown", True) == "MeshCore radio"
    assert ble_scan_label(None, True) == "MeshCore radio"
    assert ble_scan_label("", True) == "MeshCore radio"
    assert ble_scan_label("Unknown", False) == "Unknown"
    assert ble_scan_label(None, False) == "Unknown"


def test_ble_scan_window_first_page_and_scrolling():
    devs = [(f"D{i}", f"A{i}", -50 - i, False) for i in range(12)]
    start, shown = ble_scan_window(devs, 0)
    assert start == 0 and len(shown) == 8 and shown[0][0] == "D0"
    start, shown = ble_scan_window(devs, 11)
    assert start == 4 and len(shown) == 8 and shown[-1][0] == "D11"
    start, shown = ble_scan_window(devs, 5)
    assert start == 0 and shown[-1][0] == "D7"
    assert ble_scan_window([], 0) == (0, [])
    assert ble_scan_window(devs[:3], 2) == (0, devs[:3])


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
        "Show My QR",
        "Traceroute",
        "Pending",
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
        "Show My QR",
        "Traceroute",
        "Pending",
    ]


def test_chat_context_hint_chat_content():
    assert chat_context_hint(_app(tab_idx=1, focus="content")) == (
        "[A] Send  [Right] Contacts  [X/Y] Win  [Menu] Home"
    )


def test_chat_context_hint_chat_nicklist():
    assert chat_context_hint(_app(tab_idx=1, focus="nicklist")) == (
        "[A] Open  [Y] Contact Menu  [Sel] Trace  [Menu] Home"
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
    for tab in (0, 4, 5, 7):
        assert chat_context_hint(_app(tab_idx=tab)) == (
            "[A] OK  [B] Back  [Menu] Home  [Sel+Start] Exit"
        )


def test_chat_context_hint_settings_mentions_screensaver():
    assert chat_context_hint(_app(tab_idx=6)) == (
        "[A] OK  [B] Back  [Wygaszacz: Ustawienia]"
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
    assert home_tile_label(HOME_TILES[6], "PL") == "Ustawienia"
    # "O aplikacji" nie jest kafelkiem ekranu glownego — jest na
    # dole Ustawien (pod-ekran about_view).
    assert all(t["label_pl"] != "O aplikacji" for t in HOME_TILES)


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
    assert home_tile_status(app, HOME_TILES[6]) == ""  # Ustawienia bez statusu
    assert home_tile_status(app, HOME_TILES[7]) == "3 wpisów"  # Konsola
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


# --- Ogolna siatka kafelkow (ujednolicenie UI) ---------------------------


def test_grid_rects_matches_home_rects():
    from brickmesh_ui import grid_rects, home_tile_rects

    assert grid_rects(14, 68, 1024 - 28, 768 - 144, 8, cols=3) == home_tile_rects(1024, 768)
    assert grid_rects(0, 0, 100, 100, 0) == []
    assert len(grid_rects(0, 0, 300, 200, 1, cols=3)) == 1


def test_grid_rects_no_overlap_and_inside():
    from brickmesh_ui import grid_rects

    rects = grid_rects(14, 68, 996, 624, 13, cols=4, gap=12)
    assert len(rects) == 13
    for x, y, w, h in rects:
        assert 14 <= x and x + w <= 14 + 996
        assert 68 <= y and y + h <= 68 + 624
    for i, (x1, y1, w1, h1) in enumerate(rects):
        for x2, y2, w2, h2 in rects[i + 1:]:
            assert x1 + w1 <= x2 or x2 + w2 <= x1 or y1 + h1 <= y2 or y2 + h2 <= y1


def test_grid_move_edges_and_snap():
    from brickmesh_ui import grid_move

    assert grid_move(0, 1, 0, 8, cols=3) == 1
    assert grid_move(0, -1, 0, 8, cols=3) == 0
    assert grid_move(2, 1, 0, 8, cols=3) == 2
    assert grid_move(5, 0, 1, 8, cols=3) == 7  # doskakuje do ostatniego
    assert grid_move(7, 0, 1, 8, cols=3) == 7
    assert grid_move(0, 0, 0, 0, cols=3) == 0
    assert grid_move(12, 0, 0, 13, cols=4) == 12


def test_home_idx_for_tab():
    from brickmesh_ui import HOME_TILES, home_idx_for_tab

    for i, tile in enumerate(HOME_TILES):
        assert home_idx_for_tab(tile["tab"]) == i
    assert home_idx_for_tab(99) == 0


def _settings_app(**kw):
    base = dict(
        protocol="MeshCore",
        preset_idx=0,
        lang="EN",
        font_delta=0,
        flood_scope="",
        path_hash_mode=0,
        manual_add_contacts=None,
        xiao_status={"name": "BrickMesh"},
    )
    base.update(kw)
    return _app(**base)


def test_device_tiles_order_and_ble():
    from brickmesh_ui import device_tiles

    tiles = device_tiles(_app(ble_devices=[]))
    # Tylko polaczenie: tryb USB/BLE, Connect/Disconnect, Scan BLE,
    # XIAO Status, Reboot. Broadcast Advert przeniesiony do Radia.
    assert [t["label"] for t in tiles] == [
        "Tryb: USB", "Tryb: BLE", "Connect", "Disconnect",
        "Scan BLE", "XIAO Status", "Reboot XIAO",
    ]
    assert tiles[4]["status"] == "0 found"
    # Wyniki skanu BLE NIE robia kafelkow — zostaja w okienku
    # skanowania. Nawet przy 3 znalezionych urzadzeniach jest
    # dalej tylko 7 stalych kafelkow, a "Scan BLE" liczy znaleziska.
    tiles = device_tiles(_app(ble_devices=[
        ("XIAO-A", "AA:BB", -51, True),
        ("XIAO-B", "CC:DD", -80, False),
        ("Unknown", "EE:FF", -60, True),
    ]))
    assert len(tiles) == 7
    assert tiles[4]["status"] == "3 found"
    assert tiles[2]["status"] == "USB"
    tiles = device_tiles(_app(ble_devices=[], connection_mode="ble"))
    assert tiles[0]["status"] == "[A] wybierz"
    assert tiles[1]["status"] == "wybrany"
    assert tiles[2]["status"] == "BLE · skan"


def test_settings_tiles_meshcore_app_only():
    from brickmesh_ui import settings_tiles

    tiles = settings_tiles(_settings_app())
    assert len(tiles) == 10
    # Tylko aplikacja: jezyk, czcionka, nazwa wezla, manual add,
    # wygaszacz (czas + wygasz teraz), zaleznosci, aktualizacje
    # i na dole "O aplikacji". Radio i wybor trybu polaczenia
    # sa w osobnych zakladkach.
    assert [t["label"] for t in tiles] == [
        "Language", "Font Size", "Node Name", "Manual Add",
        "Wygaszacz", "Wygasz ekran",
        "Install Dependencies", "Update BrickMesh", "Pobierz betę",
        "O aplikacji",
    ]
    assert tiles[-1]["label"] == "O aplikacji"
    assert tiles[2]["status"] == "BrickMesh"
    assert tiles[3]["status"] == "Contacts: ?"
    assert "Tryb: USB" not in [t["label"] for t in tiles]
    assert "Radio Preset" not in [t["label"] for t in tiles]


def test_connection_pill_shows_mode_and_state():
    from brickmesh_ui import connection_pill

    # BLE + polaczony.
    p = connection_pill(_app(connection_mode="ble", busy=False, mc=object(), mt=None))
    assert p["label"] == "BLE · Connected"
    assert p["icon"] == "ble"
    assert p["color"] == "accent"
    # USB + zajety (Busy wazniejsze niz Connected).
    p = connection_pill(_app(connection_mode="usb", busy=True, mc=object(), mt=None))
    assert p["label"] == "USB · Busy"
    assert p["color"] == "warn"
    # Nic nie podlaczone.
    p = connection_pill(_app(connection_mode="usb", busy=False, mc=None, mt=None))
    assert p["label"] == "USB · Disconnected"
    assert p["icon"] == "device"
    assert p["color"] == "error"


def test_connection_pill_icon_follows_actual_transport():
    from brickmesh_ui import connection_pill

    # Aktywna sesja BLE wygrywa z zapisanym trybem USB: znaczek BT
    # ma znaczyc "jestem po BT", a nie "wybralem tryb".
    p = connection_pill(_app(connection_mode="usb", _mc_transport="ble",
                             busy=False, mc=object(), mt=None))
    assert p["icon"] == "ble" and p["label"] == "BLE · Connected"
    # I odwrotnie: sesja USB przy zapisanym trybie BLE -> wtyczka.
    p = connection_pill(_app(connection_mode="ble", _mc_transport="usb",
                             busy=False, mc=object(), mt=None))
    assert p["icon"] == "device" and p["label"] == "USB · Connected"
    # Bez sesji (Busy/OFFLINE): ikona wybranego trybu.
    p = connection_pill(_app(connection_mode="ble", _mc_transport=None,
                             busy=True, mc=None, mt=None))
    assert p["icon"] == "ble" and p["label"] == "BLE · Busy"


class _FakeSurf:
    def __init__(self, w=80, h=16):
        self._w, self._h = w, h
        self.blits = []

    def get_width(self):
        return self._w

    def get_height(self):
        return self._h

    def get_size(self):
        return (1024, 768)

    def blit(self, surf, pos):
        self.blits.append((surf, pos))


class _FakeFont:
    def render(self, text, _aa, _color):
        return _FakeSurf(w=max(10, len(str(text)) * 8), h=16)


def _fake_pygame(calls):
    draw = SimpleNamespace(
        rect=lambda *a, **k: calls.append(("rect", a)),
        line=lambda *a, **k: calls.append(("line", a)),
        lines=lambda *a, **k: calls.append(("lines", a)),
        polygon=lambda *a, **k: calls.append(("polygon", a)),
        circle=lambda *a, **k: calls.append(("circle", a)),
    )
    return SimpleNamespace(draw=draw)


def test_header_and_device_pill_draw_bluetooth_icon():
    import brickmesh_ui
    from brickmesh_ui import draw_connection_pill, draw_header

    calls = []
    orig = brickmesh_ui.pygame
    brickmesh_ui.pygame = _fake_pygame(calls)
    try:
        app = _app(
            protocol="MeshCore", lang="PL", tab_idx=0, busy=False,
            mc=object(), mt=None, connection_mode="ble",
            _mc_transport="ble", screen=_FakeSurf(),
            font_sm=_FakeFont(), font_md=_FakeFont(),
            _get_battery_pct=lambda: 90,
        )
        # Gorna pigulka CONNECTED (kazda zakladka): runa BT to
        # 1 pion (line) + 2 przekatne (lines) obok napisu.
        draw_header(app, 1024)
        kinds = [c[0] for c in calls]
        assert kinds.count("line") >= 1 and kinds.count("lines") == 2
        # Pigulka w Urzadzeniu: ta sama runa, wieksza.
        calls.clear()
        assert draw_connection_pill(app, 30, 100) == 36
        kinds = [c[0] for c in calls]
        assert kinds.count("line") >= 1 and kinds.count("lines") == 2
        # Sesja USB: wtyczka (prostokat + bolce), bez runy BT.
        app._mc_transport = "usb"
        app.connection_mode = "usb"
        calls.clear()
        draw_header(app, 1024)
        kinds = [c[0] for c in calls]
        assert "lines" not in kinds
    finally:
        brickmesh_ui.pygame = orig


def test_settings_tiles_meshtastic_app_only():
    from brickmesh_ui import settings_tiles

    tiles = settings_tiles(_settings_app(protocol="Meshtastic"))
    assert len(tiles) == 8
    assert [t["label"] for t in tiles] == [
        "Language", "Font Size",
        "Wygaszacz", "Wygasz ekran",
        "Install Dependencies", "Update BrickMesh", "Pobierz betę",
        "O aplikacji",
    ]
    assert tiles[-1]["label"] == "O aplikacji"


def test_flash_tiles_actions_and_catalog():
    from brickmesh_ui import flash_tiles

    tiles = flash_tiles(_app(chat_target=None, catalog=[]))
    # Tylko flash: odswiezenie katalogu. Range Test przeniesiony
    # do Radia, Traceroute do Wezlow, "Login to Room" usuniety
    # wczesniej (duplikat z menu kontaktu / /login).
    assert [t["label"] for t in tiles] == ["Refresh Firmware"]
    tiles = flash_tiles(_app(
        chat_target=("Alice", "aa11"),
        catalog=[{"name": "Xiao_S3_WIO_v1.bin", "filename": "nie-ma-takiego.bin"}],
    ))
    assert len(tiles) == 2
    assert tiles[0]["label"] == "Refresh Firmware"
    assert tiles[1]["status"] == "[WIFI]"


def test_preset_tiles_match_radio_presets():
    from brickmesh_ui import RADIO_PRESETS, preset_tiles

    tiles = preset_tiles()
    assert len(tiles) == len(RADIO_PRESETS) == 4
    assert [t["label"] for t in tiles] == [p[0] for p in RADIO_PRESETS]
    assert tiles[0]["status"] == "869.618 MHz · BW62.5 SF8 CR8"


def test_contact_menu_tiles_six_in_order():
    from brickmesh_ui import CONTACT_MENU_TILES

    assert [t["label"] for t in CONTACT_MENU_TILES] == [
        "Open Chat / DM", "Traceroute", "Show on Map",
        "Login to Room", "Reset Path", "Close",
    ]


def test_pending_tiles_split_label_and_status():
    from brickmesh_ui import pending_tiles

    pk = "ab12cd" * 8
    app = _app(pending_contacts={
        "k1": {"name": "Alice", "public_key": pk, "type": 1},
        "k2": {"name": "Bob", "public_key": "ff" * 32, "type": 3},
    })
    tiles = pending_tiles(app)
    assert len(tiles) == 2
    assert tiles[0]["label"] == "Alice (ab12cd)"
    assert tiles[0]["status"] == "użytkownik"
    assert tiles[1]["label"] == "Bob (ffffff)"
    assert tiles[1]["status"] == "pokój"
    assert tiles[0]["icon"] is None
    assert pending_tiles(_app(pending_contacts={})) == []
