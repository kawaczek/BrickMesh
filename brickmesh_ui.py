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

from brickmesh_connection import connection_mode_label, connection_status_pill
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
from brickmesh_radar import bearing_deg, compass_point, radar_entries
from brickmesh_rooms import room_post_precheck
from brickmesh_signal import chart_bars, signal_label, signal_stats
from brickmesh_suggest import apply_suggestion, suggest, word_frequencies
from brickmesh_contacts import build_contact_dict, parse_contact_line
from brickmesh_settings import save_settings
from brickmesh_screensaver import (
    next_screensaver_timeout,
    screensaver_timeout_label,
)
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

TABS = ["Device & Link", "Mesh Chat", "Nodes & Contacts", "Offline Map", "Radio", "Firmware", "App Settings", "Console Logs"]
SHORT_TABS = ["Device", "Chat", "Nodes", "Map", "Radio", "Firmware", "Settings", "Console"]
SHORT_TABS_PL = ["Urządzenie", "Czat", "Węzły", "Mapa", "Radio", "Firmware", "Ustawienia", "Konsola"]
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


# --- Podpowiedzi OSK (offline) + monit o hasło do pokoju --------------
# Podpowiedzi: Select (14) przełącza podświetlenie, Start (13)
# wstawia podświetloną. L1/R1 w OSK są zajęte (Shift / Spacja),
# więc nie mogą wybierać podpowiedzi.

def osk_suggestions(app):
    """Do 3 podpowiedzi dla aktualnie pisanego słowa (czyste).

    Źródła: własne wiadomości (po częstości), nazwy kontaktów /
    węzłów / pokoi, komendy po "/", wbudowana lista polskich słów
    (brickmesh_suggest). W trybie room_pw / ble_pin brak podpowiedzi
    (hasło i PIN to nie tekst do podpowiadania)."""
    if getattr(app, "osk_mode", "msg") in ("room_pw", "ble_pin"):
        return []
    draft = getattr(app, "draft_text", "") or ""
    freq = word_frequencies(getattr(app, "messages", None) or [])
    contacts = []
    for _e, (nm, _tid) in (getattr(app, "node_targets", None) or {}).items():
        contacts.append(nm)
    for nm in getattr(app, "nodes_list", None) or []:
        if nm not in contacts:
            contacts.append(nm)
    return suggest(draft, freq=freq, contacts=contacts)


def cycle_osk_suggestion(app):
    """Select w OSK: przełącz podświetlenie podpowiedzi (czyste)."""
    suggs = osk_suggestions(app)
    if not suggs:
        return 0
    idx = (getattr(app, "sugg_idx", 0) + 1) % len(suggs)
    app.sugg_idx = idx
    return idx


def apply_osk_suggestion(app):
    """Start w OSK: wstaw podświetloną podpowiedź (czyste).

    Zwraca True, gdy coś wstawiono. W czacie dokleja spację,
    w pozostałych polach — bez spacji."""
    suggs = osk_suggestions(app)
    if not suggs:
        return False
    idx = getattr(app, "sugg_idx", 0) % len(suggs)
    add_space = getattr(app, "osk_mode", "msg") == "msg"
    app.draft_text = apply_suggestion(
        getattr(app, "draft_text", "") or "", suggs[idx], add_space=add_space
    )
    app.sugg_idx = 0
    return True


def room_login_prompt_needed(app, tid):
    """Czy wejście na ten cel wymaga monitu o hasło do pokoju?

    Tylko pokoje (typ 3), w które nie jesteśmy zalogowani
    (brak wpisu w room_logins). Kanał #Public i zwykłe DM —
    nigdy. Brak room_logins / contact_types (np. atrapa w
    testach) = brak monitu, zachowanie jak dotąd."""
    types = getattr(app, "contact_types", None) or {}
    if types.get(str(tid).lower(), 1) != 3:
        return False
    logins = getattr(app, "room_logins", None)
    if logins is None:
        return False
    return not logins.is_logged_in(tid)


def open_room_password_prompt(app, name, tid):
    """Otwórz klawiaturę z hasłem do pokoju (monit o hasło).

    Cel czatu jest już ustawiony, więc po udanym logowaniu
    użytkownik od razu jest w pokoju. Zwraca False (cel
    ustawiony, ale jeszcze nie do pisania bez logowania)."""
    app.chat_target = (name, tid)
    app.osk_mode = "room_pw"
    app.draft_text = ""
    app.osk_open = True
    app.osk_row = 0
    app.osk_col = 0
    app.sugg_idx = 0
    app.log(f"Pokój {name}: wpisz hasło, żeby się zalogować.")
    return False


def set_chat_target(app, name, tid):
    """Ustaw cel czatu; pokój bez logowania otwiera monit o hasło.

    Zwraca True, gdy cel jest gotowy do pisania, False, gdy
    otwarto monit o hasło (cel i tak jest ustawiony, żeby po
    logowaniu od razu być w pokoju)."""
    if room_login_prompt_needed(app, tid):
        return open_room_password_prompt(app, name, tid)
    app.chat_target = (name, tid)
    if name not in getattr(app, "chat_channels", []):
        app.chat_channels.append(name)
    app.unread_dm.pop(name, None)
    app.tab_idx = 1
    app.focus = "content"
    app.selected_idx = 0
    app.log(f"Target: {name}")
    return True


def switch_tab(app, step):
    """L1/R1 poza czatem i OSK: poprzednia / następna zakładka (czyste).

    Przełączenie resetuje zaznaczenie kafelka i wychodzi z ekranu
    głównego; zwraca nowy tab_idx."""
    app.tab_idx = (getattr(app, "tab_idx", 0) + step) % len(TABS)
    app.selected_idx = 0
    app.show_home = False
    return app.tab_idx


# --- Wygaszacz ekranu ---------------------------------------------------
# Czarny ekran + gaszenie podświetlenia przez sysfs; pętla główna,
# radio i odbiór wiadomości działają dalej. Nowa wiadomość nie
# budzi ekranu — rośnie tylko licznik nieprzeczytanych.

def screensaver_state(app):
    """Stan wygaszacza aplikacji albo None (atrapa bez stanu)."""
    return getattr(app, "screensaver", None)


def screensaver_wake(app):
    """Obudź ekran, gdy wygaszacz jest aktywny. Zwraca True, gdy budził."""
    st = screensaver_state(app)
    if st is None or not st.active:
        return False
    st.exit()
    app.log("Wygaszacz: ekran włączony.")
    return True


def screensaver_tick(app):
    """Wywołane raz na klatkę z pętli run(): wygasz po timeout bezczynności.

    Nic nie wstrzymuje — tylko ustawia stan aktywny (draw() rysuje
    wtedy czarny ekran) i gasi podświetlenie. Gdy sysfs nie jest
    dostępny, loguje, że działa sam czarny ekran."""
    st = screensaver_state(app)
    if st is None:
        return False
    if st.should_enter():
        st.enter()
        if st.backlight_off:
            app.log("Wygaszacz: ekran ciemny, podświetlenie wyłączone (radio działa).")
        else:
            app.log("Wygaszacz: ekran ciemny (podświetlenie: brak dostępu do sysfs, radio działa).")
        return True
    return False


def screensaver_cycle_timeout(app):
    """Kafelek Ustawień: przełącz czas wygaszacza (30 s / 1 / 2 / 5 / 10 min / nigdy)."""
    st = screensaver_state(app)
    cur = getattr(app, "screensaver_timeout", 60)
    nxt = next_screensaver_timeout(cur)
    app.screensaver_timeout = nxt
    if st is not None:
        st.timeout = nxt
        st.note_activity()
    save_settings(app.protocol, app.preset_idx, app.lang, screensaver_timeout=nxt)
    app.log(f"Wygaszacz: {screensaver_timeout_label(nxt)}")
    return nxt


def screensaver_enter_now(app):
    """Kafelek Ustawień: wygaś ekran od razu (ręcznie)."""
    st = screensaver_state(app)
    if st is None:
        return False
    st.enter()
    app.log("Wygaszacz: ekran ciemny (radio działa).")
    return True
    app.selected_idx = 0
    app.focus = "content"
    app.show_home = False
    return app.tab_idx


def cycle_chat_window(app, step):
    """L1/R1 (i X/Y) w czacie: poprzednie / następne okno (czyste).

    Pokój bez logowania otwiera monit o hasło zamiast cichego
    wejścia — tak jak przy wyborze z listy."""
    channels = list(getattr(app, "chat_channels", None) or ["Status", "#Public"])
    cur = "Status" if getattr(app, "status_view", False) else (
        app.chat_target[0] if getattr(app, "chat_target", None) else "#Public"
    )
    if cur not in channels:
        channels.append(cur)
    nxt = channels[(channels.index(cur) + step) % len(channels)]
    if nxt == "Status":
        app.status_view = True
        app.chat_target = None
    elif nxt == "#Public":
        app.status_view = False
        app.chat_target = None
    else:
        app.status_view = False
        for _e, (nm, tid) in (getattr(app, "node_targets", None) or {}).items():
            if nm == nxt:
                set_chat_target(app, nm, tid)
                break
        else:
            app.chat_target = (nxt, nxt)
    app.unread_dm.pop(nxt, None)
    return nxt


