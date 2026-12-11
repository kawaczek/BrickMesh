"""Testy docelowego ukladu menu BrickMesh (przebudowa 2026-12-11).

Jedna sekcja = jeden temat. Kazdy kafelek we wlasciwej sekcji,
zaden w zlej, brak duplikatow Broadcast Advert / Range Test /
Traceroute (poza sekcja Wezlow) / Login to Room. Dodatkowo
handle_action jest sprawdzany na atrapach aplikacji, zeby indeksy
kafelkow zgadzaly sie z akcjami (lekcja z bledu w Nodes).
Uruchomienie: prosty runner wolajacy test_* (brak pytest).
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_nodes import nodes_items
from brickmesh_ui import (
    CONTACT_MENU_TILES,
    HOME_TILES,
    SHORT_TABS_PL,
    TABS,
    device_tiles,
    flash_tiles,
    handle_action,
    handle_nav,
    home_tile_label,
    nodes_tab_items,
    radio_tiles,
    settings_tiles,
)


def _app(**kw):
    app = SimpleNamespace(
        nodes_list=[],
        xiao_status={"name": "BrickMesh"},
        tab_idx=0,
        focus="content",
        lang="EN",
        protocol="MeshCore",
        preset_idx=0,
        font_delta=0,
        flood_scope="",
        path_hash_mode=0,
        manual_add_contacts=None,
        connection_mode="usb",
        ble_devices=[],
        catalog=[],
        chat_target=None,
        pending_contacts={},
        pending_view=False,
        about_view=False,
        mc=None,
        mt=None,
        busy=False,
        selected_idx=0,
    )
    for k, v in kw.items():
        setattr(app, k, v)
    return app


def _labels(tiles):
    return [t["label"] for t in tiles]


# --- Ekran glowny i numeracja tabow ---------------------------------------


def test_home_tiles_target_layout():
    assert len(HOME_TILES) == 8
    assert [home_tile_label(t, "PL") for t in HOME_TILES] == [
        "Czat", "Węzły", "Mapa", "Urządzenie",
        "Radio", "Firmware", "Ustawienia", "Konsola",
    ]
    assert [t["tab"] for t in HOME_TILES] == [1, 2, 3, 0, 4, 5, 6, 7]
    assert sorted(t["tab"] for t in HOME_TILES) == list(range(8))
    assert "O aplikacji" not in [home_tile_label(t, "PL") for t in HOME_TILES]


def test_tabs_numbering_radio_and_settings_separate():
    assert len(TABS) == 8
    assert TABS[4] == "Radio"
    assert TABS[5] == "Firmware"
    assert TABS[6] == "App Settings"
    assert TABS[7] == "Console Logs"
    assert SHORT_TABS_PL[4] == "Radio"
    assert SHORT_TABS_PL[5] == "Firmware"
    assert SHORT_TABS_PL[6] == "Ustawienia"
    assert SHORT_TABS_PL[7] == "Konsola"
    assert "About" not in TABS
    assert "Radio & Settings" not in TABS
    assert "Flash & Range" not in TABS


# --- Zawartosc sekcji ------------------------------------------------------


def test_device_tiles_only_connection():
    tiles = device_tiles(_app())
    assert _labels(tiles) == [
        "Tryb: USB", "Tryb: BLE", "Connect", "Disconnect",
        "Scan BLE", "XIAO Status", "Reboot XIAO",
    ]
    assert "Broadcast Advert" not in _labels(tiles)
    assert "Range Test" not in _labels(tiles)
    assert "Traceroute" not in _labels(tiles)


def test_radio_tiles_meshcore():
    tiles = radio_tiles(_app())
    assert _labels(tiles) == [
        "Radio Preset", "Radio Manual", "Save Preset",
        "Flood Scope", "Path Hash", "Protocol",
        "Broadcast Advert", "Range Test",
    ]
    assert "Traceroute" not in _labels(tiles)
    assert "Refresh Firmware" not in _labels(tiles)
    assert "Tryb: USB" not in _labels(tiles)


def test_radio_tiles_meshtastic():
    tiles = radio_tiles(_app(protocol="Meshtastic"))
    assert _labels(tiles) == ["Set Region", "Set Modem", "Protocol"]
    assert "Broadcast Advert" not in _labels(tiles)
    assert "Range Test" not in _labels(tiles)


def test_settings_tiles_app_only():
    tiles = settings_tiles(_app())
    assert _labels(tiles) == [
        "Language", "Font Size", "Node Name", "Manual Add",
        "Wygaszacz", "Wygasz ekran",
        "Install Dependencies", "Update BrickMesh", "Pobierz betę",
        "O aplikacji",
    ]
    assert tiles[-1]["label"] == "O aplikacji"
    assert "Radio Preset" not in _labels(tiles)
    assert "Flood Scope" not in _labels(tiles)
    assert "Tryb: USB" not in _labels(tiles)
    assert "Broadcast Advert" not in _labels(tiles)

    tiles = settings_tiles(_app(protocol="Meshtastic"))
    assert _labels(tiles) == [
        "Language", "Font Size",
        "Wygaszacz", "Wygasz ekran",
        "Install Dependencies", "Update BrickMesh", "Pobierz betę",
        "O aplikacji",
    ]
    assert tiles[-1]["label"] == "O aplikacji"


def test_flash_tiles_only_firmware():
    tiles = flash_tiles(_app(catalog=[]))
    assert _labels(tiles) == ["Refresh Firmware"]
    tiles = flash_tiles(_app(catalog=[
        {"name": "fw-a.bin", "filename": "fw-a.bin"},
        {"name": "fw-b.bin", "filename": "fw-b.bin"},
    ]))
    assert _labels(tiles) == ["Refresh Firmware", "fw-a.bin", "fw-b.bin"]
    assert "Range Test" not in _labels(tiles)
    assert "Traceroute" not in _labels(tiles)
    assert "Login to Room" not in _labels(tiles)


def test_nodes_items_traceroute_before_pending():
    items = nodes_items(["NodeA"], 2)
    assert "Traceroute" in items
    assert items.index("Traceroute") == len(items) - 2
    assert items[-1] == "Pending Contacts (2)"
    assert "Range Test" not in items
    assert "Broadcast Advert" not in items


def test_nodes_tab_items_matches_nodes_items_length():
    # nodes_tab_items ma te sama dlugosc co _nodes_items (bez stopki
    # Pending jako osobnego wiersza — jest ostatnim elementem listy),
    # zeby handlery Y/L1/Select mapowaly ten sam wiersz.
    app = _app(nodes_list=["NodeA", "NodeB"])
    assert len(nodes_tab_items(app)) == len(nodes_items(app.nodes_list, 0))
    assert nodes_tab_items(app)[-2] == "Traceroute"
    assert nodes_tab_items(app)[-1] == "Pending"


# --- Brak duplikatow miedzy sekcjami ---------------------------------------


def test_no_cross_section_duplicates():
    sections = {
        "device": _labels(device_tiles(_app())),
        "radio": _labels(radio_tiles(_app())),
        "radio_mt": _labels(radio_tiles(_app(protocol="Meshtastic"))),
        "settings": _labels(settings_tiles(_app())),
        "settings_mt": _labels(settings_tiles(_app(protocol="Meshtastic"))),
        "flash": _labels(flash_tiles(_app(catalog=[{"name": "x", "filename": "x"}]))),
        "nodes": nodes_items(["NodeA"], 1),
        "contact_menu": _labels(CONTACT_MENU_TILES),
    }
    # Broadcast Advert i Range Test: tylko w Radiu.
    assert [s for s, ls in sections.items() if "Broadcast Advert" in ls] == ["radio"]
    assert [s for s, ls in sections.items() if "Range Test" in ls] == ["radio"]
    # Login to Room: tylko w menu kontaktu (akcja na wezle).
    assert [s for s, ls in sections.items() if "Login to Room" in ls] == ["contact_menu"]
    # Traceroute: tylko w sekcji Wezlow (lista + menu kontaktu).
    assert sorted(s for s, ls in sections.items() if "Traceroute" in ls) == [
        "contact_menu", "nodes",
    ]
    # W obrebie jednej sekcji zadna etykieta sie nie powtarza.
    for name, ls in sections.items():
        assert len(ls) == len(set(ls)), name


# --- handle_action: indeksy zgadzaja sie z kafelkami -----------------------


def _fake_app(**kw):
    app = _app(**kw)
    app.trace_popup = None
    app.contact_menu = None
    app.flash_popup = None
    app.status_popup = False
    app.preset_popup = False
    app.ble_scan_popup = False
    app.show_home = False
    app.osk_open = False
    app.calls = []
    app._nodes_items = lambda: nodes_items(app.nodes_list, len(app.pending_contacts))

    def run_in_thread(fn, *a, **k):
        app.calls.append(("run_in_thread", getattr(fn, "__name__", str(fn)), a))
        return fn(*a, **k)

    app.run_in_thread = run_in_thread
    app.set_connection_mode = lambda m: app.calls.append(("set_connection_mode", m))
    app.open_ble_scan = lambda: app.calls.append(("open_ble_scan",))
    app.connect_usb_meshcore = lambda: app.calls.append(("connect_usb_meshcore",))
    app.apply_config_action = lambda i: app.calls.append(("apply_config_action", i))
    app.run_range_ping = lambda: app.calls.append(("run_range_ping",))
    app.run_traceroute = lambda nm, tid: app.calls.append(("run_traceroute", nm, tid))
    app.refresh_github_catalog = lambda: app.calls.append(("refresh_github_catalog",))
    app.download_and_flash = lambda it: app.calls.append(("download_and_flash", it["name"]))
    app.log = lambda msg: app.calls.append(("log", msg))
    return app


def test_handle_action_device_mode_and_connect():
    app = _fake_app(tab_idx=0, selected_idx=0)
    handle_action(app)
    assert ("set_connection_mode", "usb") in app.calls

    app = _fake_app(tab_idx=0, selected_idx=1)
    handle_action(app)
    assert ("set_connection_mode", "ble") in app.calls

    app = _fake_app(tab_idx=0, selected_idx=2, connection_mode="usb")
    handle_action(app)
    assert ("connect_usb_meshcore",) in app.calls

    app = _fake_app(tab_idx=0, selected_idx=2, connection_mode="ble")
    handle_action(app)
    assert ("open_ble_scan",) in app.calls

    app = _fake_app(tab_idx=0, selected_idx=4)
    handle_action(app)
    assert ("open_ble_scan",) in app.calls


def test_handle_action_radio_broadcast_and_range():
    app = _fake_app(tab_idx=4, selected_idx=6)
    handle_action(app)
    assert ("apply_config_action", 2) in app.calls

    app = _fake_app(tab_idx=4, selected_idx=7)
    handle_action(app)
    assert ("run_range_ping",) in app.calls

    app = _fake_app(tab_idx=4, selected_idx=0)
    handle_action(app)
    assert app.preset_popup is True


def test_handle_action_firmware_refresh_and_flash():
    item = {"name": "fw-a.bin", "filename": "fw-a.bin"}
    app = _fake_app(tab_idx=5, selected_idx=0, catalog=[item])
    handle_action(app)
    assert ("refresh_github_catalog",) in app.calls

    app = _fake_app(tab_idx=5, selected_idx=1, catalog=[item])
    handle_action(app)
    assert ("download_and_flash", "fw-a.bin") in app.calls


def test_handle_action_nodes_traceroute_and_pending():
    app = _fake_app(
        tab_idx=2, selected_idx=7, nodes_list=["Alice (aa11) - 1h"],
        chat_target=("Alice", "aa11"),
    )
    handle_action(app)
    assert ("run_traceroute", "Alice", "aa11") in app.calls

    app = _fake_app(tab_idx=2, selected_idx=8, nodes_list=["Alice (aa11) - 1h"])
    handle_action(app)
    assert app.pending_view is True


def test_handle_action_settings_about_subscreen():
    app = _fake_app(tab_idx=6, selected_idx=9)
    handle_action(app)
    assert app.about_view is True
    # [A] na pod-ekranie wraca do Ustawien.
    handle_action(app)
    assert app.about_view is False

    app = _fake_app(tab_idx=6, selected_idx=7, protocol="Meshtastic")
    handle_action(app)
    assert app.about_view is True


def test_handle_nav_stays_inside_section_grids():
    for tab, tiles_fn in (
        (0, device_tiles),
        (4, radio_tiles),
        (5, flash_tiles),
        (6, settings_tiles),
    ):
        app = _fake_app(tab_idx=tab, selected_idx=0, catalog=[
            {"name": "fw-a.bin", "filename": "fw-a.bin"},
        ])
        n = len(tiles_fn(app))
        handle_nav(app, 1, 0)
        assert app.selected_idx == 1
        app.selected_idx = n - 1
        handle_nav(app, 1, 0)
        assert app.selected_idx == n - 1  # prawa krawedz
        handle_nav(app, 0, 1)
        assert app.selected_idx == n - 1  # dolna krawedz
