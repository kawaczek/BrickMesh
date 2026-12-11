"""BrickMesh UI — rysowanie, akcje, nawigacja, zdarzenia, OSK (krok 8 modularizacji).

Wszystkie funkcje przyjmuja instancje aplikacji jako pierwszy argument `app`
i pracuja na jej stanie (app.screen, app.font_md, app.tab_idx, ...).
Wywolania pygame, teksty, kolory i kolejnosc sa identyczne jak w
oryginalnych metodach BrickMeshApp — bez poprawek logiki.

Uwaga: w draw_qr_popup() oryginał używał niezdefiniowanego CARD_BG
(latentny NameError — otwarcie popupa QR wywalało draw()). Naprawione
2026-12-11: CARD_BG -> PANEL_COLOR, jak we wszystkich innych popupach.
"""

import asyncio
import math
import os
import time

from brickmesh_delivery import (
    contact_type_label,
    describe_path_len,
    dm_precheck,
)
from brickmesh_firmware import FIRMWARE_DIR
from brickmesh_map import latlon_to_px, map_needs_reload, pan_step_degrees
from brickmesh_meshcore_settings import (
    flood_scope_explanation,
    next_path_hash_mode,
    normalize_flood_scope,
    path_hash_label,
    path_hash_warning,
    pending_contact_label,
    pending_contacts_list,
)
from brickmesh_rooms import room_post_precheck
from brickmesh_contacts import build_contact_dict, parse_contact_line
from brickmesh_settings import save_settings
from brickmesh_utils import get_role_description, haversine_km

try:
    import pygame
except ImportError:
    pygame = None

# Stale UI przeniesione z brickmesh.py (krok 8 modularizacji).
# brickmesh.py importuje je z tego modulu pod oryginalnymi nazwami.
BG_COLOR = (16, 20, 28)
PANEL_COLOR = (26, 32, 46)
CARD_BORDER = (46, 56, 78)
ACCENT_COLOR = (72, 199, 142)
TEXT_COLOR = (238, 242, 250)
MUTED_COLOR = (142, 154, 178)
WARN_COLOR = (245, 180, 75)
ERR_COLOR = (235, 87, 87)

TABS = ["Device & Link", "Mesh Chat", "Nodes & Contacts", "Offline Map", "Radio & Settings", "Flash & Range", "Console Logs", "About"]
SHORT_TABS = ["Device", "Chat", "Nodes", "Map", "Settings", "Tools", "Console", "About"]
SHORT_TABS_PL = ["Urządzenie", "Czat", "Węzły", "Mapa", "Ustawienia", "Narzędzia", "Konsola", "O aplikacji"]
RADIO_PRESETS = [
    ("EU/UK Narrow", 869.618, 62.5, 8, 8),
    ("EU/UK Wide", 869.525, 250.0, 11, 5),
    ("US/CA/AU", 910.525, 62.5, 7, 5),
    ("NZ", 917.375, 250.0, 11, 5),
]
OSK_ROWS_LOWER = [
    list("1234567890"),
    list("qwertyuiop"),
    list("asdfghjkl_"),
    list("zxcvbnm.,/"),
    ["SHIFT", "SPACE", "DEL", "SEND", "CLOSE"],
]
OSK_ROWS_UPPER = [
    list("!@#$%^&*()"),
    list("QWERTYUIOP"),
    list("ASDFGHJKL-"),
    list("ZXCVBNM?:+"),
    ["shift", "SPACE", "DEL", "SEND", "CLOSE"],
]
OSK_ROWS = OSK_ROWS_LOWER


def osk_rows(shift):
    """Wiersze klawiatury ekranowej dla stanu Shift (czyste, bez pygame)."""
    return OSK_ROWS_UPPER if shift else OSK_ROWS_LOWER


def nicklist_items(app):
    """Pozycje prawej nicklisty czatu: Status, #Public, wezly, @You (czyste)."""
    return ["Status", "#Public (Ch 0)"] + app.nodes_list + [f"@{app.xiao_status['name']} (You)"]


def nodes_tab_items(app):
    """Pozycje listy zakladki Nodes & Contacts (bez stopki oczekujacych) (czyste)."""
    return ["Channel 0: Public"] + app.nodes_list + ["Refresh", "Import", "Add", "Export"]


def chat_context_hint(app):
    """Podpowiedz klawiszy na dolnym pasku dla biezacej zakladki/fokusa (czyste)."""
    if getattr(app, "show_home", False):
        return "[A] Open  [D-pad] Choose  [Sel+Start] Exit"
    if app.tab_idx == 1:
        return "[A] Open  [Y] Contact Menu  [Sel] Trace  [Menu] Tabs" if app.focus == "nicklist" else "[A] Send  [Right] Contacts  [X/Y] Win  [Menu] Tabs"
    elif app.tab_idx == 2:
        return "[A] DM  [X] Refresh  [Y] Map  [Sel] Trace  [B] Back"
    elif app.tab_idx == 3:
        return "[A] Cache  [X/Y] Zoom  [Start] Set Pos  [B] Back"
    return "[A] OK  [B] Back  [Menu] Tabs  [Sel+Start] Exit"


# --- Ekran glowny (home): siatka kafelkow jak launcher konsoli ---------
# Kolejnosc kafelkow: najwazniejsze sekcje pierwsze; kazdy kafelek
# prowadzi do istniejacej zakladki (ten sam tab_idx co nawigacja [Menu]).
HOME_COLS = 3
HOME_TILES = [
    {"tab": 1, "icon": "chat", "label_en": "Chat", "label_pl": "Czat", "status": "chat"},
    {"tab": 2, "icon": "nodes", "label_en": "Nodes", "label_pl": "Węzły", "status": "nodes"},
    {"tab": 3, "icon": "map", "label_en": "Map", "label_pl": "Mapa", "status": "map"},
    {"tab": 0, "icon": "device", "label_en": "Device", "label_pl": "Urządzenie", "status": "device"},
    {"tab": 4, "icon": "radio", "label_en": "Radio", "label_pl": "Radio", "status": "radio"},
    {"tab": 5, "icon": "flash", "label_en": "Firmware", "label_pl": "Firmware", "status": "flash"},
    {"tab": 6, "icon": "console", "label_en": "Console", "label_pl": "Konsola", "status": "console"},
    {"tab": 7, "icon": "about", "label_en": "About", "label_pl": "O aplikacji", "status": ""},
]


def home_tile_label(tile, lang="EN"):
    """Etykieta kafelka w jezyku aplikacji (czyste, bez pygame)."""
    return tile["label_pl"] if lang == "PL" else tile["label_en"]