def nicklist_items(app):
    """Pozycje prawej nicklisty czatu: Status, #Public, wezly, @You (czyste)."""
    return ["Status", "#Public (Ch 0)"] + app.nodes_list + [f"@{app.xiao_status['name']} (You)"]


def nodes_tab_items(app):
    """Pozycje listy zakladki Nodes & Contacts (bez stopki oczekujacych) (czyste).

    Ta sama dlugosc i kolejnosc co _nodes_items() (bez ostatniego
    wiersza "Pending Contacts (N)" — ten jest stopka w draw, a w
    handle_action lapie go galaz else), zeby handlery Y/L1/Select
    mapowaly selected_idx na ten sam wiersz co draw/handle_action.
    """
    return (
        ["Channel 0: Public"]
        + app.nodes_list
        + ["Refresh", "Import", "Add", "Export", "Show My QR", "Traceroute", "Pending"]
    )


def ble_scan_label(name, is_meshcore):
    """Etykieta urzadzenia BLE na liscie: radio MeshCore bez nazwy
    pokazuje sie jako "MeshCore radio", a nie jako kolejne "Unknown"."""
    if is_meshcore and (not name or name == "Unknown"):
        return "MeshCore radio"
    return name or "Unknown"


def ble_scan_window(devices, sel, max_rows=8):
    """Okno listy skanowania BLE: (start, pokazane), tak zeby wybrany
    wiersz zawsze byl widoczny. Czyste, bez pygame."""
    n = len(devices)
    if n == 0:
        return 0, []
    sel = max(0, min(sel, n - 1))
    if n <= max_rows:
        return 0, list(devices)
    start = max(0, min(sel - max_rows + 1, n - max_rows))
    return start, list(devices[start:start + max_rows])


def chat_context_hint(app):
    """Podpowiedz klawiszy na dolnym pasku dla biezacej zakladki/fokusa (czyste)."""
    if getattr(app, "osk_open", False):
        return "[A] Litera  [L1] Shift  [R1] Spacja  [Select] Podpowiedź  [Start] Wstaw  [B] Usuń"
    if getattr(app, "show_home", False):
        return "[A] Open  [D-pad] Choose  [Sel+Start] Exit"
    if app.tab_idx == 1:
        return "[A] Open  [Y] Contact Menu  [Sel] Trace  [Menu] Home" if app.focus == "nicklist" else "[A] Send  [Right] Contacts  [X/Y] Win  [Menu] Home"
    elif app.tab_idx == 2:
        return "[A] DM  [X] Refresh  [Y] Map  [Sel] Trace  [B] Back"
    elif app.tab_idx == 3:
        return "[A] Cache  [X/Y] Zoom  [Start] Set Pos  [B] Back"
    elif app.tab_idx == 6:
        return "[A] OK  [B] Back  [Wygaszacz: Ustawienia]"
    return "[A] OK  [B] Back  [Menu] Home  [Sel+Start] Exit"


# --- Ekran glowny (home): siatka kafelkow jak launcher konsoli ---------
# Kolejnosc kafelkow: najwazniejsze sekcje pierwsze; kazdy kafelek
# prowadzi do istniejacej zakladki (ten sam tab_idx co nawigacja [Menu]).
# Radio i Ustawienia to OSOBNE zakladki (4 i 6); "O aplikacji" nie jest
# kafelkiem — jest na dole Ustawien (pod-ekran about_view).
HOME_COLS = 3
HOME_TILES = [
    {"tab": 1, "icon": "chat", "label_en": "Chat", "label_pl": "Czat", "status": "chat"},
    {"tab": 2, "icon": "nodes", "label_en": "Nodes", "label_pl": "Węzły", "status": "nodes"},
    {"tab": 3, "icon": "map", "label_en": "Map", "label_pl": "Mapa", "status": "map"},
    {"tab": 0, "icon": "device", "label_en": "Device", "label_pl": "Urządzenie", "status": "device"},
    {"tab": 4, "icon": "radio", "label_en": "Radio", "label_pl": "Radio", "status": "radio"},
    {"tab": 5, "icon": "flash", "label_en": "Firmware", "label_pl": "Firmware", "status": "flash"},
    {"tab": 6, "icon": "gear", "label_en": "Settings", "label_pl": "Ustawienia", "status": "settings"},
    {"tab": 7, "icon": "console", "label_en": "Console", "label_pl": "Konsola", "status": "console"},
]


def home_tile_label(tile, lang="EN"):
    """Etykieta kafelka w jezyku aplikacji (czyste, bez pygame)."""
    return tile["label_pl"] if lang == "PL" else tile["label_en"]


# --- Ogolna siatka kafelkow (ten sam styl co ekran glowny) --------------
# Pomocniki czyste (bez pygame), wspolne dla ekranu glownego i wszystkich
# list/menu przerobionych na kafelki.

def grid_rects(x, y, w, h, count, cols=3, gap=14):
    """Prostokaty kafelkow (x, y, szer, wys) w podanym obszarze — czyste."""
    if count <= 0:
        return []
    rows = max(1, (count + cols - 1) // cols)
    tile_w = (w - (cols - 1) * gap) // cols
    tile_h = (h - (rows - 1) * gap) // rows
    rects = []
    for i in range(count):
        row, col = divmod(i, cols)
        rx = x + col * (tile_w + gap)
        ry = y + row * (tile_h + gap)
        rects.append((rx, ry, tile_w, tile_h))
    return rects


def grid_move(idx, dx, dy, count, cols=3):
    """Nowy indeks po ruchu D-padem po siatce — czyste.

    Ruch ograniczony do krawedzi; zejscie w dol w niepelnej ostatniej
    linii laduje na ostatnim istniejacym kafelku wiersza.
    """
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


def home_idx_for_tab(tab):
    """Indeks kafelka ekranu glownego dla danej zakladki — czyste."""
    for i, tile in enumerate(HOME_TILES):
        if tile["tab"] == tab:
            return i
    return 0


def home_tile_rects(w, h, count=None, cols=HOME_COLS):
    """Prostokaty kafelkow (x, y, szer, wys) dla ekranu w x h (czyste).

    Siatka wypelnia obszar miedzy naglowkiem (y=68) a dolnym paskiem
    (h-76), z marginesem 14 i odstepem 14 miedzy kafelkami.
    """
    if count is None:
        count = len(HOME_TILES)
    return grid_rects(14, 68, w - 28, h - 144, count, cols)


def home_move(idx, dx, dy, count=None, cols=HOME_COLS):
    """Nowy indeks kafelka po ruchu D-padem po siatce (czyste).

    Ruch ograniczony do krawedzi siatki; w niepelnej ostatniej linii
    zejscie w dol laduje na ostatnim istniejacym kafelku wiersza.
    """
    if count is None:
        count = len(HOME_TILES)
    return grid_move(idx, dx, dy, count, cols)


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


# --- Kafelki pozostalych list/menu (czyste dane) --------------------------
# Kazdy budowniczy zwraca liste {"icon", "label", "status"} w TEJ SAMEJ
# kolejnosci co dawna lista — indeks kafelka to ten sam selected_idx,
# ktory obsluguje handle_action, wiec akcje sie nie zmieniaja.

def device_tiles(app):
    """Kafelki zakladki Device: tylko polaczenie (7 stalych akcji).

    Wybor trybu USB / BLE jest tu (wczesniej byl w Ustawieniach),
    a pigulka statusu (Connected/Busy/Disconnected) rysowana jest
    nad kafelkami w draw_tab_device. "Connect" laczy wedlug
    wybranego trybu: USB od razu, BLE otwiera skan (wybor
    urzadzenia + PIN). Wyniki skanu BLE NIE robia tu kafelkow —
    zostaja w okienku skanowania (ble_scan_popup). Broadcast
    Advert przeniesiony do Radia (zakladka 4).
    """
    st = getattr(app, "xiao_status", None) or {}
    mode = getattr(app, "connection_mode", "usb")
    return [
        {"icon": "device", "label": "Tryb: USB", "status": "wybrany" if mode == "usb" else "[A] wybierz"},
        {"icon": "ble", "label": "Tryb: BLE", "status": "wybrany" if mode == "ble" else "[A] wybierz"},
        {"icon": "check", "label": "Connect", "status": "USB" if mode == "usb" else "BLE · skan"},
        {"icon": "power", "label": "Disconnect", "status": ""},
        {"icon": "scan", "label": "Scan BLE", "status": f"{len(getattr(app, 'ble_devices', None) or [])} found"},
        {"icon": "info", "label": "XIAO Status", "status": str(st.get("name", "--"))},
        {"icon": "reboot", "label": "Reboot XIAO", "status": ""},
    ]


def radio_tiles(app):
    """Kafelki zakladki Radio: tylko radio i mesh.

    MeshCore (8): preset, reczne, zapis, flood scope, path hash,
    protokol, Broadcast Advert (z Urzadzenia) i Range Test
    (z Firmware). Meshtastic (3): region, modem, protokol —
    advert i range test to funkcje MeshCore.
    """
    proto = getattr(app, "protocol", "MeshCore")
    if proto == "Meshtastic":
        return [
            {"icon": "globe", "label": "Set Region", "status": "EU_868"},
            {"icon": "radio", "label": "Set Modem", "status": "LONG_FAST"},
            {"icon": "refresh", "label": "Protocol", "status": f"{proto} → MeshCore"},
        ]
    p = RADIO_PRESETS[getattr(app, "preset_idx", 0) % len(RADIO_PRESETS)]
    return [
        {"icon": "radio", "label": "Radio Preset", "status": f"{p[0]} · {p[1]} MHz"},
        {"icon": "radio", "label": "Radio Manual", "status": "MHz, BW, SF, CR"},
        {"icon": "download", "label": "Save Preset", "status": f"→ XIAO · {p[0]}"},
        {"icon": "pin", "label": "Flood Scope", "status": getattr(app, "flood_scope", "") or "brak"},
        {"icon": "hash", "label": "Path Hash", "status": path_hash_label(getattr(app, "path_hash_mode", 0))},
        {"icon": "refresh", "label": "Protocol", "status": f"{proto} → Meshtastic"},
        {"icon": "advert", "label": "Broadcast Advert", "status": "send now"},
        {"icon": "ping", "label": "Range Test", "status": "Ping · RSSI/SNR"},
    ]


def settings_tiles(app):
    """Kafelki zakladki Ustawienia — tylko aplikacja.

    MeshCore (10): jezyk, czcionka, nazwa wezla, manual add,
    wygaszacz (czas + wygasz teraz), zaleznosci, aktualizacje
    i na dole "O aplikacji" (pod-ekran about_view). Meshtastic (8):
    bez nazwy wezla i manual add (to funkcje MeshCore). Radio
    i wybor trybu polaczenia sa w osobnych zakladkach (Radio 4,
    Urzadzenie 0).
    """
    proto = getattr(app, "protocol", "MeshCore")
    lang = getattr(app, "lang", "EN")
    font_pt = 18 + getattr(app, "font_delta", 0)
    base_app = [
        {"icon": "globe", "label": "Language", "status": lang},
        {"icon": "font", "label": "Font Size", "status": f"{font_pt}pt"},
    ]
    screensaver = [
        {"icon": "moon", "label": "Wygaszacz", "status": screensaver_timeout_label(getattr(app, "screensaver_timeout", 60))},
        {"icon": "moon", "label": "Wygasz ekran", "status": "teraz"},
    ]
    updates = [
        {"icon": "download", "label": "Install Dependencies", "status": "Wi-Fi · lib/"},
        {"icon": "download", "label": "Update BrickMesh", "status": "GitHub · main"},
        {"icon": "flask", "label": "Pobierz betę", "status": "GitHub · beta"},
        {"icon": "info", "label": "O aplikacji", "status": ""},
    ]
    if proto == "Meshtastic":
        return base_app + screensaver + updates
    mac = getattr(app, "manual_add_contacts", None)
    mac_s = "ON" if mac is True else "OFF" if mac is False else "?"
    xiao_name = str((getattr(app, "xiao_status", None) or {}).get("name", "--"))
    return base_app + [
        {"icon": "font", "label": "Node Name", "status": xiao_name},
        {"icon": "plus", "label": "Manual Add", "status": f"Contacts: {mac_s}"},
    ] + screensaver + updates


def connection_pill(app):
    """Pigulka statusu polaczenia (czysta, testowalna, bez pygame).

    Ikona pokazuje RZECZYWISTY transport aktywnej sesji
    (_mc_transport): znaczek Bluetooth tylko, gdy polaczenie jest
    po BLE, wtyczka tylko, gdy po USB. Bez aktywnej sesji pokazuje
    wybrany tryb (to, czym aplikacja bedzie sie laczyc), zeby przy
    Busy/OFFLINE tez bylo widac BLE albo USB.
    """
    connected = (
        getattr(app, "mc", None) is not None
        or getattr(app, "mt", None) is not None
    )
    transport = getattr(app, "_mc_transport", None)
    if connected and isinstance(transport, str) and transport.lower() in ("ble", "usb"):
        mode = transport.lower()
    elif getattr(app, "mt", None) is not None:
        mode = "usb"  # Meshtastic laczy sie tylko po USB.
    else:
        mode = getattr(app, "connection_mode", "usb")
    return connection_status_pill(
        mode,
        bool(getattr(app, "busy", False)),
        connected,
    )


def flash_tiles(app):
    """Kafelki zakladki Firmware: tylko flash.

    Odswiezenie katalogu + lista firmware do flashowania.
    Range Test i Traceroute przeniesione (odpowiednio do Radia
    i do Wezlow); "Login to Room" usuniety juz wczesniej (duplikat
    z menu kontaktu / /login w czacie).
    """
    tiles = [
        {"icon": "refresh", "label": "Refresh Firmware", "status": "Wi-Fi · GitHub"},
    ]
    for item in (getattr(app, "catalog", None) or []):
        cached = os.path.exists(os.path.join(FIRMWARE_DIR, item["filename"]))
        tiles.append({
            "icon": "flash",
            "label": str(item["name"]),
            "status": "[CACHED]" if cached else "[WIFI]",
        })
    return tiles


# Menu kontekstowe kontaktu (Y) — ta sama kolejnosc co stara lista.
CONTACT_MENU_TILES = [
    {"icon": "chat", "label": "Open Chat / DM", "status": ""},
    {"icon": "trace", "label": "Traceroute", "status": "Path Discovery"},
    {"icon": "map", "label": "Show on Map", "status": ""},
    {"icon": "key", "label": "Login to Room", "status": "Password..."},
    {"icon": "refresh", "label": "Reset Path", "status": "Routing"},
    {"icon": "power", "label": "Close", "status": ""},
]


def preset_tiles():
    """Kafelki wyboru presetu radia — ta sama kolejnosc co RADIO_PRESETS."""
    return [
        {"icon": "radio", "label": p[0], "status": f"{p[1]} MHz · BW{p[2]} SF{p[3]} CR{p[4]}"}
        for p in RADIO_PRESETS
    ]


def pending_tiles(app):
    """Kafelki oczekujacych kontaktow: etykieta = nazwa (klucz), status = typ."""
    tiles = []
    for c in pending_contacts_list(getattr(app, "pending_contacts", None)):
        full = pending_contact_label(c)
        if " — " in full:
            label, status = full.split(" — ", 1)
        else:
            label, status = full, ""
        tiles.append({"icon": None, "label": label, "status": status})
    return tiles



def handle_osk_action(app):
    """Handle A/Enter press inside the on-screen keyboard."""
    rows = osk_rows(app.osk_shift)
    key = rows[app.osk_row][app.osk_col]
    if key in ("SHIFT", "shift"):
        app.osk_shift = not app.osk_shift
        return
    if key == "SPACE":
        app.draft_text += " "
        app.sugg_idx = 0
    elif key == "DEL":
        app.draft_text = app.draft_text[:-1]
        app.sugg_idx = 0
    elif key == "SEND":
        keep_open = False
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
                # Klawiatura ZOSTAJE otwarta po wysłaniu hasła:
                # logowanie jest asynchroniczne, więc przy złym
                # haśle użytkownik widzi komunikat w czacie i może
                # poprawić hasło bez ponownego otwierania klawiatury.
                # Przy dobrym haśle zamyka ją sam przyciskiem CLOSE.
                keep_open = True
                app.run_in_thread(
                    app.login_room, app.chat_target[0], app.chat_target[1], app.draft_text.strip()
                )
                app.log("Logowanie do pokoju... (klawiatura zostaje otwarta)")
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
        elif app.osk_mode == "ble_pin":
            # PIN BLE do wybranego urzadzenia: 6 cyfr. Zly format nie
            # zamyka klawiatury — mozna poprawic i wyslac jeszcze raz.
            pin = app.draft_text.strip()
            if len(pin) == 6 and pin.isdigit() and app.ble_pin_target is not None:
                name, addr, _r, is_mc = app.ble_pin_target
                app.ble_pin = pin
                app.ble_pin_target = None
                app.run_in_thread(app.connect_ble_device, name, addr, is_mc)
            else:
                app.log("PIN BLE: 6 cyfr (np. 123456).")
                keep_open = True
        if not keep_open:
            app.draft_text = ""
            app.osk_open = False
    elif key == "CLOSE":
        app.osk_open = False
    else:
        app.draft_text += key
        app.sugg_idx = 0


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
            # Pokój bez logowania: set_chat_target otwiera monit
            # o hasło zamiast cichego wejścia do czatu.
            set_chat_target(app, nm, tid)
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
    if getattr(app, "ble_scan_popup", False):
        # Okienko skanowania BLE: [A] wybiera urzadzenie i otwiera
        # klawiature z PIN-em BLE (wypelnionym zapisanym PIN-em).
        if app.ble_devices:
            dev = app.ble_devices[app.ble_scan_idx % len(app.ble_devices)]
            app.ble_pin_target = dev
            app.ble_scan_popup = False
            app.osk_mode = "ble_pin"
            app.draft_text = app.ble_pin
            app.osk_row = 0
            app.osk_col = 0
            app.osk_open = True
        return
    if getattr(app, "show_home", False):
        # Ekran glowny: A wchodzi w wybrany kafelek.
        home_enter(app)
        return
    if app.osk_open:
        handle_osk_action(app)
        return
    if getattr(app, "about_view", False):
        # Pod-ekran "O aplikacji" (z dolu Ustawien): [A] wraca.
        app.about_view = False
        return

    if app.tab_idx == 0:  # Device — tylko polaczenie (7 stalych akcji).
        # Urzadzenia BLE NIE sa kafelkami: wybor urzadzenia odbywa
        # sie w okienku skanowania (ble_scan_popup -> PIN -> laczenie).
        total = 7
        sel = app.selected_idx % total
        if sel == 0:
            # Wybor trybu: USB (zapamietywany).
            if hasattr(app, "set_connection_mode"):
                app.set_connection_mode("usb")
            else:
                app.log("Tryb polaczenia: brak obslugi w tej wersji.")
        elif sel == 1:
            # Wybor trybu: BLE (zapamietywany). Przelaczenie na
            # BLE rozlacza biezaca sesje USB.
            if hasattr(app, "set_connection_mode"):
                app.set_connection_mode("ble")
            else:
                app.log("Tryb polaczenia: brak obslugi w tej wersji.")
        elif sel == 2:
            # Connect wedlug wybranego trybu: USB od razu, BLE
            # otwiera skan (wybor urzadzenia + PIN).
            if getattr(app, "connection_mode", "usb") == "ble":
                app.open_ble_scan()
            else:
                app.run_in_thread(app.connect_usb_meshcore)
        elif sel == 3:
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
        elif sel == 4:
            app.open_ble_scan()
        elif sel == 5:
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
        elif sel == 6:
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
                nm, tid = app.node_targets.get(entry, (entry, entry))
                set_chat_target(app, nm, tid)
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
            nm, tid = app.node_targets.get(entry, (entry, entry))
            set_chat_target(app, nm, tid)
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
        elif sel == len(app.nodes_list) + 6:
            # Traceroute do biezacego celu (wybranego wczesniej
            # DM-em); przeniesiony tu z Firmware.
            if app.chat_target is not None:
                app.run_in_thread(app.run_traceroute, app.chat_target[0], app.chat_target[1])
            else:
                app.log("Select a node in Nodes tab first!")
        else:
            # Ostatnia pozycja stopki: lista oczekujących.
            app.pending_view = True
            app.pending_idx = 0
            app.log(f"Oczekujący: {len(app.pending_contacts)} — [A] zaakceptuj, [X] odrzuć, [B] wróć")
    elif app.tab_idx == 3:  # Offline Map
        app.run_in_thread(app.download_map_tile)
    elif app.tab_idx == 4:  # Radio — tylko radio i mesh.
        # Kolejnosc jak w radio_tiles(): MeshCore 0-7, Meshtastic 0-2.
        if app.protocol == "Meshtastic":
            sel = app.selected_idx % 3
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
        else:
            sel = app.selected_idx % 8
            if sel == 0:
                app.preset_popup = True
            elif sel == 1:
                app.osk_mode = "radio"
                p = RADIO_PRESETS[app.preset_idx]
                app.draft_text = f"{p[1]},{p[2]},{p[3]},{p[4]}"
                app.osk_open = True
            elif sel == 2:
                if app.mc is None:
                    app.log("Connect to XIAO first.")
                else:
                    p = RADIO_PRESETS[app.preset_idx]
                    asyncio.run_coroutine_threadsafe(
                        app.mc.commands.set_radio(p[1], p[2], p[3], p[4]), app._loop
                    )
                    app.log(f"Saved to XIAO: {p[0]} ({p[1]} MHz)")
            elif sel == 3:
                # Region MeshCore (flood scope): OSK, puste = brak.
                app.osk_mode = "flood_scope"
                app.draft_text = (app.flood_scope or "").lstrip("#")
                app.osk_open = True
                app.osk_row = 0
                app.osk_col = 0
                app.log("Region (puste = brak): wpisz np. gorzow")
            elif sel == 4:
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
            elif sel == 5:
                app.protocol = "Meshtastic"
                app.selected_idx = 0
                save_settings(app.protocol, app.preset_idx, app.lang)
                # Lazy import: detect_serial_ports mieszka w brickmesh.py,
                # a import na gorze modulu dalby import cykliczny.
                from brickmesh import detect_serial_ports
                app.serial_ports = detect_serial_ports()
                app.log(f"Protocol: {app.protocol} | Ports: {', '.join(app.serial_ports) or 'none'}")
            elif sel == 6:
                # Broadcast Advert — przeniesiony tu z Urzadzenia.
                app.run_in_thread(app.apply_config_action, 2)
            elif sel == 7:
                # Range Test — przeniesiony tu z Firmware.
                app.run_in_thread(app.run_range_ping)
    elif app.tab_idx == 5:  # Firmware — tylko flash.
        total = 1 + len(app.catalog)
        sel = app.selected_idx % total
        if sel == 0:
            app.run_in_thread(app.refresh_github_catalog)
        elif app.catalog:
            item = app.catalog[sel - 1]
            app.run_in_thread(app.download_and_flash, item)
    elif app.tab_idx == 6:  # Ustawienia — tylko aplikacja.
        # Kolejnosc jak w settings_tiles(): MeshCore 0-9,
        # Meshtastic 0-7; ostatni kafelek to "O aplikacji".
        if app.protocol == "Meshtastic":
            sel = app.selected_idx % 8
            if sel == 0:
                app.lang = "PL" if app.lang == "EN" else "EN"
                save_settings(app.protocol, app.preset_idx, app.lang)
                app.log(f"Language: {app.lang}")
            elif sel == 1:
                app.cycle_font_size(2)
            elif sel == 2:
                screensaver_cycle_timeout(app)
            elif sel == 3:
                screensaver_enter_now(app)
            elif sel == 4:
                app.run_in_thread(app.install_dependencies_wifi)
            elif sel == 5:
                app.run_in_thread(app.update_from_github)
            elif sel == 6:
                # Pobierz betę (branch testowy) z GitHuba.
                app.run_in_thread(lambda: app.update_from_github(app.BETA_BRANCH))
            elif sel == 7:
                app.about_view = True
        else:
            sel = app.selected_idx % 10
            if sel == 0:
                app.lang = "PL" if app.lang == "EN" else "EN"
                save_settings(app.protocol, app.preset_idx, app.lang)
                app.log(f"Language: {app.lang}")
            elif sel == 1:
                app.cycle_font_size(2)
            elif sel == 2:
                app.osk_mode = "name"
                app.draft_text = "BrickMesh"
                app.osk_open = True
            elif sel == 3:
                # Manual Add Contacts on/off (oczekujący).
                app.run_in_thread(app._toggle_manual_add_thread)
            elif sel == 4:
                screensaver_cycle_timeout(app)
            elif sel == 5:
                screensaver_enter_now(app)
            elif sel == 6:
                app.run_in_thread(app.install_dependencies_wifi)
            elif sel == 7:
                app.run_in_thread(app.update_from_github)
            elif sel == 8:
                # Pobierz betę (branch testowy) z GitHuba.
                app.run_in_thread(lambda: app.update_from_github(app.BETA_BRANCH))
            elif sel == 9:
                # "O aplikacji" — pod-ekran, nie osobna zakladka.
                app.about_view = True


def handle_nav(app, dx, dy):
    """Handle D-pad / arrow navigation."""
    if app.status_popup:
        app.status_popup = False
        return
    if app.contact_menu is not None:
        # Menu kontaktu to siatka kafelkow 3x2 — D-pad w 2 osiach.
        app.contact_menu["idx"] = grid_move(app.contact_menu["idx"], dx, dy, len(CONTACT_MENU_TILES), cols=3)
        return
    if app.preset_popup:
        # Wybór presetu to siatka kafelkow 2x2 — D-pad w 2 osiach.
        app.preset_idx = grid_move(app.preset_idx, dx, dy, len(RADIO_PRESETS), cols=2)
        return
    if getattr(app, "ble_scan_popup", False):
        # Okienko skanowania BLE: D-pad chodzi po liscie urzadzen.
        if app.ble_devices:
            n = len(app.ble_devices)
            app.ble_scan_idx = (app.ble_scan_idx + dx + dy) % n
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
        # Oczekujacy to siatka kafelkow 2 kolumny — D-pad w 2 osiach.
        n_pend = len(pending_contacts_list(app.pending_contacts))
        app.pending_idx = grid_move(app.pending_idx, dx, dy, n_pend, cols=2)
        return

    if getattr(app, "about_view", False):
        # Pod-ekran "O aplikacji": D-pad nic nie robi ([A]/[B] wraca).
        return

    if getattr(app, "show_home", False):
        # Ekran glowny: D-pad porusza sie po siatce kafelkow.
        app.home_idx = home_move(app.home_idx, dx, dy)
        return

    if app.tab_idx == 0:  # Device — siatka kafelkow 3 kolumny
        app.selected_idx = grid_move(app.selected_idx, dx, dy, len(device_tiles(app)), cols=3)
        return
    if app.tab_idx == 4:  # Radio — siatka kafelkow 4 kolumny
        app.selected_idx = grid_move(app.selected_idx, dx, dy, len(radio_tiles(app)), cols=4)
        return
    if app.tab_idx == 5:  # Firmware — siatka kafelkow 3 kolumny
        app.selected_idx = grid_move(app.selected_idx, dx, dy, len(flash_tiles(app)), cols=3)
        return
    if app.tab_idx == 6:  # Ustawienia — siatka kafelkow 4 kolumny
        app.selected_idx = grid_move(app.selected_idx, dx, dy, len(settings_tiles(app)), cols=4)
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
        elif event.type in (pygame.KEYDOWN, pygame.JOYHATMOTION, pygame.JOYBUTTONDOWN):
            # Wygaszacz: dowolny przycisk / D-pad budzi ekran i jest
            # "zjedzony" (nie wywołuje akcji) — przywraca podświetlenie
            # do poprzedniej wartości. QUIT działa też przy wygaszonym.
            if screensaver_wake(app):
                continue
            _handle_input_event(app, event)
            st = screensaver_state(app)
            if st is not None:
                st.note_activity()
        # (inne typy zdarzeń: ignorowane)


def _handle_input_event(app, event):
    """Klawiatura / D-pad / przyciski — dawna treść handle_events()."""
    if True:
        if event.type == pygame.KEYDOWN:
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
                elif getattr(app, "ble_scan_popup", False):
                    app.ble_scan_popup = False
                elif app.osk_open:
                    app.draft_text = app.draft_text[:-1]
                elif app.pending_view:
                    app.pending_view = False
                elif getattr(app, "about_view", False):
                    # B w pod-ekranie "O aplikacji" wraca do Ustawien.
                    app.about_view = False
                elif app.focus == "nicklist":
                    app.focus = "content"
                elif not getattr(app, "show_home", False):
                    # B w dowolnej zakladce wraca na ekran glowny.
                    app.show_home = True
            elif event.button == 8 and app.osk_open:  # L1 in OSK -> Shift
                app.osk_shift = not app.osk_shift
            elif event.button == 9 and app.osk_open:  # R1 in OSK -> Space
                app.draft_text += " "
                app.sugg_idx = 0
            elif event.button == 14 and app.osk_open:  # Select in OSK -> next suggestion
                cycle_osk_suggestion(app)
            elif event.button == 13 and app.osk_open:  # Start in OSK -> insert suggestion
                apply_osk_suggestion(app)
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
            elif event.button in (8, 9):  # L1/R1
                # Czat: przełączanie okien; ekran główny: ruch po
                # kafelkach; Węzły: R1 = strona w dół (+8); reszta:
                # poprzednia / następna zakładka. L1 w Węzłach
                # (Edycja kontaktu) łapie wcześniejsza gałąź.
                step = -1 if event.button == 8 else 1
                if app.tab_idx == 1:
                    cycle_chat_window(app, step)
                elif getattr(app, "show_home", False):
                    app.home_idx = (app.home_idx + step) % len(HOME_TILES)
                elif app.tab_idx == 2:
                    total = len(app._nodes_items())
                    app.selected_idx = max(0, min(total - 1, app.selected_idx + step * 8))
                else:
                    switch_tab(app, step)
            elif event.button in (6, 7) and app.tab_idx == 1:  # X/Y in Chat -> Cycle mIRC windows
                step = 1 if event.button == 6 else -1
                cycle_chat_window(app, step)
            elif event.button == 6 and app.tab_idx == 2:  # X -> Refresh Nodes / w widoku oczekujących: odrzuć zaznaczonego
                if app.pending_view:
                    _lst = pending_contacts_list(app.pending_contacts)
                    if _lst:
                        _c = _lst[app.pending_idx % len(_lst)]
                        app.run_in_thread(app.reject_pending_contact, _c["pubkey"])
                else:
                    app.run_in_thread(app.refresh_nodes)
            elif event.button == 7 and app.tab_idx == 2:  # Y -> Show node on Map
                total = len(app._nodes_items())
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
                total = len(app._nodes_items())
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
            elif event.button == 12:  # Menu button opens home grid
                if not getattr(app, "show_home", False):
                    app.home_idx = home_idx_for_tab(app.tab_idx)
                    app.show_home = True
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
    # Tryb ble_pin: nad polem wpisywania nazwa wybranego urzadzenia,
    # a PIN pokazywany jest gwiazdkami.
    is_pin = getattr(app, "osk_mode", "") == "ble_pin"
    top = 34 if is_pin else 0
    # Pasek podpowiedzi (3 pigułki) — tylko gdy są podpowiedzi;
    # w trybach hasła/PIN-u osk_suggestions() zwraca [].
    suggs = osk_suggestions(app)
    sugg_h = 56 if suggs else 0
    ow, oh = w - 36, 336 + top + sugg_h
    ox, oy = 18, h - oh - 72
    pygame.draw.rect(app.screen, PANEL_COLOR, (ox, oy, ow, oh), border_radius=12)
    pygame.draw.rect(app.screen, ACCENT_COLOR, (ox, oy, ow, oh), 2, border_radius=12)

    if is_pin:
        tgt = getattr(app, "ble_pin_target", None)
        tname = ble_scan_label(tgt[0], tgt[3]) if tgt else "?"
        label = f"BLE PIN — {tname}"[:44]
        app.screen.blit(app.font_md.render(label, True, ACCENT_COLOR), (ox + 14, oy + 12))

    # Input box
    pygame.draw.rect(app.screen, BG_COLOR, (ox + 14, oy + 12 + top, ow - 28, 44), border_radius=8)
    pygame.draw.rect(app.screen, CARD_BORDER, (ox + 14, oy + 12 + top, ow - 28, 44), 1, border_radius=8)
    shown = ("*" * len(app.draft_text)) if is_pin else app.draft_text
    draft_surf = app.font_md.render(f"> {shown[-36:]}_", True, TEXT_COLOR)
    app.screen.blit(draft_surf, (ox + 24, oy + 22 + top))

    # Pasek podpowiedzi: Select przełącza, Start wstawia.
    if suggs:
        sx = ox + 14
        sy = oy + 68 + top
        sel_sugg = getattr(app, "sugg_idx", 0) % len(suggs)
        for i, s in enumerate(suggs):
            surf = app.font_sm.render(s, True, BG_COLOR if i == sel_sugg else TEXT_COLOR)
            pw = surf.get_width() + 24
            bg = ACCENT_COLOR if i == sel_sugg else BG_COLOR
            pygame.draw.rect(app.screen, bg, (sx, sy, pw, 44), border_radius=8)
            pygame.draw.rect(app.screen, ACCENT_COLOR if i == sel_sugg else CARD_BORDER, (sx, sy, pw, 44), 2 if i == sel_sugg else 1, border_radius=8)
            app.screen.blit(surf, (sx + 12, sy + 12))
            sx += pw + 8

    rows = osk_rows(app.osk_shift)
    y = oy + 68 + top + sugg_h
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


def draw_transport_icon(surface, cx, cy, kind, color, scale=1.0):
    """Czytelny znaczek transportu rysowany ksztaltami pygame (nie emoji).

    kind="ble": prawdziwa runa Bluetooth (pion + dwa trojkaty +
    skrzyzowane przekatne), a nie sam romb — romb byl za maly
    i nie do rozpoznania w pigulce. kind="device"/"usb": wtyczka
    USB z bolcami i kablem. scale=1 daje ikone ok. 22 px wysokosci
    (gorna pigulka), scale=2 ikone kafelka.
    """
    def p(dx, dy):
        return (int(round(cx + dx * scale)), int(round(cy + dy * scale)))

    width = max(2, int(round(3 * scale)))
    if kind == "ble":
        # Pion runy.
        pygame.draw.line(surface, color, p(0, -11), p(0, 11), width)
        # Gorny trojkat + przekatna w dol w lewo.
        pygame.draw.lines(surface, color, False,
                          [p(0, -11), p(8, -5), p(-7, 6)], width)
        # Dolny trojkat + przekatna w gore w lewo.
        pygame.draw.lines(surface, color, False,
                          [p(-7, -6), p(8, 5), p(0, 11)], width)
    else:
        # Wtyczka USB: korpus, dwa bolce i krotki kabel.
        x0, y0 = p(-6, -3)
        x1, y1 = p(6, 7)
        pygame.draw.rect(surface, color, (x0, y0, x1 - x0, y1 - y0), width)
        pygame.draw.line(surface, color, p(-3, -3), p(-3, -9), width)
        pygame.draw.line(surface, color, p(3, -3), p(3, -9), width)
        pygame.draw.line(surface, color, p(0, 7), p(0, 11), width)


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
    # Znaczek transportu OBOK napisu CONNECTED/BUSY/OFFLINE w gornej
    # pigulce (widocznej na kazdej zakladce i ekranie glownym):
    # runa Bluetooth = sesja BLE, wtyczka = sesja USB. Bez tego
    # Lukasz nie widzial, czy jest po BT — ikona byla tylko
    # w zakladce Urzadzenie.
    icon_w = 24
    bw = icon_w + badge.get_width() + 18
    bx_pill = bat_x - bw - 10
    pygame.draw.rect(app.screen, badge_col, (bx_pill, 20, bw, 28), border_radius=14)
    draw_transport_icon(app.screen, bx_pill + 15, 34,
                        connection_pill(app)["icon"], BG_COLOR)
    app.screen.blit(badge, (bx_pill + 9 + icon_w, 24))

    # Protocol Pill next to Status Pill
    p_surf = app.font_sm.render(app.protocol.upper(), True, BG_COLOR)
    pw_pill = p_surf.get_width() + 18
    px_pill = bx_pill - pw_pill - 10
    pygame.draw.rect(app.screen, proto_col, (px_pill, 20, pw_pill, 28), border_radius=14)
    app.screen.blit(p_surf, (px_pill + 9, 24))
    return proto_col


def draw_connection_pill(app, x, y):
    """Pigulka statusu polaczenia w Urzadzeniu: ikona trybu + stan.

    Ikona to symbol Bluetooth (runa rysowana ksztaltami pygame, nie
    emoji) dla BLE albo wtyczka USB dla USB. Kolor: zielony =
    Connected, zolty = Busy, czerwony = Disconnected. Zwraca
    wysokosc pigulki (36), zeby zakladka mogla przesunac kafelki.
    """
    pill = connection_pill(app)
    col = {"accent": ACCENT_COLOR, "warn": WARN_COLOR, "error": ERR_COLOR}[pill["color"]]
    label = pill["label"]
    surf = app.font_sm.render(label, True, BG_COLOR)
    # Duza, czytelna ikona transportu (28 px) + odstep + tekst.
    pw = 28 + 8 + surf.get_width() + 18
    ph = 36
    pygame.draw.rect(app.screen, col, (x, y, pw, ph), border_radius=18)
    draw_transport_icon(app.screen, x + 18, y + ph // 2,
                        pill["icon"], BG_COLOR, scale=1.25)
    app.screen.blit(surf, (x + 36, y + (ph - surf.get_height()) // 2))
    return ph


def draw_tab_device(app, cx, y, content_w, proto_col):
    """Zakladka 0: Device & Connection — siatka kafelkow."""
    app.screen.blit(app.font_md.render("Device & Connection", True, proto_col), (cx, y))
    y += 32
    # Pigulka statusu polaczenia: tryb (BLE z symbolem BT / USB)
    # + stan (Connected / Busy / Disconnected).
    y += draw_connection_pill(app, cx, y) + 10
    tiles = device_tiles(app)
    sel = app.selected_idx % len(tiles)
    w, h = app.screen.get_size()
    bottom = h - 76
    # Dolne 2 linie: porty USB i status XIAO (jak dawniej pod lista).
    reserve = 58
    rects = grid_rects(cx, y, content_w - 32, bottom - 8 - reserve - y, len(tiles), cols=3, gap=12)
    for i, tile in enumerate(tiles):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, proto_col)
    ly = bottom - reserve + 4
    ports_txt = ", ".join(app.serial_ports) if app.serial_ports else "None detected"
    app.screen.blit(app.font_sm.render(f"USB Ports: {ports_txt}", True, MUTED_COLOR), (cx, ly))
    st = app.xiao_status
    app.screen.blit(app.font_sm.render(f"XIAO: {st['name']} | {st['freq']} | TX {st['tx']}", True, MUTED_COLOR), (cx, ly + 24))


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
    # Radar na żywo (brickmesh_radar.py): wpisy posortowane po
    # odległości, z namiarami i kierunkiem kompasu. Bez własnej
    # pozycji — centrum mapy (domyślnie Gorzów 52.731, 15.228).
    clat = app.self_lat if app.self_lat is not None else app.map_lat
    clon = app.self_lon if app.self_lon is not None else app.map_lon
    entries = radar_entries(
        clat, clon, getattr(app, "node_coords", None) or {},
        getattr(app, "contact_types", None) or {},
    )
    max_km = max([1.0] + [e["dist_km"] * 1.15 for e in entries])
    sel_info = f"R={max_km:.1f}km ({len(entries)} GPS)"
    for e in entries:
        brg = math.radians(e["bearing_deg"])
        rpx = min(rr - 8, (e["dist_km"] / max_km) * (rr - 8))
        nx = int(rx + rpx * math.sin(brg))
        ny = int(ry - rpx * math.cos(brg))
        is_cur = e["name"] == sel_nm
        if is_cur:
            pygame.draw.line(app.screen, proto_col, (rx, ry), (nx, ny), 2)
            pygame.draw.circle(app.screen, proto_col, (nx, ny), 6)
            deg = int(e["bearing_deg"])
            sel_info = f"{e['dist_km']:.1f}km {deg}°{e['compass']}"
        else:
            pygame.draw.circle(app.screen, WARN_COLOR, (nx, ny), 4)
    app.screen.blit(app.font_sm.render(sel_info, True, TEXT_COLOR), (rx - rr, ry + rr + 8))
    # Lista radaru pod kołem: 5 najbliższych węzłów z odległością,
    # namiarami i typem (user / repeater / room / sensor).
    radar_y = ry + rr + 30
    if not entries:
        app.screen.blit(
            app.font_sm.render("Brak węzłów z GPS", True, MUTED_COLOR),
            (rx - rr, radar_y),
        )
    for e in entries[:5]:
        line = (
            f"{e['name'][:12]} {e['dist_km']:.1f}km "
            f"{int(e['bearing_deg'])}°{e['compass']} {e['type_label'][:4]}"
        )
        col = proto_col if e["name"] == sel_nm else TEXT_COLOR
        app.screen.blit(app.font_sm.render(line, True, col), (rx - rr, radar_y))
        radar_y += 20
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
            if app.self_lat is not None and app.self_lon is not None:
                _brg = bearing_deg(app.self_lat, app.self_lon, nlat, nlon)
                d_txt += f" {int(_brg)}°{compass_point(_brg)}"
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


def draw_tab_radio(app, content_w, y, cx, proto_col):
    """Zakladka 4: Radio — siatka kafelkow + wykres SNR.

    Dolny obszar: wykres slupkowy SNR z prawdziwych odebranych
    wiadomosci (brickmesh_signal.py, max 50 pomiarow) — etykieta
    z aktualna wartoscia, min/max i trendem — oraz 2 ostatnie
    linie z Range Testu (rssi_history, bez zmian).
    """
    app.screen.blit(app.font_md.render("Radio & Mesh", True, proto_col), (cx, y))
    y += 32
    tiles = radio_tiles(app)
    sel = app.selected_idx % len(tiles)
    w, h = app.screen.get_size()
    bottom = h - 76
    rssi = app.rssi_history[-2:]
    stats = signal_stats(getattr(app, "signal_history", None) or [])
    bars = chart_bars(getattr(app, "signal_history", None) or [], width=20)
    reserve = 22 + (52 if bars else 0) + len(rssi) * 22 + 8
    rects = grid_rects(cx, y, content_w - 32, bottom - 8 - reserve - y, len(tiles), cols=4, gap=12)
    for i, tile in enumerate(tiles):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, proto_col)
    ly = bottom - 8 - reserve + 4
    app.screen.blit(app.font_sm.render(signal_label(stats), True, TEXT_COLOR), (cx, ly))
    ly += 22
    if bars:
        bw = max(4, (content_w - 32) // len(bars) - 2)
        bx = cx
        base = ly + 44
        for bv in bars:
            bh = max(2, int(bv * 40))
            pygame.draw.rect(app.screen, proto_col, (bx, base - bh, bw, bh))
            bx += bw + 2
        ly += 52
    for line in rssi:
        app.screen.blit(app.font_sm.render(line, True, MUTED_COLOR), (cx, ly))
        ly += 22


def draw_tab_settings(app, content_w, y, cx, proto_col):
    """Zakladka 6: App Settings — siatka kafelkow.

    Uwaga: ogon logow, ktory dawniej wisial pod lista, zniknal z tej
    zakladki — logi w calosci sa w zakladce Konsola. Ostatni kafelek
    ("O aplikacji") otwiera pod-ekran about_view zamiast zakladki.
    """
    if getattr(app, "about_view", False):
        draw_tab_about(app, y, cx, proto_col)
        return
    app.screen.blit(app.font_md.render("App Settings", True, proto_col), (cx, y))
    y += 32
    tiles = settings_tiles(app)
    sel = app.selected_idx % len(tiles)
    w, h = app.screen.get_size()
    bottom = h - 76
    rects = grid_rects(cx, y, content_w - 32, bottom - 8 - y, len(tiles), cols=4, gap=12)
    for i, tile in enumerate(tiles):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, proto_col)


def draw_tab_flash(app, content_w, y, cx, proto_col):
    """Zakladka 5: Firmware — siatka kafelkow.

    Dolny obszar (jak dawniej): opis roli zaznaczonego firmware.
    Pomiary RSSI z Range Testu sa teraz w zakladce Radio.
    """
    app.screen.blit(app.font_md.render("Flash XIAO Firmware", True, proto_col), (cx, y))
    y += 32
    tiles = flash_tiles(app)
    sel = app.selected_idx % len(tiles)
    w, h = app.screen.get_size()
    bottom = h - 76
    desc = None
    if sel >= 1 and app.catalog:
        desc = get_role_description(app.catalog[sel - 1]["name"])
    reserve = 26 if desc else 0
    rects = grid_rects(cx, y, content_w - 32, bottom - 8 - reserve - y, len(tiles), cols=3, gap=12)
    for i, tile in enumerate(tiles):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, proto_col)
    ly = bottom - 8 - reserve + 4
    if desc:
        app.screen.blit(app.font_sm.render(f"Info: {desc}", True, WARN_COLOR), (cx, ly))
        ly += 26