def home_tile_rects(w, h, count=None, cols=HOME_COLS):
    """Prostokaty kafelkow (x, y, szer, wys) dla ekranu w x h (czyste).

    Siatka wypelnia obszar miedzy naglowkiem (y=68) a dolnym paskiem
    (h-76), z marginesem 14 i odstepem 14 miedzy kafelkami.
    """
    if count is None:
        count = len(HOME_TILES)
    rows = max(1, (count + cols - 1) // cols)
    gap = 14
    top, bottom = 68, h - 76
    left, right = 14, w - 14
    tile_w = (right - left - (cols - 1) * gap) // cols
    tile_h = (bottom - top - (rows - 1) * gap) // rows
    rects = []
    for i in range(count):
        row, col = divmod(i, cols)
        x = left + col * (tile_w + gap)
        y = top + row * (tile_h + gap)
        rects.append((x, y, tile_w, tile_h))
    return rects


def home_move(idx, dx, dy, count=None, cols=HOME_COLS):
    """Nowy indeks kafelka po ruchu D-padem po siatce (czyste).

    Ruch ograniczony do krawedzi siatki; w niepelnej ostatniej linii
    zejscie w dol laduje na ostatnim istniejacym kafelku wiersza.
    """
    if count is None:
        count = len(HOME_TILES)
    if count <= 0:
        return 0
    idx = max(0, min(idx, count - 1))
    row, col = divmod(idx, cols)
    rows = (count + cols - 1) // cols
    col = max(0, min(col + dx, cols - 1))
    row = max(0, min(row + dy, rows - 1))
    new = row * cols + col
    if new >= count:
        new = count - 1
    return new


def home_tile_status(app, tile):
    """Krotki status na kafelku (czyste, bez pygame)."""
    kind = tile.get("status", "")
    pl = getattr(app, "lang", "EN") == "PL"
    if kind == "chat":
        unread = getattr(app, "unread_dm", None)
        n = sum(unread.values()) if isinstance(unread, dict) else 0
        if n > 0:
            return f"{n} {'nowe' if pl else 'new'}"
        return "Brak nowych" if pl else "No new messages"
    if kind == "nodes":
        n = len(getattr(app, "nodes_list", None) or [])
        return f"{n} {'węzłów' if pl else 'nodes'}"
    if kind == "device":
        name = (getattr(app, "xiao_status", None) or {}).get("name", "--")
        if not name or name == "--":
            return "Brak radia" if pl else "No radio"
        return str(name)
    if kind == "map":
        return f"Zoom {getattr(app, 'map_zoom', 11)}"
    if kind == "radio":
        return str(getattr(app, "protocol", "MeshCore"))
    if kind == "flash":
        try:
            n = len(getattr(app, "catalog", None) or [])
        except Exception:
            n = 0
        return f"{n} firmware"
    if kind == "console":
        try:
            n = len(getattr(app, "logs", None) or [])
        except Exception:
            n = 0
        return f"{n} {'wpisów' if pl else 'entries'}"
    return ""


def home_enter(app):
    """Wejscie z ekranu glownego w wybrana sekcje (czyste, bez pygame)."""
    tile = HOME_TILES[app.home_idx % len(HOME_TILES)]
    app.show_home = False
    app.tab_idx = tile["tab"]
    app.selected_idx = 0
    app.focus = "content"
    return tile["tab"]



def handle_osk_action(app):
    """Handle A/Enter press inside the on-screen keyboard."""
    rows = osk_rows(app.osk_shift)
    key = rows[app.osk_row][app.osk_col]
    if key in ("SHIFT", "shift"):
        app.osk_shift = not app.osk_shift
        return
    if key == "SPACE":
        app.draft_text += " "
    elif key == "DEL":
        app.draft_text = app.draft_text[:-1]
    elif key == "SEND":
        if app.osk_mode == "msg":
            app.send_mesh_message(app.draft_text)
        elif app.osk_mode == "name":
            name_val = app.draft_text.strip()
            if name_val and app.mc is not None:
                asyncio.run_coroutine_threadsafe(
                    app.mc.commands.set_name(name_val), app._loop
                )
                app.log(f"Node name set: {name_val}")
        elif app.osk_mode == "room_pw":
            if app.chat_target is not None:
                app.run_in_thread(
                    app.login_room, app.chat_target[0], app.chat_target[1], app.draft_text.strip()
                )
        elif app.osk_mode == "flood_scope":
            norm = normalize_flood_scope(app.draft_text)
            if norm is None:
                app.log("Region: za długa nazwa (max 30 znaków) albo spacje — spróbuj np. gorzow")
            else:
                app.flood_scope = norm
                save_settings(
                    app.protocol, app.preset_idx, app.lang,
                    flood_scope=norm, path_hash_mode=app.path_hash_mode,
                )
                app.log(flood_scope_explanation(norm))
                if norm and app.mc is not None:
                    app.run_in_thread(app._apply_flood_scope_thread)
        elif app.osk_mode == "radio":
            try:
                parts = [float(x.strip()) for x in app.draft_text.split(",")]
                if len(parts) == 4 and app.mc is not None:
                    asyncio.run_coroutine_threadsafe(
                        app.mc.commands.set_radio(parts[0], parts[1], int(parts[2]), int(parts[3])),
                        app._loop,
                    )
                    app.log(f"Radio set: {parts[0]} MHz")
            except Exception as exc:
                app.log(f"Invalid radio format: {exc}")
        elif app.osk_mode == "add_contact":
            # Krok 3c modularizacji: parsowanie linii w brickmesh_contacts.py.
            c = parse_contact_line(app.draft_text)
            if c is not None and app.mc is not None:
                nm = c["adv_name"]
                def _add():
                    asyncio.run_coroutine_threadsafe(
                        app.mc.commands.add_contact(c), app._loop
                    ).result(timeout=10)
                    app.log(f"Added contact: {nm}")
                    app.refresh_nodes()
                app.run_in_thread(_add)
            else:
                app.log("Format: Name,64hex[,type]")
        elif app.osk_mode == "edit_contact":
            if app.editing_contact is not None and app.mc is not None:
                old_nm, pk = app.editing_contact
                new_nm = app.draft_text.strip()
                if not new_nm or new_nm.upper() == "DELETE":
                    def _del():
                        asyncio.run_coroutine_threadsafe(
                            app.mc.commands.remove_contact(pk), app._loop
                        ).result(timeout=10)
                        app.log(f"Deleted contact: {old_nm}")
                        app.refresh_nodes()
                    app.run_in_thread(_del)
                else:
                    # Krok 3c modularizacji: budowa słownika kontaktu
                    # w brickmesh_contacts.py (ten sam kształt co import).
                    c = build_contact_dict(new_nm, pk)
                    def _upd():
                        asyncio.run_coroutine_threadsafe(
                            app.mc.commands.add_contact(c), app._loop
                        ).result(timeout=10)
                        app.log(f"Renamed contact: {old_nm} -> {new_nm[:31]}")
                        app.refresh_nodes()
                    app.run_in_thread(_upd)
                app.editing_contact = None
        app.draft_text = ""
        app.osk_open = False
    elif key == "CLOSE":
        app.osk_open = False
    else:
        app.draft_text += key


def handle_action(app):
    """Handle A / Enter button press."""
    if app.trace_popup is not None:
        app.trace_popup = None
        return
    if app.contact_menu is not None:
        cm = app.contact_menu
        app.contact_menu = None
        act = cm["idx"] % 6
        nm, tid = cm["name"], cm["id"]
        if act == 0:  # Open Chat / DM
            app.chat_target = (nm, tid)
            if nm not in app.chat_channels:
                app.chat_channels.append(nm)
            app.unread_dm.pop(nm, None)
            app.tab_idx = 1
            app.focus = "content"
            app.selected_idx = 0
            # Podpowiedź w czacie przy otwarciu (pkt 4, 9, 18):
            # pokój wymaga logowania, repeater/czujnik to nie czat,
            # a DM wymaga wzajemnego dodania do znajomych.
            _ctype = app.contact_types.get(str(tid).lower(), 1)
            _ts = time.strftime("%m-%d %H:%M")
            if _ctype == 3:
                _warn = room_post_precheck(app.room_logins, tid, nm)
                if _warn:
                    app._append_chat_line(nm, f"* [{_ts}] {_warn}")
                else:
                    _plen = app.contact_paths.get(str(tid).lower(), -1)
                    app._append_chat_line(
                        nm,
                        f"* [{_ts}] Pokój {nm} — zalogowany, możesz pisać "
                        f"(trasa: {describe_path_len(_plen)}).",
                    )
            elif _ctype in (2, 4):
                app._append_chat_line(
                    nm,
                    f"* [{_ts}] {nm} to {contact_type_label(_ctype)} — to nie jest czat. "
                    "Użyj logowania/admina/CLI albo telemetrii.",
                )
            else:
                _in = str(tid).lower() in app.contact_types
                _plen = app.contact_paths.get(str(tid).lower(), -1)
                for _w in dm_precheck(_ctype, nm, _in, _plen):
                    app._append_chat_line(nm, f"* [{_ts}] {_w}")
        elif act == 1:  # Traceroute
            app.run_in_thread(app.run_traceroute, nm, tid)
        elif act == 2:  # Show on Map
            if nm in app.node_coords:
                app.map_lat, app.map_lon = app.node_coords[nm]
                app.tab_idx = 3
                app.run_in_thread(app.download_map_tile, False)
            else:
                app.log(f"No GPS coords for {nm}")
        elif act == 3:  # Login to Room
            app.chat_target = (nm, tid)
            app.osk_mode = "room_pw"
            app.draft_text = ""
            app.osk_open = True
        elif act == 4:  # Reset Path
            if app.mc is not None:
                asyncio.run_coroutine_threadsafe(app.mc.commands.reset_path(tid), app._loop)
                app.log(f"Path reset: {nm}")
        return
    if app.flash_popup is not None:
        if app.flash_popup.get("done"):
            app.flash_popup = None
        return
    if app.status_popup:
        app.status_popup = False
        return
    if app.preset_popup:
        p = RADIO_PRESETS[app.preset_idx]
        if app.mc is not None:
            async def _apply_p():
                await app.mc.commands.set_radio(p[1], p[2], p[3], p[4])
                await app.mc.commands.set_tx_power(22)
            asyncio.run_coroutine_threadsafe(_apply_p(), app._loop)
        app.log(f"Preset: {p[0]} ({p[1]} MHz, 22dBm)")
        save_settings(app.protocol, app.preset_idx, app.lang)
        app.preset_popup = False
        return
    if getattr(app, "show_home", False):
        # Ekran glowny: A wchodzi w wybrany kafelek.
        home_enter(app)
        return
    if app.menu_open:
        app.tab_idx = app.menu_idx % len(TABS)
        app.selected_idx = 0
        app.menu_open = False
        app.focus = "content"
        return
    if app.osk_open:
        handle_osk_action(app)
        return

    if app.tab_idx == 0:  # Device & Link
        total = 6 + len(app.ble_devices)
        sel = app.selected_idx % total
        if sel == 0:
            app.run_in_thread(app.connect_usb_meshcore)
        elif sel == 1:
            app.run_in_thread(app.scan_ble_devices)
        elif sel == 2:
            def _disc():
                if app.mc is not None:
                    try:
                        asyncio.run_coroutine_threadsafe(app.mc.disconnect(), app._loop).result(timeout=3)
                    except Exception:
                        pass
                    app.mc = None
                app.mt = None
                app.log("Disconnected.")
            app.run_in_thread(_disc)
        elif sel == 3:
            app.status_popup = True
            if app.mc is not None:
                def _read_info():
                    async def _do():
                        try:
                            await asyncio.wait_for(app.mc.commands.send_appstart(), timeout=3.0)
                        except Exception:
                            pass
                    asyncio.run_coroutine_threadsafe(_do(), app._loop).result(timeout=6)
                app.run_in_thread(_read_info)
        elif sel == 4:
            app.run_in_thread(app.apply_config_action, 2)
        elif sel == 5:
            if app.protocol == "Meshtastic":
                if app.mt is None:
                    app.log("Connect to Meshtastic first.")
                else:
                    app.run_in_thread(lambda: (app.mt.localNode.reboot(), app.log("Rebooting XIAO...")))
            elif app.mc is None:
                app.log("Connect to XIAO first.")
            else:
                def _reboot():
                    async def _do_reb():
                        try:
                            await app.mc.commands.reboot()
                        except Exception:
                            pass
                        try:
                            await app.mc.disconnect()
                        except Exception:
                            pass
                    asyncio.run_coroutine_threadsafe(_do_reb(), app._loop).result(timeout=5)
                    app.mc = None
                    app.log("Rebooting XIAO...")
                app.run_in_thread(_reboot)
        else:
            name, addr = app.ble_devices[sel - 6]
            app.run_in_thread(app.connect_ble_device, name, addr)
    elif app.tab_idx == 1:  # Mesh Chat (or Right Nicklist)
        if app.focus == "nicklist":
            n_items = nicklist_items(app)
            nsel = app.nick_idx % len(n_items)
            if nsel == 0:
                app.status_view = True
                app.chat_target = None
                app.log("Viewing Status window")
            elif nsel == 1:
                app.status_view = False
                app.chat_target = None
                app.unread_dm.pop("#Public", None)
                app.log("Target: #Public (Ch 0)")
            elif nsel == len(n_items) - 1:
                app.status_popup = True
                return
            else:
                app.status_view = False
                entry = app.nodes_list[nsel - 2]
                app.chat_target = app.node_targets.get(entry, (entry, entry))
                nm = app.chat_target[0]
                if nm not in app.chat_channels:
                    app.chat_channels.append(nm)
                app.unread_dm.pop(nm, None)
                app.log(f"Target: {nm}")
            app.focus = "content"
            app.selected_idx = 0
            return
        app.osk_mode = "msg"
        app.osk_open = True
        app.osk_row = 0
        app.osk_col = 0
    elif app.tab_idx == 2:  # Nodes & Contacts
        if app.pending_view:
            # W widoku oczekujących [A] akceptuje zaznaczony kontakt.
            lst = pending_contacts_list(app.pending_contacts)
            if lst:
                c = lst[app.pending_idx % len(lst)]
                app.run_in_thread(app.accept_pending_contact, c["pubkey"])
            else:
                app.log("Brak oczekujących kontaktów.")
            return
        items = app._nodes_items()
        total = len(items)
        sel = app.selected_idx % total
        if sel == 0:
            app.chat_target = None
            app.tab_idx = 1
            app.selected_idx = 0
            app.log("Target: Channel 0 (Public)")
        elif sel <= len(app.nodes_list):
            entry = app.nodes_list[sel - 1]
            app.chat_target = app.node_targets.get(entry, (entry, entry))
            nm = app.chat_target[0]
            if nm not in app.chat_channels:
                app.chat_channels.append(nm)
            app.unread_dm.pop(nm, None)
            app.tab_idx = 1
            app.selected_idx = 0
            app.log(f"DM target: {nm}")
        elif sel == len(app.nodes_list) + 1:
            app.run_in_thread(app.refresh_nodes)
        elif sel == len(app.nodes_list) + 2:
            app.run_in_thread(app.import_contacts_file)
        elif sel == len(app.nodes_list) + 3:
            app.osk_mode = "add_contact"
            app.draft_text = ""
            app.osk_open = True
            app.osk_row = 0
            app.osk_col = 0
            app.log("Enter: Name,64hex[,type]")
        elif sel == len(app.nodes_list) + 4:
            app.run_in_thread(app.export_my_contact)
        elif sel == len(app.nodes_list) + 5:
            app.show_my_qr()
        else:
            # Ostatnia pozycja stopki: lista oczekujących.
            app.pending_view = True
            app.pending_idx = 0
            app.log(f"Oczekujący: {len(app.pending_contacts)} — [A] zaakceptuj, [X] odrzuć, [B] wróć")
    elif app.tab_idx == 3:  # Offline Map
        app.run_in_thread(app.download_map_tile)
    elif app.tab_idx == 4:  # Radio & Settings
        if app.protocol == "Meshtastic":
            sel = app.selected_idx % 8
            if sel == 0:
                if app.mt is None:
                    app.log("Connect to Meshtastic first.")
                else:
                    def _set_reg():
                        app.mt.localNode.localConfig.lora.region = 3
                        app.mt.localNode.writeConfig("lora")
                        app.log("Meshtastic Region set: EU_868")
                    app.run_in_thread(_set_reg)
            elif sel == 1:
                if app.mt is None:
                    app.log("Connect to Meshtastic first.")
                else:
                    def _set_mod():
                        app.mt.localNode.localConfig.lora.modem_preset = 0
                        app.mt.localNode.writeConfig("lora")
                        app.log("Meshtastic Modem set: LONG_FAST")
                    app.run_in_thread(_set_mod)
            elif sel == 2:
                app.protocol = "MeshCore"
                app.selected_idx = 0
                save_settings(app.protocol, app.preset_idx, app.lang)
                app.log("Switched to MeshCore")
            elif sel == 3:
                app.lang = "PL" if app.lang == "EN" else "EN"
                save_settings(app.protocol, app.preset_idx, app.lang)
                app.log(f"Language: {app.lang}")
            elif sel == 4:
                app.cycle_font_size(2)
            elif sel == 5:
                app.run_in_thread(app.install_dependencies_wifi)
            elif sel == 6:
                app.run_in_thread(app.update_from_github)
            elif sel == 7:
                app.run_in_thread(lambda: app.update_from_github(app.BETA_BRANCH))
        else:
            sel = app.selected_idx % 13
            if sel == 0:
                app.osk_mode = "name"
                app.draft_text = "BrickMesh"
                app.osk_open = True
            elif sel == 1:
                app.preset_popup = True
            elif sel == 2:
                app.osk_mode = "radio"
                p = RADIO_PRESETS[app.preset_idx]
                app.draft_text = f"{p[1]},{p[2]},{p[3]},{p[4]}"
                app.osk_open = True
            elif sel == 3:
                if app.mc is None:
                    app.log("Connect to XIAO first.")
                else:
                    p = RADIO_PRESETS[app.preset_idx]
                    asyncio.run_coroutine_threadsafe(
                        app.mc.commands.set_radio(p[1], p[2], p[3], p[4]), app._loop
                    )
                    app.log(f"Saved to XIAO: {p[0]} ({p[1]} MHz)")
            elif sel == 4:
                app.protocol = "Meshtastic"
                app.selected_idx = 0
                save_settings(app.protocol, app.preset_idx, app.lang)
                # Lazy import: detect_serial_ports mieszka w brickmesh.py,
                # a import na gorze modulu dalby import cykliczny.
                from brickmesh import detect_serial_ports
                app.serial_ports = detect_serial_ports()
                app.log(f"Protocol: {app.protocol} | Ports: {', '.join(app.serial_ports) or 'none'}")
            elif sel == 5:
                app.lang = "PL" if app.lang == "EN" else "EN"
                save_settings(app.protocol, app.preset_idx, app.lang)
                app.log(f"Language: {app.lang}")
            elif sel == 6:
                app.cycle_font_size(2)
            elif sel == 7:
                app.run_in_thread(app.install_dependencies_wifi)
            elif sel == 8:
                app.run_in_thread(app.update_from_github)
            elif sel == 9:
                # Pobierz betę (branch testowy) z GitHuba.
                app.run_in_thread(lambda: app.update_from_github(app.BETA_BRANCH))
            elif sel == 10:
                # Region MeshCore (flood scope): OSK, puste = brak.
                app.osk_mode = "flood_scope"
                app.draft_text = (app.flood_scope or "").lstrip("#")
                app.osk_open = True
                app.osk_row = 0
                app.osk_col = 0
                app.log("Region (puste = brak): wpisz np. gorzow")
            elif sel == 11:
                # Tryb hash ścieżki: 0 -> 1 -> 2 -> 0.
                app.path_hash_mode = next_path_hash_mode(app.path_hash_mode)
                save_settings(
                    app.protocol, app.preset_idx, app.lang,
                    flood_scope=app.flood_scope,
                    path_hash_mode=app.path_hash_mode,
                )
                app.log(f"Path hash: {path_hash_label(app.path_hash_mode)}")
                warn = path_hash_warning(app.path_hash_mode)
                if warn:
                    app.log(warn)
                app.run_in_thread(app._apply_path_hash_mode_thread)
            elif sel == 12:
                # Manual Add Contacts on/off (oczekujący).
                app.run_in_thread(app._toggle_manual_add_thread)
    elif app.tab_idx == 5:  # Flash & Range
        total = 4 + len(app.catalog)
        sel = app.selected_idx % total
        if sel == 0:
            app.run_in_thread(app.run_range_ping)
        elif sel == 1:
            if app.chat_target is not None:
                app.run_in_thread(app.run_traceroute, app.chat_target[0], app.chat_target[1])
            else:
                app.log("Select a node in Nodes tab first!")
        elif sel == 2:
            if app.chat_target is not None:
                app.osk_mode = "room_pw"
                app.draft_text = ""
                app.osk_open = True
            else:
                app.log("Select a Room in Nodes tab first!")
        elif sel == 3:
            app.run_in_thread(app.refresh_github_catalog)
        elif app.catalog:
            item = app.catalog[sel - 4]
            app.run_in_thread(app.download_and_flash, item)


def handle_nav(app, dx, dy):
    """Handle D-pad / arrow navigation."""
    if app.status_popup:
        app.status_popup = False
        return
    if app.contact_menu is not None:
        if dy != 0:
            app.contact_menu["idx"] = (app.contact_menu["idx"] + dy) % 6
        return
    if app.preset_popup:
        if dy != 0:
            app.preset_idx = (app.preset_idx + dy) % len(RADIO_PRESETS)
        return
    if app.menu_open:
        if dy != 0:
            app.menu_idx = (app.menu_idx + dy) % len(TABS)
        return
    if app.osk_open:
        rows = osk_rows(app.osk_shift)
        if dy != 0:
            app.osk_row = (app.osk_row + dy) % len(rows)
            app.osk_col = min(app.osk_col, len(rows[app.osk_row]) - 1)
        if dx != 0:
            app.osk_col = (app.osk_col + dx) % len(rows[app.osk_row])
        return
    if app.pending_view:
        if dy != 0:
            app.pending_idx = max(0, app.pending_idx + dy)
        return

    if getattr(app, "show_home", False):
        # Ekran glowny: D-pad porusza sie po siatce kafelkow.
        app.home_idx = home_move(app.home_idx, dx, dy)
        return

    if app.tab_idx == 3:  # Offline Map pan
        step = pan_step_degrees(app.map_zoom)
        if dx != 0 or dy != 0:
            app.map_lon += dx * step
            app.map_lat -= dy * step
            if app.map_surf is not None and not app._map_loading:
                # Krok 7 modularizacji: przeliczenie i warunek
                # przeładowania są w brickmesh_map.py.
                cpx, cpy = latlon_to_px(app.map_lat, app.map_lon, app.map_zoom)
                if map_needs_reload(cpx, cpy, app.map_origin_px):
                    app.run_in_thread(app.download_map_tile, False)
        return
    if app.tab_idx == 1:
        if dx > 0:
            app.focus = "nicklist"
        elif dx < 0:
            app.focus = "content"
        elif dy != 0:
            if app.focus == "nicklist":
                app.nick_idx = max(0, app.nick_idx + dy)
            else:
                app.selected_idx = max(0, app.selected_idx + dy)
        return
    if dy != 0:
        app.selected_idx = max(0, app.selected_idx + dy)


def handle_events(app):
    """Process keyboard and gamepad/D-pad events."""
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            app.running = False
        elif event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_q):
                if app.osk_open:
                    app.osk_open = False
                else:
                    app.running = False
            elif event.key == pygame.K_LEFT:
                handle_nav(app, -1, 0)
            elif event.key == pygame.K_RIGHT:
                handle_nav(app, 1, 0)
            elif event.key == pygame.K_UP:
                handle_nav(app, 0, -1)
            elif event.key == pygame.K_DOWN:
                handle_nav(app, 0, 1)
            elif event.key in (pygame.K_EQUALS, pygame.K_PLUS):
                app.cycle_font_size(2)
            elif event.key == pygame.K_MINUS:
                app.cycle_font_size(-2)
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                handle_action(app)
        elif event.type == pygame.JOYHATMOTION:
            hx, hy = event.value
            handle_nav(app, hx, -hy)
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 5:  # A (Trimui Brick Knulli)
                if app.qr_popup is not None:
                    app.qr_popup = None
                else:
                    handle_action(app)
            elif event.button == 4:  # B (Trimui Brick Knulli)
                if app.qr_popup is not None:
                    app.qr_popup = None
                elif app.contact_menu is not None:
                    app.contact_menu = None
                elif app.trace_popup is not None:
                    app.trace_popup = None
                elif app.status_popup:
                    app.status_popup = False
                elif app.flash_popup is not None:
                    app.flash_popup = None
                elif app.preset_popup:
                    app.preset_popup = False
                elif app.menu_open:
                    app.menu_open = False
                elif app.osk_open:
                    app.draft_text = app.draft_text[:-1]
                elif app.pending_view:
                    app.pending_view = False
                elif app.focus == "nicklist":
                    app.focus = "content"
                elif not getattr(app, "show_home", False):
                    # B w dowolnej zakladce wraca na ekran glowny.
                    app.show_home = True
            elif event.button == 6 and app.osk_open:  # X in OSK -> Shift
                app.osk_shift = not app.osk_shift
            elif event.button == 7 and app.osk_open:  # Y in OSK -> Space
                app.draft_text += " "
            elif event.button == 7 and (
                (app.tab_idx == 1 and app.focus == "nicklist") or app.tab_idx == 2
            ):  # Y -> Contact Context Menu
                if app.pending_view:
                    app.pending_view = False
                elif app.contact_menu is not None:
                    app.contact_menu = None
                else:
                    if app.tab_idx == 1:
                        n_items = nicklist_items(app)
                        idx_n = (app.nick_idx % len(n_items)) - 1
                    else:
                        t_items = nodes_tab_items(app)
                        idx_n = app.selected_idx % len(t_items)
                    if 1 <= idx_n <= len(app.nodes_list):
                        entry = app.nodes_list[idx_n - 1]
                        nm, tid = app.node_targets.get(entry, (entry, entry))
                        app.contact_menu = {"name": nm, "id": tid, "idx": 0}
            elif event.button == 8 and app.tab_idx == 2 and not app.osk_open:  # L1 in Nodes -> Edit/Delete Contact
                t_items = nodes_tab_items(app)
                idx_n = app.selected_idx % len(t_items)
                if 1 <= idx_n <= len(app.nodes_list):
                    entry = app.nodes_list[idx_n - 1]
                    nm, tid = app.node_targets.get(entry, (entry, entry))
                    app.editing_contact = (nm, tid)
                    app.osk_mode = "edit_contact"
                    app.draft_text = nm
                    app.osk_open = True
                    app.osk_row = 0
                    app.osk_col = 0
                    app.log(f"Edit '{nm}' (empty or DELETE to remove)")
            elif event.button in (6, 7) and app.tab_idx == 1:  # X/Y in Chat -> Cycle mIRC windows
                step = 1 if event.button == 6 else -1
                cur = "Status" if app.status_view else (app.chat_target[0] if app.chat_target else "#Public")
                if cur not in app.chat_channels:
                    app.chat_channels.append(cur)
                nxt = app.chat_channels[(app.chat_channels.index(cur) + step) % len(app.chat_channels)]
                if nxt == "Status":
                    app.status_view = True
                    app.chat_target = None
                elif nxt == "#Public":
                    app.status_view = False
                    app.chat_target = None
                else:
                    app.status_view = False
                    for _e, (nm, tid) in app.node_targets.items():
                        if nm == nxt:
                            app.chat_target = (nm, tid)
                            break
                app.unread_dm.pop(nxt, None)
            elif event.button == 6 and app.tab_idx == 2:  # X -> Refresh Nodes / w widoku oczekujących: odrzuć zaznaczonego
                if app.pending_view:
                    _lst = pending_contacts_list(app.pending_contacts)
                    if _lst:
                        _c = _lst[app.pending_idx % len(_lst)]
                        app.run_in_thread(app.reject_pending_contact, _c["pubkey"])
                else:
                    app.run_in_thread(app.refresh_nodes)
            elif event.button == 7 and app.tab_idx == 2:  # Y -> Show node on Map
                total = len(app.nodes_list) + 4
                idx_n = app.selected_idx % total
                if 1 <= idx_n <= len(app.nodes_list):
                    entry = app.nodes_list[idx_n - 1]
                    nm, _ = app.node_targets.get(entry, (entry, entry))
                    if nm in app.node_coords:
                        app.map_lat, app.map_lon = app.node_coords[nm]
                        app.tab_idx = 3
                        app.run_in_thread(app.download_map_tile, False)
                    else:
                        app.log(f"No GPS coords for {nm}")
            elif event.button == 14 and app.tab_idx == 1 and app.focus == "nicklist":  # Select -> Trace from Chat nicklist
                n_items = nicklist_items(app)
                nsel = app.nick_idx % len(n_items)
                if 2 <= nsel <= len(app.nodes_list) + 1:
                    entry = app.nodes_list[nsel - 2]
                    nm, tid = app.node_targets.get(entry, (entry, entry))
                    app.run_in_thread(app.run_traceroute, nm, tid)
            elif event.button == 14 and app.tab_idx == 2:  # Select -> Traceroute selected node
                total = len(app.nodes_list) + 4
                idx_n = app.selected_idx % total
                if 1 <= idx_n <= len(app.nodes_list):
                    entry = app.nodes_list[idx_n - 1]
                    nm, tid = app.node_targets.get(entry, (entry, entry))
                    app.run_in_thread(app.run_traceroute, nm, tid)
            elif event.button == 6 and app.tab_idx == 3:  # X -> Zoom In
                app.map_zoom = min(19, app.map_zoom + 1)
                app.run_in_thread(app.download_map_tile, False)
            elif event.button == 7 and app.tab_idx == 3:  # Y -> Zoom Out
                app.map_zoom = max(6, app.map_zoom - 1)
                app.run_in_thread(app.download_map_tile, False)
            elif event.button == 12:  # Menu button toggles tab menu
                if not getattr(app, "show_home", False):
                    app.menu_open = not app.menu_open
                    app.menu_idx = app.tab_idx
            # Select (14) + Start (13) combo to exit; Start alone on Map saves My Pos
            exit_combo = any(
                js.get_numbuttons() > 14 and js.get_button(14) and js.get_button(13)
                for js in app.joysticks
            )
            if exit_combo:
                app.running = False
            elif event.button == 13 and app.tab_idx == 3:
                app.set_manual_location(app.map_lat, app.map_lon)