def draw_tab_console(app, y, cx, proto_col):
    """Zakladka 7: Console Logs."""
    app.screen.blit(app.font_md.render("Live Console (XIAO & App Logs)", True, proto_col), (cx, y))
    y += 32
    for log_line in app.logs[-16:]:
        app.screen.blit(app.font_sm.render(log_line[:68], True, TEXT_COLOR), (cx, y))
        y += 22


def draw_tab_about(app, y, cx, proto_col):
    """Pod-ekran "O aplikacji" (z dolu Ustawien, tab 6)."""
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
        ("  [L1/R1] Poprz./nast. zakladka (w Czacie: okna czatu)", TEXT_COLOR),
        ("  [L1] w Wezlach: Edycja kontaktu   [R1] w Wezlach: strona w dol", TEXT_COLOR),
        ("  Klawiatura: [L1] Shift  [R1] Spacja  [Select] podpowiedz", TEXT_COLOR),
        ("  [Start] wstaw podpowiedz  (podpowiedzi offline, z Twoich wiadomosci)", TEXT_COLOR),
        ("", TEXT_COLOR),
        ("mIRC Chat & Contacts:", proto_col),
        ("  #Room (Room Server) | -Repeater | User | @You | Status window", TEXT_COLOR),
        ("  Commands: /advert  /ping  /trace  /login <pw>  /clear", TEXT_COLOR),
        ("  DM: wysylka czeka na ACK (brak ACK = nie doszlo).", TEXT_COLOR),
        ("  Pokoj: najpierw /login <haslo>. Kanal: bez potwierdzenia.", TEXT_COLOR),
        ("  Wejscie na pokoj bez logowania otwiera monit o haslo.", TEXT_COLOR),
        ("  Oczekujacy: Nodes -> Pending Contacts ([A] akceptuj).", TEXT_COLOR),
        ("  Region i hash sciezki: Radio (flood scope / path hash).", TEXT_COLOR),
        ("  Radar na zywo: Wezly (odleglosc, namiar, typ) + Mapa.", TEXT_COLOR),
        ("  Wykres SNR: Radio (dolny obszar, ostatnie 50 pomiarow).", TEXT_COLOR),
        ("  Wygaszacz: Ustawienia (30 s / 1 / 2 / 5 / 10 min / nigdy,", TEXT_COLOR),
        ("  domyslnie 1 min; dowolny przycisk budzi, radio dziala).", TEXT_COLOR),
        ("Status u gory: znaczek Bluetooth = BLE, wtyczka = USB.", TEXT_COLOR),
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
    """Menu kontekstowe kontaktu — siatka kafelkow 3x2."""
    tiles = CONTACT_MENU_TILES
    pw, ph = 780, 340
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render(app.contact_menu["name"][:26], True, proto_col), (px + 18, py + 14))
    rects = grid_rects(px + 14, py + 52, pw - 28, ph - 66, len(tiles), cols=3, gap=12)
    sel = app.contact_menu["idx"] % len(tiles)
    for i, tile in enumerate(tiles):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, proto_col)


def draw_pending_popup(app, w, h, proto_col):
    """Popup listy oczekujacych kontaktow — siatka kafelkow 2 kolumny."""
    pw, ph = 760, 420
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, WARN_COLOR, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render("Oczekujący kontakty", True, WARN_COLOR), (px + 20, py + 14))
    app.screen.blit(app.font_sm.render("[A] Zaakceptuj  [X] Odrzuć  [B] Wróć", True, MUTED_COLOR), (px + 20, py + 44))
    tiles = pending_tiles(app)
    if not tiles:
        _py = py + 78
        app.screen.blit(app.font_sm.render("Brak oczekujących. Nowe osoby trafią tu,", True, TEXT_COLOR), (px + 20, _py))
        app.screen.blit(app.font_sm.render("gdy manual_add_contacts jest ON (Ustawienia).", True, TEXT_COLOR), (px + 20, _py + 24))
        return
    shown = tiles[:8]
    rects = grid_rects(px + 14, py + 78, pw - 28, ph - 92, len(shown), cols=2, gap=10)
    sel = app.pending_idx % len(tiles)
    for i, tile in enumerate(shown):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, proto_col)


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


def draw_ble_scan_popup(app, w, h, proto_col):
    """Okienko skanowania BLE — urzadzenia zlatują na zywo, w miare
    wykrywania. [A] wybiera urzadzenie i otwiera wpisywanie PIN-u."""
    pw, ph = 860, 580
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, ACCENT_COLOR, (px, py, pw, ph), 2, border_radius=10)
    title = "Skanowanie BLE" if app.lang == "PL" else "Scan BLE"
    app.screen.blit(app.font_md.render(title, True, ACCENT_COLOR), (px + 20, py + 14))
    if getattr(app, "ble_scan_done", False):
        status = f"Znaleziono: {len(app.ble_devices)}" if app.lang == "PL" else f"Found: {len(app.ble_devices)}"
    else:
        status = "Skanowanie..." if app.lang == "PL" else "Scanning..."
    app.screen.blit(app.font_sm.render(status, True, MUTED_COLOR), (px + 20, py + 46))
    app.screen.blit(app.font_sm.render("[A] Połącz  [B] Zamknij", True, MUTED_COLOR), (px + 20, py + ph - 34))
    devices = getattr(app, "ble_devices", None) or []
    if not devices:
        msg = "Szukam urządzeń BLE w okolicy..." if app.lang == "PL" else "Looking for BLE devices nearby..."
        app.screen.blit(app.font_sm.render(msg, True, TEXT_COLOR), (px + 20, py + 90))
        return
    sel = app.ble_scan_idx % len(devices)
    start, shown = ble_scan_window(devices, sel)
    y = py + 84
    for i, (n, a, rssi, is_mc) in enumerate(shown):
        idx = start + i
        label = ble_scan_label(n, is_mc)
        line2 = f"{a}  {rssi} dBm" if rssi is not None else f"{a}"
        if idx == sel:
            pygame.draw.rect(app.screen, ACCENT_COLOR, (px + 14, y - 4, pw - 28, 52), border_radius=8)
            c1, c2 = BG_COLOR, BG_COLOR
        else:
            c1, c2 = TEXT_COLOR, MUTED_COLOR
        app.screen.blit(app.font_md.render(str(label)[:30], True, c1), (px + 26, y))
        app.screen.blit(app.font_sm.render(line2, True, c2), (px + 26, y + 26))
        y += 56