def draw_osk(app, w, h):
    """Draw crisp, readable keycap on-screen keyboard overlay with Shift."""
    ow, oh = w - 36, 336
    ox, oy = 18, h - oh - 72
    pygame.draw.rect(app.screen, PANEL_COLOR, (ox, oy, ow, oh), border_radius=12)
    pygame.draw.rect(app.screen, ACCENT_COLOR, (ox, oy, ow, oh), 2, border_radius=12)

    # Input box
    pygame.draw.rect(app.screen, BG_COLOR, (ox + 14, oy + 12, ow - 28, 44), border_radius=8)
    pygame.draw.rect(app.screen, CARD_BORDER, (ox + 14, oy + 12, ow - 28, 44), 1, border_radius=8)
    draft_surf = app.font_md.render(f"> {app.draft_text[-36:]}_", True, TEXT_COLOR)
    app.screen.blit(draft_surf, (ox + 24, oy + 22))

    rows = osk_rows(app.osk_shift)
    y = oy + 68
    for r_idx, row in enumerate(rows):
        x = ox + 16
        is_action_row = r_idx == len(rows) - 1
        for c_idx, key in enumerate(row):
            selected = r_idx == app.osk_row and c_idx == app.osk_col
            kw = max(108, len(key) * 16 + 34) if is_action_row else max(60, (ow - 124) // 10)
            kh = 44
            bg = ACCENT_COLOR if selected else (CARD_BORDER if (key in ("SHIFT", "shift") and app.osk_shift) else BG_COLOR)
            fg = BG_COLOR if selected else TEXT_COLOR
            pygame.draw.rect(app.screen, bg, (x, y, kw, kh), border_radius=7)
            pygame.draw.rect(app.screen, TEXT_COLOR if selected else CARD_BORDER, (x, y, kw, kh), 2 if selected else 1, border_radius=7)
            surf = app.font_md.render(key, True, fg)
            app.screen.blit(surf, (x + (kw - surf.get_width()) // 2, y + (kh - surf.get_height()) // 2))
            x += kw + 8
        y += 52


def draw_header(app, w, tab_label=None):
    """Rysuje gorny pasek: tytul, zakladka, pigułki protokolu/statusu/baterii. Zwraca kolor protokolu."""
    # Header Bar
    proto_col = ACCENT_COLOR if app.protocol == "MeshCore" else (77, 166, 255)
    pygame.draw.rect(app.screen, PANEL_COLOR, (14, 10, w - 28, 48), border_radius=10)
    pygame.draw.rect(app.screen, CARD_BORDER, (14, 10, w - 28, 48), 1, border_radius=10)
    tab_labels = SHORT_TABS_PL if app.lang == "PL" else SHORT_TABS
    tab_name = tab_label if tab_label is not None else tab_labels[app.tab_idx]
    title = app.font_md.render("BrickMesh", True, proto_col)
    app.screen.blit(title, (28, 22))
    sig = app.font_sm.render(f"by kawak.pl  |  {tab_name}", True, MUTED_COLOR)
    app.screen.blit(sig, (28 + title.get_width() + 10, 25))

    if app.busy:
        badge_txt, badge_col = "BUSY...", WARN_COLOR
    elif app.mc is not None or app.mt is not None:
        badge_txt, badge_col = "CONNECTED", proto_col
    else:
        badge_txt, badge_col = "OFFLINE", ERR_COLOR
    bat_pct = app._get_battery_pct()
    bat_txt = f"{bat_pct}%" if bat_pct is not None else "--%"
    bat_col = proto_col if (bat_pct is None or bat_pct > 25) else ERR_COLOR
    bat_surf = app.font_sm.render(bat_txt, True, BG_COLOR)
    bat_w = bat_surf.get_width() + 16
    bat_x = w - bat_w - 26
    pygame.draw.rect(app.screen, bat_col, (bat_x, 20, bat_w, 28), border_radius=14)
    app.screen.blit(bat_surf, (bat_x + 8, 24))

    badge = app.font_sm.render(badge_txt, True, BG_COLOR)
    bw = badge.get_width() + 18
    bx_pill = bat_x - bw - 10
    pygame.draw.rect(app.screen, badge_col, (bx_pill, 20, bw, 28), border_radius=14)
    app.screen.blit(badge, (bx_pill + 9, 24))

    # Protocol Pill next to Status Pill
    p_surf = app.font_sm.render(app.protocol.upper(), True, BG_COLOR)
    pw_pill = p_surf.get_width() + 18
    px_pill = bx_pill - pw_pill - 10
    pygame.draw.rect(app.screen, proto_col, (px_pill, 20, pw_pill, 28), border_radius=14)
    app.screen.blit(p_surf, (px_pill + 9, 24))
    return proto_col


def draw_tab_device(app, cx, y, content_w, proto_col):
    """Zakladka 0: Device & Connection."""
    app.screen.blit(app.font_md.render("Device & Connection", True, proto_col), (cx, y))
    y += 32
    dev_items = [
        "Connect USB (Auto)",
        "Scan BLE Devices",
        "Disconnect",
        "XIAO Device Status",
        "Broadcast Advert Now",
        "Reboot XIAO",
    ] + [f"BLE: {n} ({a})" for n, a in app.ble_devices]
    sel = app.selected_idx % len(dev_items)
    for idx, item in enumerate(dev_items):
        is_sel = idx == sel and app.focus == "content"
        if is_sel:
            pygame.draw.rect(app.screen, proto_col, (cx - 6, y - 3, content_w - 20, 25), border_radius=6)
            color = BG_COLOR
        else:
            color = proto_col if idx == sel else TEXT_COLOR
        app.screen.blit(app.font_sm.render(item, True, color), (cx, y))
        y += 27
    y += 10
    ports_txt = ", ".join(app.serial_ports) if app.serial_ports else "None detected"
    app.screen.blit(app.font_sm.render(f"USB Ports: {ports_txt}", True, MUTED_COLOR), (cx, y))
    y += 24
    st = app.xiao_status
    app.screen.blit(app.font_sm.render(f"XIAO: {st['name']} | {st['freq']} | TX {st['tx']}", True, MUTED_COLOR), (cx, y))


def draw_tab_chat(app, content_x, content_w, y, cx, h, proto_col):
    """Zakladka 1: mIRC-style Mesh Chat + prawa nicklista kontaktow."""
    nick_w = 248
    chat_w = content_w - nick_w - 10
    nick_x = content_x + chat_w + 10
    cur_chan = "Status" if app.status_view else (app.chat_target[0] if app.chat_target else "#Public")
    tx = cx
    for ch_name in app.chat_channels[-5:]:
        is_cur = ch_name == cur_chan
        u = app.unread_dm.get(ch_name, 0)
        lbl = f" {ch_name}{'*' if u else ''} "
        csurf = app.font_sm.render(lbl, True, BG_COLOR if is_cur else (WARN_COLOR if u else MUTED_COLOR))
        cw_t = csurf.get_width() + 6
        if tx + cw_t < content_x + chat_w - 8:
            pygame.draw.rect(app.screen, proto_col if is_cur else BG_COLOR, (tx - 2, y - 2, cw_t, 24), border_radius=5)
            if not is_cur:
                pygame.draw.rect(app.screen, CARD_BORDER, (tx - 2, y - 2, cw_t, 24), 1, border_radius=5)
            app.screen.blit(csurf, (tx + 1, y + 1))
        tx += cw_t + 6
    y += 30
    if app.status_view:
        st = app.xiao_status
        hdr_s = f"* XIAO: {st['name']} | {st['freq']} | TX {st['tx']} | USB: {', '.join(app.serial_ports) or 'None'}"
        app.screen.blit(app.font_sm.render(hdr_s[:64], True, proto_col), (cx, y))
        y += 26
        max_lines = max(8, (h - 165 - y) // 23)
        for ln in app.logs[-max_lines:]:
            app.screen.blit(app.font_sm.render(ln[:64], True, MUTED_COLOR), (cx, y))
            y += 23
    else:
        buf = app.chat_buffers.get(cur_chan, app.messages)
        max_lines = max(8, (h - 165 - y) // 23)
        for msg in buf[-max_lines:]:
            if "<You>" in msg:
                mcol = proto_col
            elif msg.startswith("* "):
                mcol = WARN_COLOR
            else:
                mcol = TEXT_COLOR
            app.screen.blit(app.font_sm.render(msg[:64], True, mcol), (cx, y))
            y += 23
    iy = h - 110
    is_sel = app.focus == "content"
    if is_sel:
        pygame.draw.rect(app.screen, proto_col, (cx - 6, iy - 4, chat_w - 22, 28), border_radius=6)
        color = BG_COLOR
    else:
        pygame.draw.rect(app.screen, BG_COLOR, (cx - 6, iy - 4, chat_w - 22, 28), border_radius=6)
        pygame.draw.rect(app.screen, CARD_BORDER, (cx - 6, iy - 4, chat_w - 22, 28), 1, border_radius=6)
        color = TEXT_COLOR
    app.screen.blit(app.font_sm.render("> Write Message ([A] Open Keyboard)...", True, color), (cx, iy))

    # Right-side mIRC Contacts / Nicklist (Status, #Public, #Rooms, -Repeaters, Users, @You)
    ny = 82
    nx = nick_x + 12
    app.screen.blit(app.font_sm.render(f"Contacts ({len(app.nodes_list) + 1})", True, proto_col), (nx, ny))
    ny += 28
    n_items = nicklist_items(app)
    nsel = app.nick_idx % len(n_items)
    max_n = 15
    nstart = max(0, min(nsel - max_n + 1, len(n_items) - max_n))
    for idx in range(nstart, min(len(n_items), nstart + max_n)):
        item = n_items[idx]
        is_self_row = idx == len(n_items) - 1
        is_status_row = idx == 0
        is_pub_row = idx == 1
        nm_key = item if (is_status_row or is_pub_row or is_self_row) else app.node_targets.get(item, (item, ""))[0]
        is_act = (
            (is_status_row and app.status_view)
            or (is_pub_row and not app.status_view and app.chat_target is None)
            or (not is_status_row and not is_pub_row and not is_self_row and not app.status_view and app.chat_target is not None and app.chat_target[0] == nm_key)
        )
        u_cnt = app.unread_dm.get(nm_key, 0) if (2 <= idx < len(n_items) - 1) else 0
        lbl = f"{'*' if is_act else ' '} {nm_key[:16]}{f' [{u_cnt}!]' if u_cnt else ''}"
        is_sel = idx == nsel and app.focus == "nicklist"
        if is_sel:
            pygame.draw.rect(app.screen, proto_col, (nx - 4, ny - 2, nick_w - 16, 22), border_radius=5)
            ncol = BG_COLOR
        else:
            ncol = proto_col if (is_act or is_self_row) else (WARN_COLOR if u_cnt else TEXT_COLOR)
        app.screen.blit(app.font_sm.render(lbl, True, ncol), (nx, ny))
        ny += 24


def draw_tab_nodes(app, w, content_w, y, cx, proto_col):
    """Zakladka 2: Nodes & Contacts + radar kompasowy."""
    app.screen.blit(app.font_md.render("Nodes & Contacts ([A] DM  [X] Refresh  [Y] Menu  [L1] Edit)", True, proto_col), (cx, y))
    y += 34
    items = app._nodes_items()
    sel = app.selected_idx % len(items)
    sel_nm = (
        app.node_targets.get(items[sel], (items[sel], ""))[0]
        if 1 <= sel <= len(app.nodes_list)
        else None
    )
    # Geographic Compass Radar on the right side
    rx, ry, rr = w - 110, 175, 70
    pygame.draw.circle(app.screen, BG_COLOR, (rx, ry), rr)
    pygame.draw.circle(app.screen, CARD_BORDER, (rx, ry), rr, 1)
    pygame.draw.circle(app.screen, CARD_BORDER, (rx, ry), rr // 2, 1)
    app.screen.blit(app.font_sm.render("N", True, MUTED_COLOR), (rx - 5, ry - rr - 18))
    pygame.draw.circle(app.screen, (77, 166, 255), (rx, ry), 5)
    import math
    clat = app.self_lat if app.self_lat is not None else app.map_lat
    clon = app.self_lon if app.self_lon is not None else app.map_lon
    dists = {
        nm: haversine_km(clat, clon, nlat, nlon)
        for nm, (nlat, nlon) in app.node_coords.items()
    }
    max_km = max([1.0] + [d * 1.15 for d in dists.values()])
    sel_info = f"R={max_km:.1f}km ({len(dists)} GPS)"
    for nm, (nlat, nlon) in app.node_coords.items():
        d_km = dists[nm]
        dlon = math.radians(nlon - clon)
        la1, la2 = math.radians(clat), math.radians(nlat)
        yb = math.sin(dlon) * math.cos(la2)
        xb = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dlon)
        brg = math.atan2(yb, xb)
        rpx = min(rr - 8, (d_km / max_km) * (rr - 8))
        nx = int(rx + rpx * math.sin(brg))
        ny = int(ry - rpx * math.cos(brg))
        is_cur = nm == sel_nm
        if is_cur:
            pygame.draw.line(app.screen, proto_col, (rx, ry), (nx, ny), 2)
            pygame.draw.circle(app.screen, proto_col, (nx, ny), 6)
            deg = int((math.degrees(brg) + 360) % 360)
            sel_info = f"{d_km:.1f}km {deg}°"
        else:
            pygame.draw.circle(app.screen, WARN_COLOR, (nx, ny), 4)
    app.screen.blit(app.font_sm.render(sel_info, True, TEXT_COLOR), (rx - rr, ry + rr + 8))
    max_rows = 10
    start = max(0, min(sel - max_rows + 1, len(items) - max_rows))
    list_w = content_w - 180
    for idx in range(start, min(len(items), start + max_rows)):
        item = items[idx]
        is_active = (
            (idx == 0 and app.chat_target is None)
            or (1 <= idx <= len(app.nodes_list) and app.chat_target is not None and app.node_targets.get(item) == app.chat_target)
        )
        nm_key = app.node_targets.get(item, (item, ""))[0]
        u_cnt = app.unread_dm.get(nm_key, 0) if 1 <= idx <= len(app.nodes_list) else 0
        badge_u = f" [{u_cnt}!]" if u_cnt else ""
        label = (f"* {item}" if is_active else f"  {item}") + badge_u
        is_sel = idx == sel and app.focus == "content"
        if is_sel:
            pygame.draw.rect(app.screen, proto_col, (cx - 6, y - 3, list_w, 24), border_radius=6)
            color = BG_COLOR
        else:
            color = proto_col if is_active else TEXT_COLOR
        app.screen.blit(app.font_sm.render(label, True, color), (cx, y))
        y += 26
    if not app.nodes_list:
        empty_msg = (
            "Connected: 0 nodes in range."
            if (app.mc is not None or app.mt is not None)
            else "Not connected. Connect in Device tab."
        )
        app.screen.blit(app.font_sm.render(empty_msg, True, MUTED_COLOR), (cx, y + 6))


def draw_tab_map(app, content_w, y, cx, h, proto_col):
    """Zakladka 3: Offline Map."""
    app.screen.blit(
        app.font_sm.render(
            f"Map z={app.map_zoom} ({app.map_lat:.4f},{app.map_lon:.4f}) [Start] Set Pos",
            True,
            proto_col,
        ),
        (cx, y),
    )
    y += 28
    mw, mh = content_w - 28, h - y - 82
    mx, my = cx, y
    pygame.draw.rect(app.screen, BG_COLOR, (mx, my, mw, mh), border_radius=6)
    if app.map_surf is not None:
        # Krok 7 modularizacji: przeliczenia lat/lon na piksele
        # są w brickmesh_map.py (latlon_to_px).
        cpx, cpy = latlon_to_px(app.map_lat, app.map_lon, app.map_zoom)
        ox, oy = app.map_origin_px
        src_x = int(cpx - ox - mw // 2)
        src_y = int(cpy - oy - mh // 2)
        clip_prev = app.screen.get_clip()
        app.screen.set_clip(pygame.Rect(mx, my, mw, mh))
        app.screen.blit(app.map_surf, (mx - src_x, my - src_y))
        if app.self_lat is not None and app.self_lon is not None:
            spx, spy = latlon_to_px(app.self_lat, app.self_lon, app.map_zoom)
            ysx = int(mx + (spx - cpx) + mw // 2)
            ysy = int(my + (spy - cpy) + mh // 2)
            pygame.draw.circle(app.screen, (77, 166, 255), (ysx, ysy), 7)
            pygame.draw.circle(app.screen, TEXT_COLOR, (ysx, ysy), 7, 2)
        for nm, (nlat, nlon) in app.node_coords.items():
            npx, npy = latlon_to_px(nlat, nlon, app.map_zoom)
            sx = int(mx + (npx - cpx) + mw // 2)
            sy = int(my + (npy - cpy) + mh // 2)
            pygame.draw.circle(app.screen, WARN_COLOR, (sx, sy), 6)
            pygame.draw.circle(app.screen, BG_COLOR, (sx, sy), 6, 2)
            d_txt = f" {haversine_km(app.self_lat, app.self_lon, nlat, nlon):.1f}km" if (app.self_lat is not None and app.self_lon is not None) else ""
            lbl = app.font_sm.render(f"{nm[:12]}{d_txt}", True, TEXT_COLOR)
            pygame.draw.rect(app.screen, BG_COLOR, (sx + 8, sy - 10, lbl.get_width() + 6, 20), border_radius=4)
            app.screen.blit(lbl, (sx + 11, sy - 9))
        app.screen.set_clip(clip_prev)
    else:
        app.screen.blit(app.font_sm.render("Press [A] to download/load 3x3 OSM map", True, MUTED_COLOR), (mx + 16, my + mh // 2))
    # Center crosshair for manual position picking
    ccx, ccy = mx + mw // 2, my + mh // 2
    pygame.draw.line(app.screen, ERR_COLOR, (ccx - 10, ccy), (ccx + 10, ccy), 2)
    pygame.draw.line(app.screen, ERR_COLOR, (ccx, ccy - 10), (ccx, ccy + 10), 2)
    pygame.draw.rect(app.screen, CARD_BORDER, (mx, my, mw, mh), 1, border_radius=6)


def draw_tab_settings(app, content_w, y, cx, proto_col):
    """Zakladka 4: Radio & Settings."""
    app.screen.blit(app.font_md.render("Radio & App Settings", True, proto_col), (cx, y))
    y += 32
    if app.protocol == "Meshtastic":
        cfg_items = [
            "Set Region: EU_868",
            "Set Modem: LONG_FAST",
            f"Protocol: {app.protocol} (Press [A] to switch)",
            f"Language: {app.lang} (Press [A] to switch)",
            f"Font Size: {18 + app.font_delta}pt ([A] Cycle)",
            "[Wi-Fi] Install Dependencies (lib/)",
            "[Wi-Fi] Update BrickMesh from GitHub",
            "[Wi-Fi] Pobierz betę (branch testowy)",
        ]
    else:
        p = RADIO_PRESETS[app.preset_idx]
        _mac = (
            "ON" if app.manual_add_contacts is True
            else "OFF" if app.manual_add_contacts is False
            else "?"
        )
        cfg_items = [
            "Node Name...",
            f"Radio Preset: {p[0]} ({p[1]} MHz)",
            "Radio Manual (MHz,BW,SF,CR)...",
            "Save Preset to XIAO",
            f"Protocol: {app.protocol} (Press [A] to switch)",
            f"Language: {app.lang} (Press [A] to switch)",
            f"Font Size: {18 + app.font_delta}pt ([A] Cycle)",
            "[Wi-Fi] Install Dependencies (lib/)",
            "[Wi-Fi] Update BrickMesh from GitHub",
            "[Wi-Fi] Pobierz betę (branch testowy)",
            f"Flood Scope (region): {app.flood_scope or 'brak'} [A] wpisz",
            f"Path Hash: {path_hash_label(app.path_hash_mode)} [A] zmień",
            f"Manual Add Contacts: {_mac} [A] przełącz",
        ]
    sel = app.selected_idx % len(cfg_items)
    for idx, label in enumerate(cfg_items):
        is_sel = idx == sel and app.focus == "content"
        if is_sel:
            pygame.draw.rect(app.screen, proto_col, (cx - 6, y - 3, content_w - 20, 26), border_radius=6)
            color = BG_COLOR
        else:
            color = proto_col if idx == sel else TEXT_COLOR
        app.screen.blit(app.font_sm.render(label, True, color), (cx, y))
        y += 28
    y += 12
    for log_line in app.logs[-6:]:
        app.screen.blit(app.font_sm.render(log_line[:64], True, MUTED_COLOR), (cx, y))
        y += 22


def draw_tab_flash(app, content_w, y, cx, proto_col):
    """Zakladka 5: Flash XIAO & Range Test."""
    app.screen.blit(app.font_md.render("Flash XIAO & Range Test", True, proto_col), (cx, y))
    y += 32
    tr_lbl = f"Traceroute -> {app.chat_target[0]}" if app.chat_target else "Traceroute (select node first)"
    rm_lbl = f"Login to Room -> {app.chat_target[0]}" if app.chat_target else "Login to Room (select Room first)"
    entries = [
        "Range Test: Ping & Measure RSSI/SNR",
        tr_lbl,
        rm_lbl,
        "[Wi-Fi] Refresh GitHub Firmware List",
    ] + [
        f"Flash: {item['name']} {'[CACHED]' if os.path.exists(os.path.join(FIRMWARE_DIR, item['filename'])) else '[WIFI]'}"
        for item in app.catalog
    ]
    sel = app.selected_idx % len(entries)
    for idx, label in enumerate(entries):
        is_sel = idx == sel and app.focus == "content"
        if is_sel:
            pygame.draw.rect(app.screen, proto_col, (cx - 6, y - 3, content_w - 20, 25), border_radius=6)
            color = BG_COLOR
        else:
            color = proto_col if idx == sel else TEXT_COLOR
        app.screen.blit(app.font_sm.render(label[:56], True, color), (cx, y))
        y += 27
    if sel >= 4 and app.catalog:
        desc = get_role_description(app.catalog[sel - 4]["name"])
        app.screen.blit(app.font_sm.render(f"Info: {desc}", True, WARN_COLOR), (cx, y + 6))
        y += 26
    for line in app.rssi_history[-4:]:
        app.screen.blit(app.font_sm.render(line, True, MUTED_COLOR), (cx, y))
        y += 22


def draw_tab_console(app, y, cx, proto_col):
    """Zakladka 6: Console Logs."""
    app.screen.blit(app.font_md.render("Live Console (XIAO & App Logs)", True, proto_col), (cx, y))
    y += 32
    for log_line in app.logs[-16:]:
        app.screen.blit(app.font_sm.render(log_line[:68], True, TEXT_COLOR), (cx, y))
        y += 22


def draw_tab_about(app, y, cx, proto_col):
    """Zakladka 7: About."""
    app.screen.blit(app.font_md.render("BrickMesh by kawak.pl", True, proto_col), (cx, y))
    y += 32
    about_lines = [
        ("MeshCore & Meshtastic communicator + flasher for Trimui Brick (Knulli).", TEXT_COLOR),
        ("Hardware: Seeed XIAO ESP32-S3 + Wio-SX1262 (userspace pyusb CDC-ACM).", MUTED_COLOR),
        ("Platform: Trimui Brick (Knulli / PortMaster) | Vibecoded with Gemini 4 Hydrogen.", MUTED_COLOR),
        ("Wersja Muse (2026-12-11): poprawki MeshCore zrobione z Muse.", proto_col),
        ("  DM czeka na ACK, pokoje z loginem, pending contacts, region/hash.", MUTED_COLOR),
        ("", TEXT_COLOR),
        ("Controls:", proto_col),
        ("  [Menu] Open Tabs   [A] Confirm / Open   [B] Back / Cancel", TEXT_COLOR),
        ("  [Sel+Start] Exit   [Y] Contact Menu / Zoom Out   [X] Cycle Win / Zoom In", TEXT_COLOR),
        ("  [Select] Traceroute on highlighted node   [Start on Map] Set My Pos", TEXT_COLOR),
        ("", TEXT_COLOR),
        ("mIRC Chat & Contacts:", proto_col),
        ("  #Room (Room Server) | -Repeater | User | @You | Status window", TEXT_COLOR),
        ("  Commands: /advert  /ping  /trace  /login <pw>  /clear", TEXT_COLOR),
        ("  DM: wysylka czeka na ACK (brak ACK = nie doszlo).", TEXT_COLOR),
        ("  Pokoj: najpierw /login <haslo>. Kanal: bez potwierdzenia.", TEXT_COLOR),
        ("  Oczekujacy: Nodes -> Pending Contacts ([A] akceptuj).", TEXT_COLOR),
        ("  Region i hash sciezki: Ustawienia (flood scope / path hash).", TEXT_COLOR),
        ("", TEXT_COLOR),
        ("Offline Maps: tiles/offline.mbtiles, *.zip or PNG (z=6..19)", MUTED_COLOR),
        ("Contacts Import: contacts_import.txt  |  Export: my_contact.txt", MUTED_COLOR),
        ("GitHub: github.com/kawaczek/BrickMesh", proto_col),
    ]
    for ln, col in about_lines:
        if ln:
            app.screen.blit(app.font_sm.render(ln[:74], True, col), (cx, y))
        y += 23


def draw_flash_popup(app, w, h):
    """Popup postepu flashowania."""
    pw, ph = w - 120, 170
    px, py = 60, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, ACCENT_COLOR, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render(app.flash_popup["title"][:42], True, ACCENT_COLOR), (px + 20, py + 20))
    app.screen.blit(app.font_sm.render(app.flash_popup["status"], True, TEXT_COLOR), (px + 20, py + 62))
    bar_w = pw - 40
    pygame.draw.rect(app.screen, BG_COLOR, (px + 20, py + 104, bar_w, 24), border_radius=4)
    fill_w = int(bar_w * max(0.0, min(100.0, app.flash_popup["pct"])) / 100.0)
    if fill_w > 0:
        pygame.draw.rect(app.screen, ACCENT_COLOR, (px + 20, py + 104, fill_w, 24), border_radius=4)


def draw_contact_menu(app, w, h, proto_col):
    """Menu kontekstowe kontaktu."""
    pw, ph = 420, 260
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render(app.contact_menu["name"][:26], True, proto_col), (px + 18, py + 14))
    cm_items = [
        "Open Chat / DM",
        "Traceroute (Path Discovery)",
        "Show on Map",
        "Login to Room (Password)...",
        "Reset Routing Path",
        "Close",
    ]
    cy = py + 52
    for idx, lbl in enumerate(cm_items):
        sel_c = idx == (app.contact_menu["idx"] % len(cm_items))
        if sel_c:
            pygame.draw.rect(app.screen, proto_col, (px + 14, cy - 3, pw - 28, 28), border_radius=6)
            col = BG_COLOR
        else:
            col = TEXT_COLOR
        app.screen.blit(app.font_sm.render(lbl, True, col), (px + 22, cy + 2))
        cy += 32


def draw_pending_popup(app, w, h, proto_col):
    """Popup listy oczekujacych kontaktow."""
    # Lista oczekujących kontaktów (manual_add_contacts).
    pw, ph = 620, 340
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, WARN_COLOR, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render("Oczekujący kontakty", True, WARN_COLOR), (px + 20, py + 14))
    app.screen.blit(app.font_sm.render("[A] Zaakceptuj  [X] Odrzuć  [B] Wróć", True, MUTED_COLOR), (px + 20, py + 44))
    _pend_lst = pending_contacts_list(app.pending_contacts)
    _py = py + 78
    if not _pend_lst:
        app.screen.blit(app.font_sm.render("Brak oczekujących. Nowe osoby trafią tu,", True, TEXT_COLOR), (px + 20, _py))
        app.screen.blit(app.font_sm.render("gdy manual_add_contacts jest ON (Ustawienia).", True, TEXT_COLOR), (px + 20, _py + 24))
    else:
        for _pi, _pc in enumerate(_pend_lst[:8]):
            _is_sel = _pi == (app.pending_idx % len(_pend_lst))
            if _is_sel:
                pygame.draw.rect(app.screen, proto_col, (px + 14, _py - 3, pw - 28, 26), border_radius=6)
                _col = BG_COLOR
            else:
                _col = TEXT_COLOR
            app.screen.blit(app.font_sm.render(pending_contact_label(_pc)[:52], True, _col), (px + 22, _py))
            _py += 30


def draw_trace_popup(app, w, h, proto_col):
    """Popup wyniku traceroute."""
    pw, ph = 560, 170
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
    ty = py + 18
    for i, ln in enumerate(app.trace_popup):
        col = proto_col if i == 0 else TEXT_COLOR
        app.screen.blit(app.font_sm.render(ln[:54], True, col), (px + 20, ty))
        ty += 34
    app.screen.blit(app.font_sm.render("[A/B] Close", True, MUTED_COLOR), (px + 20, py + ph - 32))


def draw_status_popup(app, w, h, proto_col):
    """Popup statusu urzadzenia XIAO."""
    pw, ph = 520, 230
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render("XIAO Device Status ([A/B] Close)", True, proto_col), (px + 20, py + 14))
    st = app.xiao_status
    lines = [
        f"Name:   {st['name']}",
        f"Radio:  {st['freq']} | BW {st['bw']} | SF {st['sf']} | CR {st['cr']}",
        f"TX Pwr: {st['tx']}",
        f"Key:    {st['key']}",
        f"USB:    {', '.join(app.serial_ports) or 'None'} | Nodes: {len(app.nodes_list)}",
    ]
    sy = py + 56
    for ln in lines:
        app.screen.blit(app.font_sm.render(ln, True, TEXT_COLOR), (px + 20, sy))
        sy += 30


def draw_preset_popup(app, w, h):
    """Popup wyboru presetu radia."""
    pw, ph = 520, len(RADIO_PRESETS) * 40 + 60
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, ACCENT_COLOR, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render("Select Radio Preset ([A] Apply)", True, ACCENT_COLOR), (px + 20, py + 14))
    ry = py + 54
    for idx, p in enumerate(RADIO_PRESETS):
        sel = idx == app.preset_idx
        col = ACCENT_COLOR if sel else TEXT_COLOR
        pref = "> " if sel else "  "
        txt = f"{pref}{p[0]}: {p[1]} MHz (BW{p[2]} SF{p[3]} CR{p[4]})"
        app.screen.blit(app.font_sm.render(txt, True, col), (px + 20, ry))
        ry += 38


def draw_tab_menu(app):
    """Menu wyboru zakladki ([Menu])."""
    menu_rect = pygame.Rect(40, 70, 340, len(TABS) * 38 + 30)
    pygame.draw.rect(app.screen, PANEL_COLOR, menu_rect, border_radius=8)
    pygame.draw.rect(app.screen, ACCENT_COLOR, menu_rect, 2, border_radius=8)
    my = 86
    for idx, name in enumerate(TABS):
        sel = idx == app.menu_idx
        color = ACCENT_COLOR if sel else TEXT_COLOR
        prefix = "> " if sel else "  "
        app.screen.blit(app.font_md.render(prefix + name, True, color), (56, my))
        my += 36


def draw_status_bar(app, w, h):
    """Dolny pasek: podpowiedz klawiszy i linia statusu."""
    pygame.draw.rect(app.screen, PANEL_COLOR, (0, h - 68, w, 68))
    adv_s = f"{int(time.monotonic() - app.last_advert_ts)}s" if app.last_advert_ts else "--"
    rx_s = f"{int(time.monotonic() - app.last_rx_ts)}s" if app.last_rx_ts else "--"
    ctx_hint = chat_context_hint(app)
    snr_lbl = f" SNR:{app.last_rx_snr:+.1f}" if app.last_rx_snr is not None else ""
    hints_surf = app.font_sm.render(
        f"{ctx_hint} | Adv:{adv_s} RX:{rx_s}{snr_lbl}", True, MUTED_COLOR
    )
    app.screen.blit(hints_surf, (20, h - 62))
    status_surf = app.font_sm.render(
        app.status_line, True, WARN_COLOR if app.busy else TEXT_COLOR
    )
    app.screen.blit(status_surf, (20, h - 32))


def draw_qr_popup(app, w, h, proto_col):
    """Popup z kodem QR wlasnego kontaktu."""
    mat = app.qr_popup["matrix"]
    n_mod = len(mat)
    cell = max(4, min(8, 320 // max(1, n_mod)))
    qr_sz = n_mod * cell
    box_w = max(360, qr_sz + 48)
    box_h = qr_sz + 100
    bx = (w - box_w) // 2
    by = (h - box_h) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (bx, by, box_w, box_h), border_radius=12)
    pygame.draw.rect(app.screen, proto_col, (bx, by, box_w, box_h), 2, border_radius=12)
    title_s = app.font_md.render(f"My QR: {app.qr_popup['name']}", True, proto_col)
    app.screen.blit(title_s, (bx + (box_w - title_s.get_width()) // 2, by + 14))
    qx = bx + (box_w - qr_sz) // 2
    qy = by + 48
    pygame.draw.rect(app.screen, (255, 255, 255), (qx, qy, qr_sz, qr_sz))
    for r_i, row in enumerate(mat):
        for c_i, val in enumerate(row):
            if val:
                pygame.draw.rect(app.screen, (0, 0, 0), (qx + c_i * cell, qy + r_i * cell, cell, cell))
    hint_s = app.font_sm.render("[A / B] Close", True, MUTED_COLOR)
    app.screen.blit(hint_s, (bx + (box_w - hint_s.get_width()) // 2, by + box_h - 32))


def draw_tile_icon(app, kind, cx, cy, color):
    """Prosty symbol kafelka rysowany ksztaltami pygame (bez assetow)."""
    s = app.screen
    if kind == "chat":  # dymek czatu
        pygame.draw.rect(s, color, (cx - 26, cy - 24, 52, 36), border_radius=9)
        pygame.draw.polygon(s, color, [(cx - 16, cy + 10), (cx - 6, cy + 10), (cx - 16, cy + 24)])
        pygame.draw.rect(s, BG_COLOR, (cx - 16, cy - 12, 32, 4))
        pygame.draw.rect(s, BG_COLOR, (cx - 16, cy - 2, 22, 4))
    elif kind == "nodes":  # radar: kregi + blip
        pygame.draw.circle(s, color, (cx, cy), 28, 3)
        pygame.draw.circle(s, color, (cx, cy), 15, 2)
        pygame.draw.circle(s, color, (cx, cy), 4)
        pygame.draw.circle(s, color, (cx + 16, cy - 14), 5)
    elif kind == "map":  # pinezka mapy
        pygame.draw.circle(s, color, (cx, cy - 8), 15, 3)
        pygame.draw.circle(s, color, (cx, cy - 8), 5)
        pygame.draw.polygon(s, color, [(cx - 9, cy + 4), (cx + 9, cy + 4), (cx, cy + 22)])
    elif kind == "device":  # wtyczka USB
        pygame.draw.rect(s, color, (cx - 13, cy - 14, 26, 30), 4)
        pygame.draw.line(s, color, (cx - 7, cy - 14), (cx - 7, cy - 26), 3)
        pygame.draw.line(s, color, (cx + 7, cy - 14), (cx + 7, cy - 26), 3)
    elif kind == "radio":  # antena z falami
        pygame.draw.line(s, color, (cx, cy - 24), (cx, cy + 26), 3)
        pygame.draw.circle(s, color, (cx, cy - 24), 4)
        pygame.draw.arc(s, color, (cx - 30, cy - 30, 60, 60), -0.7, 0.7, 3)
        pygame.draw.arc(s, color, (cx - 30, cy - 30, 60, 60), math.pi - 0.7, math.pi + 0.7, 3)
    elif kind == "flash":  # blyskawica
        pygame.draw.polygon(s, color, [
            (cx + 8, cy - 28), (cx - 14, cy + 2), (cx - 3, cy + 2),
            (cx - 8, cy + 28), (cx + 14, cy - 2), (cx + 3, cy - 2),
        ])
    elif kind == "console":  # prompt ">_"
        t = app.font_md.render(">_", True, color)
        s.blit(t, (cx - t.get_width() // 2, cy - t.get_height() // 2))
    else:  # about: "i" w kole
        pygame.draw.circle(s, color, (cx, cy), 26, 3)
        t = app.font_md.render("i", True, color)
        s.blit(t, (cx - t.get_width() // 2, cy - t.get_height() // 2))


def draw_home(app, w, h, proto_col):
    """Ekran glowny: siatka kafelkow (launcher konsoli)."""
    rects = home_tile_rects(w, h)
    for i, tile in enumerate(HOME_TILES):
        x, y, tw, th = rects[i]
        sel = i == app.home_idx % len(HOME_TILES)
        pygame.draw.rect(app.screen, PANEL_COLOR, (x, y, tw, th), border_radius=12)
        pygame.draw.rect(app.screen, ACCENT_COLOR if sel else CARD_BORDER, (x, y, tw, th), 3 if sel else 1, border_radius=12)
        icon_col = ACCENT_COLOR if sel else proto_col
        cx = x + tw // 2
        draw_tile_icon(app, tile["icon"], cx, y + int(th * 0.36), icon_col)
        label = home_tile_label(tile, getattr(app, "lang", "EN"))
        lab_s = app.font_md.render(label, True, TEXT_COLOR)
        app.screen.blit(lab_s, (cx - lab_s.get_width() // 2, y + int(th * 0.58)))
        status = home_tile_status(app, tile)
        if status:
            st_s = app.font_sm.render(status, True, ACCENT_COLOR if sel else MUTED_COLOR)
            app.screen.blit(st_s, (cx - st_s.get_width() // 2, y + int(th * 0.76)))


def draw(app):
    """Render the current tab and status bar."""
    w, h = app.screen.get_size()
    app.screen.fill(BG_COLOR)

    # Full-Width Layout (Main Menu is on [Menu] button; Chat has right-side Contacts!)
    content_x = 14
    content_w = w - 28
    show_home = getattr(app, "show_home", False)
    home_title = ("Menu główne" if app.lang == "PL" else "Home") if show_home else None
    proto_col = draw_header(app, w, home_title)

    if show_home:
        draw_home(app, w, h, proto_col)
    else:
        if app.tab_idx == 1:  # mIRC Split: Left Window (Status/Chat) + Right Contacts Nicklist
            nick_w = 248
            chat_w = content_w - nick_w - 10
            nick_x = content_x + chat_w + 10
            ch_border = proto_col if app.focus == "content" else CARD_BORDER
            nk_border = proto_col if app.focus == "nicklist" else CARD_BORDER
            pygame.draw.rect(app.screen, PANEL_COLOR, (content_x, 68, chat_w, h - 144), border_radius=10)
            pygame.draw.rect(app.screen, ch_border, (content_x, 68, chat_w, h - 144), 2 if app.focus == "content" else 1, border_radius=10)
            pygame.draw.rect(app.screen, PANEL_COLOR, (nick_x, 68, nick_w, h - 144), border_radius=10)
            pygame.draw.rect(app.screen, nk_border, (nick_x, 68, nick_w, h - 144), 2 if app.focus == "nicklist" else 1, border_radius=10)
        else:
            pygame.draw.rect(app.screen, PANEL_COLOR, (content_x, 68, content_w, h - 144), border_radius=10)
            pygame.draw.rect(app.screen, proto_col, (content_x, 68, content_w, h - 144), 1, border_radius=10)
        y = 84
        cx = content_x + 16
        if app.tab_idx == 0:  # Device & Link
            draw_tab_device(app, cx, y, content_w, proto_col)
        elif app.tab_idx == 1:  # mIRC-style Mesh Chat + Right Contacts Nicklist
            draw_tab_chat(app, content_x, content_w, y, cx, h, proto_col)
        elif app.tab_idx == 2:  # Nodes & Contacts
            draw_tab_nodes(app, w, content_w, y, cx, proto_col)
        elif app.tab_idx == 3:  # Offline Map
            draw_tab_map(app, content_w, y, cx, h, proto_col)
        elif app.tab_idx == 4:  # Radio & Settings
            draw_tab_settings(app, content_w, y, cx, proto_col)
        elif app.tab_idx == 5:  # Flash & Range
            draw_tab_flash(app, content_w, y, cx, proto_col)
        elif app.tab_idx == 6:  # Console Logs
            draw_tab_console(app, y, cx, proto_col)
        elif app.tab_idx == 7:  # About
            draw_tab_about(app, y, cx, proto_col)

    if app.osk_open:
        draw_osk(app, w, h)
    if app.flash_popup is not None:
        draw_flash_popup(app, w, h)
    if app.contact_menu is not None:
        draw_contact_menu(app, w, h, proto_col)
    if app.pending_view:
        draw_pending_popup(app, w, h, proto_col)
    if app.trace_popup is not None:
        draw_trace_popup(app, w, h, proto_col)
    if app.status_popup:
        draw_status_popup(app, w, h, proto_col)
    if app.preset_popup:
        draw_preset_popup(app, w, h)
    if app.menu_open:
        draw_tab_menu(app)
    draw_status_bar(app, w, h)
    if app.qr_popup is not None:
        draw_qr_popup(app, w, h, proto_col)

    pygame.display.flip()