def draw_preset_popup(app, w, h):
    """Popup wyboru presetu radia — siatka kafelkow 2x2."""
    tiles = preset_tiles()
    pw, ph = 780, 320
    px, py = (w - pw) // 2, (h - ph) // 2
    pygame.draw.rect(app.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
    pygame.draw.rect(app.screen, ACCENT_COLOR, (px, py, pw, ph), 2, border_radius=10)
    app.screen.blit(app.font_md.render("Select Radio Preset ([A] Apply)", True, ACCENT_COLOR), (px + 20, py + 14))
    rects = grid_rects(px + 14, py + 54, pw - 28, ph - 68, len(tiles), cols=2, gap=12)
    sel = app.preset_idx % len(tiles)
    for i, tile in enumerate(tiles):
        x, yy, tw, th = rects[i]
        draw_tile(app, x, yy, tw, th, tile["icon"], tile["label"], tile["status"], i == sel, ACCENT_COLOR)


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
    elif kind == "power":  # kolko + kreska
        pygame.draw.arc(s, color, (cx - 20, cy - 22, 40, 40), 0.9, math.pi * 2 - 0.9, 3)
        pygame.draw.line(s, color, (cx, cy - 26), (cx, cy - 6), 3)
    elif kind == "refresh":  # okragla strzalka
        pygame.draw.arc(s, color, (cx - 22, cy - 22, 44, 44), 0.6, math.pi * 2 - 0.4, 3)
        pygame.draw.polygon(s, color, [(cx + 22, cy - 20), (cx + 10, cy - 26), (cx + 16, cy - 8)])
    elif kind == "download":  # strzalka w dol + tacka
        pygame.draw.line(s, color, (cx, cy - 24), (cx, cy + 8), 3)
        pygame.draw.polygon(s, color, [(cx - 10, cy - 2), (cx + 10, cy - 2), (cx, cy + 14)])
        pygame.draw.line(s, color, (cx - 20, cy + 22), (cx + 20, cy + 22), 3)
    elif kind == "upload":  # strzalka w gore + tacka
        pygame.draw.line(s, color, (cx, cy + 24), (cx, cy - 8), 3)
        pygame.draw.polygon(s, color, [(cx - 10, cy + 2), (cx + 10, cy + 2), (cx, cy - 14)])
        pygame.draw.line(s, color, (cx - 20, cy + 22), (cx + 20, cy + 22), 3)
    elif kind == "plus":  # znak +
        pygame.draw.line(s, color, (cx - 18, cy), (cx + 18, cy), 4)
        pygame.draw.line(s, color, (cx, cy - 18), (cx, cy + 18), 4)
    elif kind == "gear":  # kolko zebate (uproszczone)
        pygame.draw.circle(s, color, (cx, cy), 12, 3)
        for ang in range(0, 360, 45):
            a = math.radians(ang)
            pygame.draw.line(s, color, (cx + int(14 * math.cos(a)), cy + int(14 * math.sin(a))),
                             (cx + int(24 * math.cos(a)), cy + int(24 * math.sin(a))), 3)
    elif kind == "globe":  # kula ziemska (uproszczona)
        pygame.draw.circle(s, color, (cx, cy), 24, 3)
        pygame.draw.ellipse(s, color, (cx - 10, cy - 24, 20, 48), 2)
        pygame.draw.line(s, color, (cx - 24, cy), (cx + 24, cy), 2)
    elif kind == "font":  # "Aa"
        t = app.font_md.render("Aa", True, color)
        s.blit(t, (cx - t.get_width() // 2, cy - t.get_height() // 2))
    elif kind == "wifi":  # fale Wi-Fi
        pygame.draw.arc(s, color, (cx - 26, cy - 6, 52, 52), math.pi * 1.15, math.pi * 1.85, 3)
        pygame.draw.arc(s, color, (cx - 16, cy + 4, 32, 32), math.pi * 1.15, math.pi * 1.85, 3)
        pygame.draw.circle(s, color, (cx, cy + 16), 4)
    elif kind == "key":  # klucz
        pygame.draw.circle(s, color, (cx - 12, cy - 10), 10, 3)
        pygame.draw.line(s, color, (cx - 4, cy - 2), (cx + 18, cy + 20), 3)
        pygame.draw.line(s, color, (cx + 12, cy + 14), (cx + 20, cy + 6), 3)
        pygame.draw.line(s, color, (cx + 18, cy + 20), (cx + 24, cy + 12), 3)
    elif kind == "clock":  # zegar
        pygame.draw.circle(s, color, (cx, cy), 24, 3)
        pygame.draw.line(s, color, (cx, cy), (cx, cy - 14), 3)
        pygame.draw.line(s, color, (cx, cy), (cx + 10, cy + 6), 3)
    elif kind == "trace":  # trasa: 3 kropki polaczone linia
        pygame.draw.line(s, color, (cx - 20, cy + 16), (cx, cy - 6), 2)
        pygame.draw.line(s, color, (cx, cy - 6), (cx + 20, cy - 18), 2)
        pygame.draw.circle(s, color, (cx - 20, cy + 16), 5)
        pygame.draw.circle(s, color, (cx, cy - 6), 5)
        pygame.draw.circle(s, color, (cx + 20, cy - 18), 5)
    elif kind == "room":  # drzwi z klamka
        pygame.draw.rect(s, color, (cx - 16, cy - 24, 32, 48), 3)
        pygame.draw.circle(s, color, (cx + 8, cy + 2), 3)
    elif kind == "scan":  # narożniki skanowania
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            pygame.draw.line(s, color, (cx + sx * 24, cy + sy * 24), (cx + sx * 24, cy + sy * 10), 3)
            pygame.draw.line(s, color, (cx + sx * 24, cy + sy * 24), (cx + sx * 10, cy + sy * 24), 3)
        pygame.draw.circle(s, color, (cx, cy), 4)
    elif kind == "ble":  # symbol Bluetooth (prawdziwa runa BT)
        draw_transport_icon(s, cx, cy, "ble", color, scale=2.0)
    elif kind == "flask":  # kolba laboratoryjna
        pygame.draw.line(s, color, (cx - 5, cy - 24), (cx - 5, cy - 8), 3)
        pygame.draw.line(s, color, (cx + 5, cy - 24), (cx + 5, cy - 8), 3)
        pygame.draw.polygon(s, color, [(cx - 5, cy - 8), (cx + 5, cy - 8), (cx + 18, cy + 22), (cx - 18, cy + 22)], 3)
    elif kind == "hash":  # "#"
        t = app.font_md.render("#", True, color)
        s.blit(t, (cx - t.get_width() // 2, cy - t.get_height() // 2))
    elif kind == "ping":  # radar jak "nodes"
        pygame.draw.circle(s, color, (cx, cy), 28, 3)
        pygame.draw.circle(s, color, (cx, cy), 15, 2)
        pygame.draw.circle(s, color, (cx, cy), 4)
        pygame.draw.circle(s, color, (cx + 16, cy - 14), 5)
    elif kind == "check":  # haczyk
        pygame.draw.line(s, color, (cx - 18, cy + 2), (cx - 4, cy + 16), 4)
        pygame.draw.line(s, color, (cx - 4, cy + 16), (cx + 20, cy - 16), 4)
    elif kind == "list":  # 3 wiersze listy
        for i, dy in enumerate((-14, 0, 14)):
            pygame.draw.circle(s, color, (cx - 18, cy + dy), 3)
            pygame.draw.line(s, color, (cx - 10, cy + dy), (cx + 20, cy + dy), 3)
    elif kind == "moon":  # księżyc (wygaszacz): półksiężyc z 2 kół
        pygame.draw.circle(s, color, (cx, cy), 24)
        pygame.draw.circle(s, BG_COLOR, (cx + 12, cy - 8), 20)
    elif kind == "info":  # "i" w kole (jak about)
        pygame.draw.circle(s, color, (cx, cy), 26, 3)
        t = app.font_md.render("i", True, color)
        s.blit(t, (cx - t.get_width() // 2, cy - t.get_height() // 2))
    elif kind == "pin":  # pinezka (jak map)
        pygame.draw.circle(s, color, (cx, cy - 8), 15, 3)
        pygame.draw.circle(s, color, (cx, cy - 8), 5)
        pygame.draw.polygon(s, color, [(cx - 9, cy + 4), (cx + 9, cy + 4), (cx, cy + 22)])
    elif kind == "advert":  # megafon (uproszczony)
        pygame.draw.polygon(s, color, [(cx - 6, cy - 8), (cx + 20, cy - 20), (cx + 20, cy + 20), (cx - 6, cy + 8)])
        pygame.draw.rect(s, color, (cx - 18, cy - 6, 12, 12))
        pygame.draw.arc(s, color, (cx + 2, cy - 26, 36, 52), -0.7, 0.7, 2)
    else:  # about: "i" w kole
        pygame.draw.circle(s, color, (cx, cy), 26, 3)
        t = app.font_md.render("i", True, color)
        s.blit(t, (cx - t.get_width() // 2, cy - t.get_height() // 2))


def _fit_label(font, text, max_w):
    """Przytnij tekst z '...', zeby zmiescil sie w max_w (tylko przy rysowaniu)."""
    text = str(text)
    if font.size(text)[0] <= max_w:
        return text
    while text and font.size(text + "...")[0] > max_w:
        text = text[:-1]
    return text + "..." if text else ""


def draw_tile(app, x, y, tw, th, icon, label, status, selected, proto_col):
    """Jeden kafelek w stylu ekranu glownego: panel + ramka + ikona + etykieta + status.

    Ten sam uklad co draw_home (ikona ~0.36 wysokosci, etykieta ~0.58,
    status ~0.76). Przy niskich kafelkach (th < 100) ikona jest pomijana,
    zeby nic nie wychodzilo poza ramke.
    """
    pygame.draw.rect(app.screen, PANEL_COLOR, (x, y, tw, th), border_radius=12)
    pygame.draw.rect(app.screen, ACCENT_COLOR if selected else CARD_BORDER, (x, y, tw, th), 3 if selected else 1, border_radius=12)
    icon_col = ACCENT_COLOR if selected else proto_col
    cx = x + tw // 2
    if icon and th >= 100:
        draw_tile_icon(app, icon, cx, y + int(th * 0.36), icon_col)
        lab_y = y + int(th * 0.58)
        st_y = y + int(th * 0.76)
    else:
        lab_y = y + int(th * 0.30)
        st_y = y + int(th * 0.62)
    lab = _fit_label(app.font_md, label, tw - 16)
    lab_s = app.font_md.render(lab, True, TEXT_COLOR)
    app.screen.blit(lab_s, (cx - lab_s.get_width() // 2, lab_y))
    if status:
        st = _fit_label(app.font_sm, status, tw - 16)
        st_s = app.font_sm.render(st, True, ACCENT_COLOR if selected else MUTED_COLOR)
        app.screen.blit(st_s, (cx - st_s.get_width() // 2, st_y))


def draw_home(app, w, h, proto_col):
    """Ekran glowny: siatka kafelkow (launcher konsoli)."""
    rects = home_tile_rects(w, h)
    for i, tile in enumerate(HOME_TILES):
        x, y, tw, th = rects[i]
        sel = i == app.home_idx % len(HOME_TILES)
        label = home_tile_label(tile, getattr(app, "lang", "EN"))
        status = home_tile_status(app, tile)
        draw_tile(app, x, y, tw, th, tile["icon"], label, status, sel, proto_col)


def draw(app):
    """Render the current tab and status bar."""
    w, h = app.screen.get_size()
    # Wygaszacz: tylko czarny ekran, bez UI, bez status baru.
    # Pętla, radio i odbiór wiadomości działają dalej.
    st = screensaver_state(app)
    if st is not None and st.active:
        app.screen.fill((0, 0, 0))
        pygame.display.flip()
        return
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
        elif app.tab_idx == 4:  # Radio
            draw_tab_radio(app, content_w, y, cx, proto_col)
        elif app.tab_idx == 5:  # Firmware
            draw_tab_flash(app, content_w, y, cx, proto_col)
        elif app.tab_idx == 6:  # App Settings (albo pod-ekran About)
            draw_tab_settings(app, content_w, y, cx, proto_col)
        elif app.tab_idx == 7:  # Console Logs
            draw_tab_console(app, y, cx, proto_col)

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
    if getattr(app, "ble_scan_popup", False):
        draw_ble_scan_popup(app, w, h, proto_col)
    draw_status_bar(app, w, h)
    if app.qr_popup is not None:
        draw_qr_popup(app, w, h, proto_col)

    pygame.display.flip()
