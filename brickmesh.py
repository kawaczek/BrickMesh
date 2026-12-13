#!/usr/bin/env python3
"""BrickMesh - MeshCore (USB/BLE) & XIAO ESP32-S3 Flasher for Trimui Brick (Knulli)."""

import asyncio
import glob
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import zipfile

# Krok 1 modularizacji: czyste funkcje pomocnicze w brickmesh_utils.py.
# Importowane pod oryginalnymi nazwami, żeby wywołania w tym pliku
# działały bez zmian. Funkcje statyczne klasy są niżej tylko aliasami.
from brickmesh_utils import (
    ROLE_DESCRIPTIONS,
    _format_last_seen as _format_last_seen_fn,
    _format_node_name as _format_node_name_fn,
    _node_group_key as _node_group_key_fn,
    get_role_description,
    haversine_km,
)

# Poprawki MeshCore (specyfikacja, checklista 22 punktów):
# brickmesh_delivery.py — ACK, retry, limity, dedup, typ kontaktu.
# brickmesh_rooms.py — logowanie do pokoi, uprawnienia, hasła per pokój.
from brickmesh_delivery import (
    MAX_DM_CHARS,
    MAX_ROOM_POST_CHARS,
    DeliveryTracker,
    MessageDedup,
    contact_type_label,
    describe_path_len,
    dm_precheck,
    send_dm_with_ack,
    split_message,
)
from brickmesh_rooms import (
    RoomLoginState,
    RoomPasswordStore,
    login_outcome_text,
    room_post_precheck,
)

# Poprawki MeshCore, cz. 2 (wersja „na gotowca"):
# brickmesh_meshcore_settings.py — region/flood scope, hash ścieżki,
# oczekujący kontakty, ACK -> DeliveryTracker, logowanie z LOGIN_FAILED.
from brickmesh_meshcore_settings import (
    flood_scope_explanation,
    handle_ack_event,
    login_with_failed_detection,
    next_path_hash_mode,
    normalize_flood_scope,
    path_hash_label,
    path_hash_warning,
    pending_contact_label,
    pending_contacts_list,
)

# Krok 2 modularizacji: bateria, QR/kontakt, cache kafelków mapy.
# Logika jest w modułach; w tym pliku zostają tylko cienkie wywołania.
from brickmesh_battery import BatteryMonitor
from brickmesh_qr import (
    build_qr_matrix,
    extract_self_contact,
)
from brickmesh_tiles import TileCache

# Tryb polaczenia USB/BLE (naprawa auto-USB blokujacego BLE):
# brickmesh_connection.py — czysta logika trybu i rozlaczania sesji.
from brickmesh_connection import (
    connection_mode_label,
    disconnect_session,
    needs_disconnect_before_connect,
    normalize_connection_mode,
    should_auto_connect_usb,
    should_clear_session_on_usb_loss,
)

# Krok 3a modularizacji: ustawienia aplikacji w brickmesh_settings.py.
# Logika jest w module; w tym pliku zostają tylko importy pod
# oryginalnymi nazwami, żeby wywołania działały bez zmian.
from brickmesh_settings import (
    BLE_CONFIG_PATH,
    SETTINGS_PATH,
    load_ble_config,
    load_settings,
    save_ble_config,
    save_settings,
)

# Krok 3b modularizacji: katalog firmware w brickmesh_firmware.py.
# Logika jest w module; w tym pliku zostają tylko importy pod
# oryginalnymi nazwami, żeby wywołania działały bez zmian.
from brickmesh_firmware import (
    CATALOG_PATH,
    FIRMWARE_DIR,
    load_catalog,
    parse_meshcore_releases,
    parse_meshtastic_release,
    save_catalog,
)

# Krok 3c modularizacji: kontakty w brickmesh_contacts.py.
# Logika jest w module; w tym pliku zostają tylko cienkie delegaty
# (async / logowanie / stan UI). show_my_qr() nie ma tu nic do
# przeniesienia — jego logika jest w brickmesh_qr.py od kroku 2.
from brickmesh_contacts import (
    build_contact_dict,
    ensure_import_file,
    load_import_contacts,
    lookup_pending,
    parse_contact_line,
    pending_display_name,
    write_my_contact,
)

# Krok 4 modularizacji: czat i historia w brickmesh_chat.py.
# Logika jest w module; w tym pliku zostają tylko cienkie delegaty
# (stan aplikacji, async / radio, logowanie, UI).
from brickmesh_chat import (
    CHAT_HISTORY_PATH,
    append_chat_line,
    channel_error_line,
    channel_you_line,
    dm_failed_line,
    is_channel_error_result,
    load_chat_history,
    parse_rx_event,
    parse_slash_command,
    resolve_sender,
    save_chat_history,
    you_line,
)

# Krok 5 modularizacji: węzły i radar w brickmesh_nodes.py.
# Logika jest w module; w tym pliku zostają tylko cienkie delegaty
# (async / radio, stan aplikacji, logowanie, UI).
from brickmesh_nodes import (
    build_meshcore_node_rows,
    build_meshtastic_node_rows,
    format_stats_line,
    nodes_items,
    traceroute_popup_lines,
    trim_rssi_history,
)

# Radar na żywo + wykres SNR: czysta historia sygnału w brickmesh_signal.py.
from brickmesh_signal import record_signal

# Naprawa zegara asyncio na Knulli (clock_getres ~548 s psuje
# wait_for/timeout, a przez to parowanie i laczenie BLE):
# brickmesh_asyncio_fix.py.
from brickmesh_asyncio_fix import fix_loop_clock_resolution

# Wygaszacz ekranu: czarny ekran + gaszenie podświetlenia przez sysfs,
# pętla i radio działają dalej (brickmesh_screensaver.py).
from brickmesh_screensaver import (
    BacklightController,
    ScreensaverState,
    normalize_screensaver_timeout,
)

# Krok 6 modularizacji: radio i połączenia w brickmesh_radio.py.
# Logika jest w module; w tym pliku zostają tylko cienkie delegaty
# (stan aplikacji, async / radio, logowanie, UI).
from brickmesh_radio import (
    ble_display_name,
    build_relogin_list,
    build_xiao_status,
    check_flood_scope,
    check_radio_connected,
    format_ble_devices,
    format_ble_scan,
    next_manual_add_value,
    parse_raw_self_info_packet,
    resolve_self_info,
    self_position_from_info,
)

# Krok 7 modularizacji: mapa i GPS w brickmesh_map.py.
# Logika jest w module; w tym pliku zostają tylko cienkie delegaty
# (stan aplikacji, pygame, TileCache, async / radio, logowanie, UI).
from brickmesh_map import (
    PYRAMID_ZOOMS,
    can_push_coords,
    center_tile,
    grid_tiles,
    latlon_to_px,
    map_needs_reload,
    map_origin_px,
    pan_step_degrees,
    parse_manual_location,
    pyramid_tiles,
    saved_pos_message,
)
# Krok 8 modularizacji: UI (rysowanie, akcje, nawigacja, zdarzenia, OSK)
# w brickmesh_ui.py. W tym pliku zostaja tylko cienkie delegaty.
# Stale UI (kolory, zakladki, presety radia, klawiatura OSK) tez
# mieszkaja w brickmesh_ui.py i sa importowane pod oryginalnymi nazwami.
from brickmesh_ui import (
    ACCENT_COLOR,
    BG_COLOR,
    CARD_BORDER,
    ERR_COLOR,
    MUTED_COLOR,
    OSK_ROWS,
    OSK_ROWS_LOWER,
    OSK_ROWS_UPPER,
    PANEL_COLOR,
    RADIO_PRESETS,
    SHORT_TABS,
    SHORT_TABS_PL,
    TABS,
    TEXT_COLOR,
    WARN_COLOR,
    draw,
    draw_osk,
    handle_action,
    handle_events,
    handle_nav,
    handle_osk_action,
    screensaver_tick,
)

try:
    import pygame
except ImportError:
    print("ERROR: pygame is required. Install python3-pygame.")
    sys.exit(1)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# FIRMWARE_DIR / CATALOG_PATH przeniesione do brickmesh_firmware.py
# (krok 3b modularizacji) i importowane na górze pliku.
# BLE_CONFIG_PATH / SETTINGS_PATH przeniesione do brickmesh_settings.py
# (krok 3a modularizacji) i importowane na górze pliku.

# ROLE_DESCRIPTIONS przeniesione do brickmesh_utils.py (krok 1 modularizacji)
# i importowane na górze pliku, żeby nazwa nadal istniała w tym module.


QUICK_MESSAGES = [
    "OK",
    "Range test!",
    "I am here",
    "Copy? (RSSI/SNR)",
    "Heading back",
]
GITHUB_REPOS = [
    "meshcore-dev/MeshCore",
    "Sukecz/MeshCore-XIAO-S3-Wio-BLE-Companion-Battery",
]


def detect_serial_ports():
    """Return available USB serial ports or userspace pyusb XIAO devices."""
    ports = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    if not ports:
        try:
            from usb_cdc_serial import find_xiao_usb

            found = find_xiao_usb()
            if found:
                ports.append(f"usb:{found[0]:04x}:{found[1]:04x}")
        except Exception:
            pass
    return ports


# load_catalog() / save_catalog() przeniesione do brickmesh_firmware.py
# (krok 3b modularizacji) i importowane na górze pliku, żeby nazwa
# nadal istniała w tym module.


# load_ble_config() / save_ble_config() przeniesione do
# brickmesh_settings.py (krok 3a modularizacji) i importowane
# na górze pliku, żeby nazwa nadal istniała w tym module.


# CHAT_HISTORY_PATH przeniesione do brickmesh_chat.py
# (krok 4 modularizacji) i importowane na górze pliku.


# haversine_km() przeniesione do brickmesh_utils.py (krok 1 modularizacji)
# i importowane na górze pliku.


# load_settings() / save_settings() przeniesione do brickmesh_settings.py
# (krok 3a modularizacji) i importowane na górze pliku, żeby nazwy
# nadal istniały w tym module.


# get_role_description() przeniesione do brickmesh_utils.py
# (krok 1 modularizacji) i importowane na górze pliku.


class BrickMeshApp:
    """Main Pygame UI and background worker controller for BrickMesh."""

    def __init__(self):
        pygame.init()
        pygame.joystick.init()
        self.joysticks = [
            pygame.joystick.Joystick(i) for i in range(pygame.joystick.get_count())
        ]
        for js in self.joysticks:
            js.init()

        info = pygame.display.Info()
        w = info.current_w if info.current_w > 0 else 1024
        h = info.current_h if info.current_h > 0 else 768
        self.screen = pygame.display.set_mode((w, h))
        pygame.display.set_caption("BrickMesh")

        _st = load_settings()
        self.font_delta = int(_st.get("font_delta", 0))
        self._rebuild_fonts()

        self.running = True
        self.tab_idx = 1
        # Ekran glowny (siatka kafelkow): aplikacja startuje na nim,
        # B z dowolnej zakladki tu wraca.
        self.show_home = True
        self.home_idx = 0
        # Pod-ekran "O aplikacji": otwierany z dolu Ustawien (tab 6),
        # [A]/[B] wraca do Ustawien. Nie jest osobna zakladka ani
        # kafelkiem ekranu glownego.
        self.about_view = False
        self.focus = "content"  # "content" or "nicklist"
        self.selected_idx = 0
        self.nick_idx = 0
        self.status_line = "Ready. Connect XIAO via USB-C or BLE."
        self.logs = ["BrickMesh initialized."]
        self.messages = self._load_chat_history()
        self.chat_buffers = {"#Public": list(self.messages)}
        self.chat_channels = ["Status", "#Public"]
        self.status_view = False
        self.catalog = load_catalog()
        self.serial_ports = detect_serial_ports()
        self.ble_devices = []
        self.ble_pin = str(load_ble_config().get("pin", "123456") or "123456")
        # Okienko skanowania BLE: urzadzenia zlatują na zywo, wybor [A]
        # otwiera klawiature z PIN-em BLE. _ble_scan_gen odcina stary
        # skan, gdy uzytkownik zamknie okienko i otworzy je ponownie.
        self.ble_scan_popup = False
        self.ble_scan_idx = 0
        self.ble_scan_done = False
        self.ble_pin_target = None
        self._ble_scan_gen = 0
        self.protocol = _st.get("protocol", "MeshCore")
        self.lang = _st.get("lang", "EN")
        self.nodes_list = []
        self.node_targets = {}
        # Typ kontaktu (1/2/3/4) i znana trasa (out_path_len) per klucz
        # publiczny — potrzebne do ostrzeżeń przed wysłaniem DM-a
        # (checklista pkt 4, 13, 18). Wypełnia _refresh_nodes_async().
        self.contact_types = {}
        self.contact_paths = {}
        # Poprawki MeshCore: dostarczanie DM (ACK, max 8 pending),
        # dedup przychodzących wiadomości, stan logowania do pokoi
        # i hasła do pokoi per klucz publiczny (pkt 1, 7, 8, 15, 16).
        self.delivery_tracker = DeliveryTracker()
        self.msg_dedup = MessageDedup()
        self.room_logins = RoomLoginState()
        self.room_passwords = RoomPasswordStore(
            os.path.join(APP_DIR, "room_passwords.json")
        )
        self.manual_add_contacts = None
        self.device_info = {}
        # Region MeshCore i tryb hash ścieżki — z settings.json
        # (puste = brak regionu; 0 = 1 bajt/hop, domyślny).
        self.flood_scope = str(_st.get("flood_scope", "") or "")
        try:
            self.path_hash_mode = int(_st.get("path_hash_mode", 0) or 0)
        except Exception:
            self.path_hash_mode = 0
        if self.path_hash_mode not in (0, 1, 2):
            self.path_hash_mode = 0
        # Oczekujący kontakty (manual_add_contacts): klucz publiczny
        # -> kontakt z biblioteki; widok listy w zakładce Nodes.
        self.pending_contacts = {}
        self.pending_view = False
        self.pending_idx = 0
        self._dm_warned = set()
        self.unread_dm = {}
        self.chat_target = None
        self.node_coords = {}
        self.self_lat = _st.get("self_lat")
        self.self_lon = _st.get("self_lon")
        self._map_loading = False
        self.map_surf = None
        self.map_zoom = 11
        self.map_lat = float(self.self_lat) if self.self_lat is not None else 52.731
        self.map_lon = float(self.self_lon) if self.self_lon is not None else 15.228
        self.map_origin_px = (0, 0)
        self.tiles_dir = os.path.join(APP_DIR, "tiles")
        os.makedirs(self.tiles_dir, exist_ok=True)
        self.mbtiles_path = os.path.join(self.tiles_dir, "offline.mbtiles")
        # Krok 2 modularizacji: cache kafelków w brickmesh_tiles.py.
        self.tiles = TileCache(self.tiles_dir, self.mbtiles_path, log=self.log)
        self._init_mbtiles()
        self.rssi_history = []
        # Historia SNR do wykresu w zakładce Radio (brickmesh_signal.py):
        # lista dictów {ts, snr, source}, max 50 pomiarów, tylko
        # prawdziwe pomiary z odebranych wiadomości (payload SNR).
        self.signal_history = []
        self.last_advert_ts = None
        self.last_rx_ts = None
        self.last_rx_snr = None
        self.preset_idx = _st.get("preset_idx", 0) % len(RADIO_PRESETS)
        self.busy = False
        self.mc = None
        self.mt = None
        # Transport aktywnej sesji: "usb" | "ble" | None. Potrzebny,
        # zeby petla USB nie kasowala sesji BLE przy odlaczeniu kabla
        # (USB to wtedy tylko zasilanie) i zeby przed laczeniem w druga
        # strone rozlaczyc wlasciwa sesje.
        self._mc_transport = None
        # Tryb polaczenia z settings.json: "usb" (domyslny) | "ble".
        # W trybie BLE przy starcie NIE laczymy USB automatycznie,
        # nawet jak kabel jest podpiety — inaczej USB przejmuja radio
        # i BLE nie ma szans sie polaczyc.
        self.connection_mode = normalize_connection_mode(_st.get("connection_mode", "usb"))
        # Wygaszacz ekranu: czas bezczynności z settings.json
        # (30 s / 1 / 2 / 5 / 10 min / nigdy=0, domyślnie 1 min).
        # Stan trzyma last_activity; pętla run() wygasza ekran,
        # gdy minie timeout — radio i odbiór działają dalej.
        self.screensaver_timeout = normalize_screensaver_timeout(
            _st.get("screensaver_timeout", 60)
        )
        self.screensaver = ScreensaverState(
            timeout=self.screensaver_timeout,
            backlight=BacklightController(),
        )
        self._loop = asyncio.new_event_loop()
        # Knulli: clock_getres(CLOCK_MONOTONIC) ~548 s -> kazde
        # wait_for/timeout <9 min padalo od razu, wiec BLE nigdy
        # sie nie parowalo/laczylo. Napraw przed startem petli.
        if fix_loop_clock_resolution(self._loop):
            self.log("Naprawiono rozdzielczosc zegara asyncio (Knulli) — timery BLE/D-Bus dzialaja.")
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        if should_auto_connect_usb(self.connection_mode, self.serial_ports):
            self.run_in_thread(self.connect_usb_meshcore)
        elif self.connection_mode == "ble":
            self.log("Tryb BLE: nie lacze USB automatycznie (kabel = tylko zasilanie).")
        threading.Thread(target=self.download_map_tile, args=(False, True), daemon=True).start()

        # On-screen keyboard & tab menu state
        self.osk_open = False
        self.osk_shift = False
        self.osk_mode = "msg"
        self.editing_contact = None
        # Krok 2 modularizacji: bateria w brickmesh_battery.py
        # (odczyt z cache 10 s, jak wcześniej).
        self._battery = BatteryMonitor()
        self.qr_popup = None
        self.osk_row = 0
        self.osk_col = 0
        self.draft_text = ""
        # Podpowiedzi OSK: podświetlona podpowiedź (0..2).
        self.sugg_idx = 0
        self.preset_popup = False
        self.status_popup = False
        self.trace_popup = None
        self.contact_menu = None
        self.xiao_status = {"name": "--", "freq": "--", "bw": "--", "sf": "--", "cr": "--", "tx": "--", "key": "--"}
        self.flash_popup = None

        os.makedirs(FIRMWARE_DIR, exist_ok=True)

    def _get_battery_pct(self):
        """Read TrimUI Brick battery percentage from sysfs (cached 10s)."""
        return self._battery.pct()

    def log(self, text):
        """Append a line to the internal log buffer and flush to stdout/log file."""
        ts_line = f"[{time.strftime('%m-%d %H:%M')}] {text}"
        print(f"[BrickMesh] {ts_line}", flush=True)
        self.logs.append(ts_line)
        if len(self.logs) > 50:
            self.logs.pop(0)
        self.status_line = text
        if getattr(self, "flash_popup", None) is not None and not self.flash_popup.get("done"):
            self.flash_popup["status"] = text

    def run_in_thread(self, target, *args):
        """Run a blocking task in a daemon thread."""
        if self.busy:
            self.log("Busy with another operation...")
            return
        self.busy = True

        def wrapper():
            try:
                target(*args)
            except Exception as exc:
                traceback.print_exc()
                self.log(f"Error: {exc}")
                if self.flash_popup is not None:
                    self.flash_popup["done"] = True
            finally:
                self.busy = False

        threading.Thread(target=wrapper, daemon=True).start()

    def _disconnect_current(self):
        """Rozlacz biezaca sesje (USB albo BLE), best-effort.

        Wywolywane przed laczeniem w druga strone — bez tego stara
        sesja USB trzyma radio i BLE nie moze sie polaczyc (i odwrotnie).
        """
        if self.mc is None and self.mt is None:
            return False
        was = self._mc_transport or "usb"
        if disconnect_session(self):
            self.log(f"Rozlaczono ({was}).")
            return True
        return False

    def set_connection_mode(self, mode):
        """Ustaw zapamietywany tryb polaczenia USB/BLE i zapisz go.

        Przelaczenie na BLE rozlacza biezaca sesje USB (w tle), zeby
        radio moglo przyjac polaczenie BLE. Przelaczenie na USB nie
        laczy automatycznie — uzytkownik laczy z menu Urzadzenie
        albo restartuje aplikacje.
        """
        mode = normalize_connection_mode(mode)
        if mode == self.connection_mode:
            self.log(f"Tryb polaczenia: {connection_mode_label(mode)} (bez zmian)")
            return mode
        self.connection_mode = mode
        save_settings(self.protocol, self.preset_idx, self.lang, connection_mode=mode)
        self.log(f"Tryb polaczenia: {connection_mode_label(mode)} (zapisany)")
        if mode == "ble" and (self.mc is not None or self.mt is not None):
            self.log("Rozlaczam USB, zeby BLE moglo sie polaczyc...")
            self.run_in_thread(self._disconnect_current)
        return mode

    def toggle_connection_mode(self):
        """Przelacz tryb polaczenia USB <-> BLE."""
        return self.set_connection_mode(
            "ble" if self.connection_mode == "usb" else "usb"
        )

    def connect_usb_meshcore(self):
        """Connect to MeshCore or Meshtastic over USB serial."""
        if self.mc is not None or self.mt is not None:
            # Najpierw rozlacz biezaca sesje (np. BLE) — inaczej
            # stara sesja trzyma radio i USB nie moze sie polaczyc.
            if needs_disconnect_before_connect(self._mc_transport, "usb"):
                self.log("Rozlaczam BLE przed polaczeniem USB...")
                self._disconnect_current()
        ports = detect_serial_ports()
        self.serial_ports = ports
        if not ports:
            self.log("No USB serial port found. Trying BLE scan...")
            self.scan_ble_devices()
            return

        port = ports[0]
        if self.protocol == "Meshtastic":
            self.log(f"Connecting to Meshtastic on {port}...")
            try:
                import meshtastic.serial_interface
            except ImportError as exc:
                self.log(f"Meshtastic ImportError: {exc}")
                return
            if port.startswith("usb:"):
                import serial
                from usb_cdc_serial import UsbCdcSerial

                orig_serial = serial.Serial
                orig_hupcl = meshtastic.serial_interface.SerialInterface._set_hupcl_with_termios
                serial.Serial = lambda *a, **kw: UsbCdcSerial()
                meshtastic.serial_interface.SerialInterface._set_hupcl_with_termios = lambda *a, **kw: None
                try:
                    self.mt = meshtastic.serial_interface.SerialInterface(devPath="/dev/null")
                finally:
                    serial.Serial = orig_serial
                    meshtastic.serial_interface.SerialInterface._set_hupcl_with_termios = orig_hupcl
            else:
                self.mt = meshtastic.serial_interface.SerialInterface(devPath=port)
            self._mc_transport = "usb"
            self.status_line = f"Meshtastic USB: {port}"
            self.log(f"Connected to Meshtastic ({port})")
            self._load_meshtastic_nodes()
            return

        self.log(f"Connecting to MeshCore on {port}...")
        try:
            from meshcore import MeshCore
        except ImportError as exc:
            self.log(f"MeshCore ImportError: {exc}")
            return

        async def _connect():
            from meshcore import EventType

            def _on_self_info(event):
                # Krok 6 modularizacji: słownik statusu w brickmesh_radio.py.
                inf = resolve_self_info(event, mc.self_info)
                st = build_xiao_status(inf)
                if st is not None:
                    self.xiao_status = st

            try:
                mc.subscribe(EventType.SELF_INFO, _on_self_info)
            except Exception:
                pass

            if port.startswith("usb:"):
                from usb_cdc_serial import UsbMeshCoreConnection

                def _raw(direction, payload):
                    self.log(f"{direction} ({len(payload)}B): {payload[:18].hex()}")
                    # Krok 6 modularizacji: parsowanie ramki w brickmesh_radio.py.
                    st = parse_raw_self_info_packet(direction, payload)
                    if st is not None:
                        self.xiao_status = st

                mc = MeshCore(UsbMeshCoreConnection(raw_cb=_raw))
                await mc.connect()
                res = None
                try:
                    await asyncio.wait_for(mc.commands.set_manual_add_contacts(False), timeout=3.0)
                except Exception:
                    pass
            else:
                mc = await MeshCore.create_serial(port)
                res = None
            self.mc = mc
            self._mc_transport = "usb"
            # Krok 6 modularizacji: status i pozycja z SELF_INFO
            # w brickmesh_radio.py.
            info = resolve_self_info(res, mc.self_info)
            if isinstance(info, dict) and "radio_freq" in info:
                st = build_xiao_status(info)
                if st is not None:
                    self.xiao_status = st
                pos = self_position_from_info(info)
                if pos is not None and self.self_lat is None:
                    self.self_lat, self.self_lon = pos
            name = info.get("name", "MeshCore") if isinstance(info, dict) else "MeshCore"
            self.status_line = f"MeshCore USB: {name} ({port})"
            self.log(f"Connected to {name} ({port})")

            def _resolve_sender(prefix):
                return resolve_sender(self.node_targets, prefix)

            def _on_rx(event):
                self.last_rx_ts = time.monotonic()
                p = getattr(event, "payload", None) or {}
                parsed = parse_rx_event(p, str(event), _resolve_sender)
                if parsed["snr"] is not None:
                    self.last_rx_snr = parsed["snr"]
                    # Wykres SNR: tylko prawdziwy pomiar z tej wiadomości.
                    self.signal_history = record_signal(
                        self.signal_history, parsed["snr"], source="rx"
                    )
                # Dedup (pkt 16): ta sama wiadomość może przyjść przez
                # MESSAGES_WAITING i przez push, a flood ma duplikaty.
                if self.msg_dedup.is_duplicate(parsed["prefix"], parsed["timestamp"], parsed["text"]):
                    return
                line = parsed["line"]
                if parsed["kind"] == "dm":
                    sender = parsed["sender"]
                    if sender not in self.chat_channels:
                        self.chat_channels.append(sender)
                    self.chat_buffers.setdefault(sender, []).append(line)
                    if not (self.tab_idx == 1 and self.chat_target and self.chat_target[0] == sender):
                        self.unread_dm[sender] = self.unread_dm.get(sender, 0) + 1
                else:
                    self.chat_buffers.setdefault("#Public", []).append(line)
                self.messages.append(line)
                self._save_chat_history()

            def _on_ack(event):
                # Prawdziwy event ACK -> DeliveryTracker (pkt 15):
                # wyrejestrowuje kod ACK zarejestrowany przy wysyłce
                # (ścieżka fallback w send_dm_with_ack). W ścieżce
                # send_msg_with_retry ACK czeka biblioteka wewnętrznie.
                try:
                    handle_ack_event(self.delivery_tracker, event)
                except Exception:
                    pass

            def _on_adv(event):
                self.last_rx_ts = time.monotonic()
                self.last_advert_ts = time.monotonic()
                asyncio.run_coroutine_threadsafe(self._refresh_nodes_async(), self._loop)

            def _on_next_contact(event):
                c = getattr(event, "payload", None)
                if isinstance(c, dict):
                    pk = c.get("public_key", "")
                    nm = c.get("adv_name", pk[:8] if pk else "Node")
                    dname = self._format_node_name(nm, c.get("type", 1))
                    ts = c.get("last_advert") or c.get("lastmod") or 0
                    seen = self._format_last_seen(ts)
                    plen = c.get("out_path_len", -1)
                    hop_s = f" {plen}h" if isinstance(plen, int) and 0 <= plen < 64 else ""
                    entry = f"{dname} ({pk[:6]}){hop_s} - {seen}" if pk else f"{dname}{hop_s} - {seen}"
                    prefix = f"({pk[:6]})" if pk else dname
                    self.nodes_list = [e for e in self.nodes_list if prefix not in e]
                    self.nodes_list.append(entry)
                    self.nodes_list.sort(key=self._node_group_key)
                    self.node_targets[entry] = (dname, pk or entry)
                    if pk:
                        try:
                            self.contact_types[str(pk).lower()] = int(c.get("type", 1) or 1)
                        except Exception:
                            pass
                        try:
                            self.contact_paths[str(pk).lower()] = int(c.get("out_path_len", -1))
                        except Exception:
                            pass
                    self.log(f"Node: {dname} ({seen})")
                    lat = c.get("adv_lat", 0.0)
                    lon = c.get("adv_lon", 0.0)
                    if lat and lon and abs(lat) > 0.01:
                        self.node_coords[dname] = (float(lat), float(lon))
                        if len(self.node_coords) == 1 and self.self_lat is None:
                            self.map_lat, self.map_lon = float(lat), float(lon)

            try:
                mc.subscribe(EventType.CHANNEL_MSG_RECV, _on_rx)
                mc.subscribe(EventType.CONTACT_MSG_RECV, _on_rx)
                mc.subscribe(EventType.ADVERTISEMENT, _on_adv)
                mc.subscribe(EventType.NEW_CONTACT, _on_adv)
                mc.subscribe(EventType.NEXT_CONTACT, _on_next_contact)
                mc.subscribe(EventType.ACK, _on_ack)
            except Exception:
                pass
            if hasattr(mc, "start_auto_message_fetching"):
                try:
                    await mc.start_auto_message_fetching()
                except Exception:
                    pass
            await self._refresh_nodes_async()
            # Poprawki MeshCore po połączeniu (pkt 11, 12, 19, 21):
            # zegar radia (zły zegar psuje logowanie do pokoju i
            # catch-up postów), manual_add_contacts z SELF_INFO,
            # limity z DEVICE_INFO (nie zakładamy 8 kanałów / 32 kontaktów).
            try:
                await mc.commands.set_time(int(time.time()))
                self.log("Radio clock synced.")
            except Exception as exc:
                self.log(f"Clock sync failed: {exc}")
            try:
                _info = mc.self_info if isinstance(getattr(mc, "self_info", None), dict) else {}
                if "manual_add_contacts" in _info:
                    self.manual_add_contacts = bool(_info.get("manual_add_contacts"))
                    if self.manual_add_contacts:
                        self.log("UWAGA: manual_add_contacts jest WŁĄCZONE — nowe osoby trafiają na listę oczekujących i nie mogą do Ciebie pisać, dopóki ich nie zaakceptujesz.")
            except Exception:
                pass
            try:
                _dev = await mc.commands.send_device_query()
                _dp = getattr(_dev, "payload", None) or {}
                if isinstance(_dp, dict) and _dp:
                    self.device_info = _dp
                    self.log(f"Device: max_contacts={_dp.get('max_contacts', '?')} max_channels={_dp.get('max_channels', '?')}")
            except Exception:
                pass
            # Zapisane ustawienia MeshCore po połączeniu: region
            # (flood scope, też jako domyślny w radiu) i tryb hash
            # ścieżki. Bez regionu repeatery mogą odrzucać floody.
            try:
                if self.flood_scope:
                    await mc.commands.set_flood_scope(self.flood_scope)
                    await mc.commands.set_default_flood_scope(self.flood_scope)
                    self.log(f"Flood scope ustawiony: {self.flood_scope}")
            except Exception as exc:
                self.log(f"Flood scope failed: {exc}")
            try:
                if self.path_hash_mode in (1, 2):
                    await mc.commands.set_path_hash_mode(self.path_hash_mode)
                    self.log(f"Path hash mode: {path_hash_label(self.path_hash_mode)}")
            except Exception as exc:
                self.log(f"Path hash mode failed: {exc}")
            try:
                _pend = getattr(mc, "pending_contacts", None)
                if isinstance(_pend, dict):
                    self.pending_contacts = dict(_pend)
                    if _pend:
                        self.log(f"Oczekujący kontakty: {len(_pend)} (zakładka Nodes -> Pending Contacts)")
            except Exception:
                pass
            # Ponowne logowanie do pokoi z zapisanymi hasłami (pkt 8):
            # radio nie pamięta haseł, sesja jest per połączenie.
            try:
                # Krok 6 modularizacji: lista logowań w brickmesh_radio.py.
                _saved = dict(self.room_passwords.passwords)
                _to_login = build_relogin_list(_saved, self.node_targets)
                if _to_login:
                    # Osobny wątek (nie run_in_thread — jego strażnik
                    # busy pozwoliłby tylko na jedno logowanie).
                    def _relogin_all():
                        for _n, _pk, _pw in _to_login:
                            try:
                                self.login_room(_n, _pk, _pw)
                            except Exception as exc:
                                self.log(f"Room re-login failed ({_n}): {exc}")

                    threading.Thread(target=_relogin_all, daemon=True).start()
            except Exception:
                pass

        asyncio.run_coroutine_threadsafe(_connect(), self._loop).result(timeout=25)

    def open_ble_scan(self):
        """Otworz okienko skanowania BLE i wystartuj skanowanie w tle.

        Okienko pokazuje urzadzenia na zywo, w miare wykrywania — nie
        trzeba czekac na koniec skanowania, zeby cos wybrac.
        """
        self._ble_scan_gen += 1
        self.ble_scan_popup = True
        self.ble_scan_idx = 0
        self.ble_scan_done = False
        self.ble_devices = []
        # Skan BLE nie uzywa USB ani flagi busy — odpala wlasny watek,
        # a nie run_in_thread(). Inaczej skan odpalony w trakcie
        # laczenia USB po starcie (zajmuje busy nawet 25 s) byl po
        # cichu odrzucany ("Busy with another operation..."), a okienko
        # i tak sie otwieralo i wisialo na "Scanning..." z pusta lista.
        def _scan_wrapper():
            try:
                self.scan_ble_devices()
            except Exception as exc:
                traceback.print_exc()
                self.log(f"Error: {exc}")
                self.ble_scan_done = True

        threading.Thread(target=_scan_wrapper, daemon=True).start()

    def scan_ble_devices(self):
        """Skanuj BLE na zywo (12 s): urzadzenia trafiaja na liste w miare
        wykrywania (callback bleak), a nie dopiero po zakonczeniu skanu.

        Skan przerywa sie sam, gdy uzytkownik zamknie okienko albo otworzy
        je ponownie (nowy _ble_scan_gen).
        """
        try:
            from bleak import BleakScanner
        except ImportError:
            self.log("bleak not installed (pip install bleak).")
            return

        gen = self._ble_scan_gen

        async def _scan():
            fix_loop_clock_resolution()
            self.log("Scanning BLE devices (12s)...")
            raw = {}

            def _cb(dev, adv):
                raw[dev.address] = (dev, adv)
                # Krok 6 modularizacji: mapowanie wynikow w brickmesh_radio.py.
                self.ble_devices = format_ble_scan(raw)

            scanner = BleakScanner(detection_callback=_cb)
            await scanner.start()
            try:
                for _ in range(24):  # 12 s po 0,5 s
                    if not self.ble_scan_popup or gen != self._ble_scan_gen:
                        break
                    await asyncio.sleep(0.5)
            finally:
                await scanner.stop()
            self.ble_scan_done = True
            devices = self.ble_devices
            mesh = [d for d in devices if d[3]]
            if mesh:
                self.log(f"Found {len(mesh)} MeshCore BLE radio(s) of {len(devices)} device(s). Select & press A.")
            elif devices:
                self.log(f"No MeshCore radio found — {len(devices)} BLE device(s). Select & press A.")
            else:
                self.log("No BLE devices found.")

        asyncio.run(_scan())

    def connect_ble_device(self, name, addr, is_meshcore=False):
        """Connect to a selected BLE MeshCore device (1 retry)."""
        self.log(f"Connecting BLE: {name} ({addr})...")
        if not is_meshcore:
            self.log("Note: device is not advertising the MeshCore service — connect may fail.")
        try:
            from meshcore import MeshCore
        except ImportError as exc:
            self.log(f"MeshCore ImportError: {exc}")
            return

        # Najpierw rozlacz biezaca sesje (zwykle USB): inaczej stara
        # sesja trzyma radio/konsolę i BLE nie moze sie polaczyc.
        if self.mc is not None or self.mt is not None:
            if needs_disconnect_before_connect(self._mc_transport, "ble"):
                self.log("Rozlaczam USB przed polaczeniem BLE...")
                self._disconnect_current()

        save_ble_config(addr, self.ble_pin)
        subprocess.run(["bluetoothctl", "trust", addr], capture_output=True)

        async def _ble_conn():
            mc = await MeshCore.create_ble(addr, pin=self.ble_pin)
            self.mc = mc
            self._mc_transport = "ble"
            # Krok 6 modularizacji: nazwa z self_info w brickmesh_radio.py.
            n = ble_display_name(mc.self_info, name)
            self.messages.append(f"[BLE] Connected: {n} ({addr})")
            self.log(f"Connected BLE: {n}")
            await self._refresh_nodes_async()

        last_exc = None
        for attempt in (1, 2):
            try:
                # Parowanie (discovery + PIN + connect) potrafi zajac
                # >15 s; na cegle samo polaczenie po naprawie zegara
                # zajelo 8,5 s. 45 s daje zapas bez zawieszania UI.
                asyncio.run_coroutine_threadsafe(_ble_conn(), self._loop).result(timeout=45)
                return
            except Exception as exc:
                last_exc = exc
                if attempt == 1:
                    self.log(f"BLE connect failed (attempt 1/2): {exc} — retrying...")
                    time.sleep(1.0)
        self.log(f"Failed to connect to device: {last_exc}. Is it a MeshCore radio? Try scanning again.")

    def _append_chat_line(self, chan, line):
        """Append a line to a specific mIRC channel buffer and global history."""
        append_chat_line(self.chat_channels, self.chat_buffers, self.messages, chan, line)
        self._save_chat_history()

    def send_mesh_message(self, text):
        """Send a MeshCore/Meshtastic message or handle mIRC slash commands."""
        raw = text.strip()
        if not raw:
            return
        chan = self.chat_target[0] if self.chat_target else "#Public"
        _cmd = parse_slash_command(raw)
        if _cmd is not None:
            cmd, arg = _cmd
            if cmd == "/advert":
                self.run_in_thread(self.apply_config_action, 2)
                self._append_chat_line(chan, f"* [{time.strftime('%m-%d %H:%M')}] Sent Flood Advert")
            elif cmd == "/ping":
                self.run_in_thread(self.run_range_ping)
                self._append_chat_line(chan, f"* [{time.strftime('%m-%d %H:%M')}] Range ping started")
            elif cmd == "/trace" and self.chat_target:
                self.run_in_thread(self.run_traceroute, self.chat_target[0], self.chat_target[1])
            elif cmd == "/login" and self.chat_target:
                self.run_in_thread(self.login_room, self.chat_target[0], self.chat_target[1], arg)
            elif cmd == "/clear":
                self.chat_buffers[chan] = []
            else:
                self._append_chat_line(chan, f"* Unknown cmd: {cmd}")
            return
        ts_s = time.strftime("%m-%d %H:%M")
        if self.protocol == "Meshtastic":
            if self.mt is None:
                self.log("Not connected to Meshtastic! Press Connect first.")
                return
            if self.chat_target is not None:
                target_name, target_id = self.chat_target
                self.mt.sendText(raw, destinationId=target_id)
                self._append_chat_line(target_name, f"[{ts_s}] <You> {raw}")
                self.log(f"DM -> {target_name}: {raw}")
            else:
                self.mt.sendText(raw)
                self._append_chat_line("#Public", f"[{ts_s}] <You> {raw}")
                self.log(f"Sent (Meshtastic): {raw}")
            return
        if self.mc is None:
            self.log("Not connected! Press Connect first.")
            return

        target = self.chat_target
        if target is None:
            # Kanał publiczny: NIE MA ACK — nigdy nie pokazuj, że doszło.
            # Limit 133 znaki, dzielenie na kawałki (pkt 3, 17).
            for chunk in split_message(raw, MAX_DM_CHARS):
                threading.Thread(
                    target=self._send_channel_thread, args=(chunk, ts_s), daemon=True
                ).start()
            return

        target_name, target_id = target
        ctype = self.contact_types.get(str(target_id).lower(), 1)
        in_contacts = str(target_id).lower() in self.contact_types
        out_len = self.contact_paths.get(str(target_id).lower(), -1)
        if ctype == 3:
            # Pokój: post to DM do serwera pokoju, tylko po zalogowaniu
            # i tylko z prawem pisania (pkt 7, 9). Bez logowania post
            # nie zapisuje się — nie udawaj wysłania.
            warn = room_post_precheck(self.room_logins, target_id, target_name)
            if warn:
                self._append_chat_line(target_name, f"* [{ts_s}] {warn}")
                self.log(f"Room post blocked ({target_name}): not logged in / read-only")
                return
            for chunk in split_message(raw, MAX_ROOM_POST_CHARS):
                threading.Thread(
                    target=self._send_dm_thread,
                    args=(target_name, target_id, chunk, ts_s, out_len),
                    daemon=True,
                ).start()
            return
        # DM do użytkownika: ostrzeżenia raz per cel (pkt 4, 18),
        # potem wysyłka z ACK w osobnym wątku (pkt 1, 2, 15).
        for warn in dm_precheck(ctype, target_name, in_contacts, out_len):
            key = (target_id, warn)
            if key not in self._dm_warned:
                self._dm_warned.add(key)
                self._append_chat_line(target_name, f"* [{ts_s}] {warn}")
        if self.delivery_tracker.backpressure():
            self._append_chat_line(
                target_name,
                f"* [{ts_s}] Za dużo oczekujących wiadomości (max 8 ACK-ów) — poczekaj chwilę.",
            )
            return
        for chunk in split_message(raw, MAX_DM_CHARS):
            threading.Thread(
                target=self._send_dm_thread,
                args=(target_name, target_id, chunk, ts_s, out_len),
                daemon=True,
            ).start()

    def _send_dm_thread(self, target_name, target_id, text, ts_s, out_len=-1):
        """Wyślij DM w osobnym wątku i dopisz wynik do czatu.

        MSG_SENT != dostarczono: dopiero ACK z send_msg_with_retry
        znaczy, że wiadomość doszła. Brak ACK = komunikat w czacie,
        nie udawane '<You>' (pkt 1, 2, 5). Slot w DeliveryTracker
        jest rezerwowany na czas wysyłki (max 8 pending ACK-ów);
        prawdziwe eventy ACK wyrejestrowuje globalny _on_ack."""
        if not self.delivery_tracker.reserve():
            self._append_chat_line(
                target_name,
                f"* [{ts_s}] Za dużo oczekujących wiadomości (max 8 ACK-ów) — poczekaj chwilę.",
            )
            return
        try:
            delivered, _res = asyncio.run_coroutine_threadsafe(
                send_dm_with_ack(
                    self.mc, target_id, text, out_path_len=out_len,
                    tracker=self.delivery_tracker,
                ),
                self._loop,
            ).result(timeout=90)
        except Exception as exc:
            delivered = False
            self.log(f"DM error ({target_name}): {exc}")
        finally:
            self.delivery_tracker.release()
        if delivered:
            self._append_chat_line(target_name, you_line(text, ts_s))
            self.log(f"DM delivered -> {target_name}: {text}")
        else:
            self._append_chat_line(target_name, dm_failed_line(target_name, text, ts_s))
            self.log(f"DM NOT delivered -> {target_name}: {text}")

    def _send_channel_thread(self, text, ts_s):
        """Wyślij wiadomość na kanał 0. Kanały nie mają ACK (pkt 3)."""
        try:
            res = asyncio.run_coroutine_threadsafe(
                self.mc.commands.send_chan_msg(0, text), self._loop
            ).result(timeout=15)
            if is_channel_error_result(res):
                self._append_chat_line("#Public", channel_error_line(text, ts_s, text))
                self.log(f"Channel send error: {res}")
                return
        except Exception as exc:
            self._append_chat_line("#Public", channel_error_line(text, ts_s, exc))
            self.log(f"Channel send error: {exc}")
            return
        self._append_chat_line("#Public", channel_you_line(text, ts_s))
        self.log(f"Sent (channel, no ACK): {text}")

    @staticmethod
    def _load_chat_history():
        """Load recent chat messages from chat_history.json."""
        return load_chat_history()

    def _save_chat_history(self):
        """Persist recent chat messages to chat_history.json."""
        save_chat_history(self.messages)

    def refresh_github_catalog(self):
        """Fetch latest Xiao_S3_WIO *-merged.bin releases from meshcore-dev/MeshCore."""
        self.log("Fetching latest Xiao_S3_WIO releases from GitHub...")
        api_url = "https://api.github.com/repos/meshcore-dev/MeshCore/releases?per_page=15"
        req = urllib.request.Request(
            api_url, headers={"User-Agent": "BrickMesh/1.0"}
        )
        found_by_role = {}
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                releases = json.loads(resp.read().decode("utf-8"))
            # Krok 3b: parsowanie release'ów w brickmesh_firmware.py.
            found_by_role.update(parse_meshcore_releases(releases))
        except Exception as exc:
            self.log(f"GitHub fetch error: {exc}")
            return

        # Also fetch latest Meshtastic ESP32-S3 zip
        try:
            mt_url = "https://api.github.com/repos/meshtastic/firmware/releases/latest"
            mt_req = urllib.request.Request(mt_url, headers={"User-Agent": "BrickMesh/1.0"})
            with urllib.request.urlopen(mt_req, timeout=10) as resp:
                mt_rel = json.loads(resp.read().decode("utf-8"))
            # Krok 3b: wybór zipa w brickmesh_firmware.py.
            mt_entry = parse_meshtastic_release(mt_rel)
            if mt_entry is not None:
                found_by_role[mt_entry[0]] = mt_entry[1]
        except Exception as exc:
            self.log(f"Meshtastic fetch error: {exc}")

        if found_by_role:
            self.catalog = list(found_by_role.values())
            save_catalog(self.catalog)
            self.log(f"Updated {len(self.catalog)} Xiao_S3_WIO firmwares.")
        else:
            self.log("No Xiao_S3_WIO *-merged.bin found.")

    def download_and_flash(self, item):
        """Download firmware .bin over Wi-Fi if needed, then flash via esptool.

        Cienki delegat — cala logika flasha jest od nowa w
        brickmesh_flash.py (osobny proces na probe, automatyczny reset
        w bootloader, retry, osobna weryfikacja).
        """
        from brickmesh_flash import run_flash

        self.flash_popup = {"title": item["name"], "status": "Preparing...", "pct": 0.0, "done": False}

        def _progress(pct, status):
            if self.flash_popup is not None:
                self.flash_popup["pct"] = pct
                self.flash_popup["status"] = status
            self.status_line = f"Flashing {item['name']}: {pct:.1f}%"

        def _disconnect():
            # Odłącz radio PRZED flashem: połączenie MeshCore trzyma
            # interfejs USB, inaczej esptool dostaje
            # "USBError: [Errno 16] Resource busy" i flash pada na sync.
            if self.mc is not None:
                try:
                    asyncio.run_coroutine_threadsafe(self.mc.disconnect(), self._loop).result(timeout=5)
                except Exception as exc:
                    self.log(f"Radio disconnect before flash: {exc}")
                self.mc = None
                self._mc_transport = None
                time.sleep(1.0)

        outcome = run_flash(item, FIRMWARE_DIR, log=self.log,
                            progress=_progress, disconnect=_disconnect)
        self.log(outcome["log"])
        if self.flash_popup is not None:
            self.flash_popup.update({"pct": outcome["pct"], "status": outcome["message"], "done": True})


    def install_dependencies_wifi(self):
        """Download pure-Python wheel dependencies from PyPI into lib/ without pip."""
        lib_dir = os.path.join(APP_DIR, "lib")
        os.makedirs(lib_dir, exist_ok=True)
        pkgs = [
            "pyserial",
            "pyserial-asyncio",
            "pyusb",
            "esptool",
            "pycryptodome",
            "pycayennelpp",
            "dbus-fast",
            "bleak",
            "meshcore",
            "pypubsub",
            "protobuf",
            "tabulate",
            "packaging",
            "meshtastic",
            "apsw",
        ]
        for pkg in pkgs:
            self.log(f"Installing {pkg} from PyPI...")
            try:
                with urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json", timeout=10) as r:
                    data = json.loads(r.read().decode("utf-8"))
                whl_url = ""
                urls = data.get("urls", [])
                for f in urls:
                    if f.get("filename", "").endswith("none-any.whl"):
                        whl_url = f.get("url", "")
                        break
                if not whl_url:
                    for f in urls:
                        fn = f.get("filename", "")
                        if fn.endswith(".whl") and "aarch64" in fn and ("cp312" in fn or "abi3" in fn) and "musllinux" not in fn:
                            whl_url = f.get("url", "")
                            break
                if not whl_url:
                    for f in urls:
                        fn = f.get("filename", "")
                        if fn.endswith(".whl") and "aarch64" in fn and ("cp312" in fn or "abi3" in fn):
                            whl_url = f.get("url", "")
                            break
                if not whl_url:
                    for f in urls:
                        if f.get("filename", "").endswith(".whl"):
                            whl_url = f.get("url", "")
                            break
                if not whl_url:
                    self.log(f"No wheel found for {pkg}")
                    continue
                tmp_whl = os.path.join(lib_dir, f"{pkg}.whl")
                urllib.request.urlretrieve(whl_url, tmp_whl)
                with zipfile.ZipFile(tmp_whl, "r") as zf:
                    zf.extractall(lib_dir)
                os.remove(tmp_whl)
            except Exception as exc:
                self.log(f"Install {pkg} error: {exc}")
                return
        self._init_mbtiles()
        self.log("Dependencies installed in lib/!")

    # Gałąź testowa (beta) do pobrania z menu — np. krok 2 modularizacji.
    BETA_BRANCH = "muse/modularizacja-krok-2"
    # Moduły modularizacji — po merge bety do main (2026-12-13) są
    # na obu gałęziach i MUSZĄ być pobierane także przy aktualizacji
    # stabilnej (main), inaczej brickmesh.py nie wstanie po update
    # (brak brickmesh_asyncio_fix.py itd.). Lista historycznie zwana
    # BETA_EXTRA_FILES; update_from_github() dokłada ją zawsze.
    BETA_EXTRA_FILES = [
        "brickmesh_tiles.py", "brickmesh_qr.py", "brickmesh_battery.py",
        "brickmesh_ui.py", "brickmesh_nodes.py", "brickmesh_chat.py",
        "brickmesh_map.py", "brickmesh_radio.py", "brickmesh_contacts.py",
        "brickmesh_settings.py", "brickmesh_firmware.py", "brickmesh_flash.py",
        "brickmesh_esptool_run.py", "brickmesh_connection.py",
        "brickmesh_suggest.py",
        "brickmesh_radar.py", "brickmesh_signal.py",
        "brickmesh_screensaver.py", "brickmesh_asyncio_fix.py",
    ]

    def update_from_github(self, branch="main"):
        """Download BrickMesh app files from github.com/kawaczek/BrickMesh/<branch>.

        branch="main" = wersja stabilna, branch=BETA_BRANCH = beta testowa.
        """
        base = f"https://raw.githubusercontent.com/kawaczek/BrickMesh/{branch}"
        files = ["brickmesh.py", "usb_cdc_serial.py", "brickmesh_utils.py", "brickmesh_delivery.py", "brickmesh_rooms.py", "brickmesh_meshcore_settings.py", "PATCH-meshcore-2.3.22-login-nul.patch", "PATCH-meshcore-2.3.22-login-nul.md", "launch.sh", "config.json", "firmware_catalog.json", "README.md"]
        # Po merge bety do main moduły są na main — pobieraj je zawsze,
        # także przy aktualizacji stabilnej, inaczej aplikacja nie wstanie.
        files = files + list(self.BETA_EXTRA_FILES)
        title = "Beta BrickMesh (GitHub)" if branch != "main" else "Update BrickMesh (GitHub)"
        self.flash_popup = {"title": title, "pct": 5, "status": "Connecting to GitHub...", "done": False}
        try:
            staged = {}
            for idx, fn in enumerate(files):
                self.flash_popup.update({"pct": int(10 + 70 * (idx + 1) / len(files)), "status": f"Downloading {fn}..."})
                req = urllib.request.Request(f"{base}/{fn}", headers={"User-Agent": "BrickMesh/1.0"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    data = r.read()
                if fn == "brickmesh.py":
                    compile(data.decode("utf-8"), "brickmesh.py", "exec")
                staged[fn] = data
            for fn, data in staged.items():
                dst = os.path.join(APP_DIR, fn)
                tmp = dst + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, dst)
                if fn == "launch.sh":
                    try:
                        os.chmod(dst, 0o755)
                    except Exception:
                        pass
            self.flash_popup.update({"pct": 100, "status": "Update OK! Restart BrickMesh ([A] Close)", "done": True})
            self.log(f"Updated BrickMesh from GitHub ({branch})! Restart app.")
        except Exception as exc:
            self.flash_popup.update({"status": f"Update failed: {str(exc)[:38]}", "done": True})
            self.log(f"GitHub update error: {exc}")

    def _rebuild_fonts(self):
        """Rebuild Pygame fonts according to self.font_delta (-4..+6)."""
        d = max(-4, min(6, int(self.font_delta)))
        self.font_delta = d
        self.font_lg = pygame.font.SysFont("dejavusansmono", 28 + d, bold=True)
        self.font_md = pygame.font.SysFont("dejavusansmono", 22 + d)
        self.font_sm = pygame.font.SysFont("dejavusansmono", 18 + d)

    def cycle_font_size(self, step=2):
        """Cycle font_delta through -4, -2, 0, +2, +4, +6 and save."""
        nxt = self.font_delta + step
        if nxt > 6:
            nxt = -4
        elif nxt < -4:
            nxt = 6
        self.font_delta = nxt
        self._rebuild_fonts()
        save_settings(self.protocol, self.preset_idx, self.lang, font_delta=self.font_delta)
        self.log(f"Font size: {18 + self.font_delta}pt")

    # Czyste helpery przeniesione do brickmesh_utils.py (krok 1 modularizacji).
    # Logika mieszka w brickmesh_utils; tu tylko aliasy, żeby wywołania
    # self._node_group_key / self._format_node_name / self._format_last_seen
    # działały bez zmian (m.in. sort(key=self._node_group_key)).
    _node_group_key = staticmethod(_node_group_key_fn)
    _format_node_name = staticmethod(_format_node_name_fn)
    _format_last_seen = staticmethod(_format_last_seen_fn)

    async def _refresh_nodes_async(self):
        """Fetch contacts/nodes from active MeshCore session."""
        if self.mc is None:
            return
        try:
            res = await self.mc.commands.get_contacts(timeout=15)
            contacts = getattr(self.mc, "contacts", None)
            if not contacts:
                payload = getattr(res, "payload", res)
                if isinstance(payload, dict) and "reason" not in payload:
                    contacts = payload
            if isinstance(contacts, dict) and contacts:
                # Krok 5 modularizacji: budowa wierszy w brickmesh_nodes.py;
                # tu zostaje tylko async i stan aplikacji.
                rows, self.contact_types, self.contact_paths = build_meshcore_node_rows(
                    contacts, self._format_node_name, self._format_last_seen
                )
                self.nodes_list = [r[2] for r in rows]
                for _, _, entry, dname, k in rows:
                    self.node_targets[entry] = (dname, k)
            self.log(f"Nodes loaded: {len(self.nodes_list)}")
        except Exception as exc:
            self.log(f"Nodes fetch error: {exc}")
        # Oczekujący kontakty z biblioteki (manual_add_contacts):
        # dict klucz publiczny -> kontakt, odświeżany przy każdym
        # odświeżeniu węzłów, żeby lista w Nodes była aktualna.
        try:
            _pend = getattr(self.mc, "pending_contacts", None)
            if isinstance(_pend, dict):
                self.pending_contacts = dict(_pend)
        except Exception:
            pass

    def _load_meshtastic_nodes(self):
        """Populate nodes_list and node_targets from Meshtastic nodeDB."""
        # Krok 5 modularizacji: budowa wierszy w brickmesh_nodes.py.
        if self.mt is not None and getattr(self.mt, "nodes", None):
            rows = build_meshtastic_node_rows(self.mt.nodes, self._format_last_seen)
            self.nodes_list = [r[1] for r in rows]
            for _, entry, nm, nid in rows:
                self.node_targets[entry] = (nm, nid)
            self.log(f"Meshtastic nodes: {len(self.nodes_list)}")
            return True
        return False

    def refresh_nodes(self):
        """Trigger node list refresh for active protocol."""
        if self.protocol == "Meshtastic":
            if self.mt is None:
                self.log("Connect to Meshtastic first!")
                return
            if not self._load_meshtastic_nodes():
                self.log("Meshtastic: 0 nodes.")
            return
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        asyncio.run_coroutine_threadsafe(self._refresh_nodes_async(), self._loop).result(timeout=15)

    # Krok 2 modularizacji: cache kafelków w brickmesh_tiles.py.
    # Metody poniżej to tylko cienkie delegaty — logika jest w TileCache,
    # a wywołania w tym pliku działają bez zmian.
    @staticmethod
    def _open_sqlite(path):
        """Open SQLite DB using stdlib sqlite3 or apsw from lib/."""
        return TileCache.open_sqlite(path)

    def _init_mbtiles(self):
        """Initialize single-file offline.mbtiles SQLite cache if sqlite3 or apsw is available."""
        self.tiles.init_mbtiles()
        self.mbtiles_ok = self.tiles.mbtiles_ok

    def _mbtiles_files(self):
        """Return all .mbtiles files in tiles_dir (external packs first, then offline.mbtiles)."""
        return self.tiles.mbtiles_files()

    def _read_tile_bytes(self, z, xt, yt):
        """Read tile bytes from .mbtiles (sqlite3/apsw), .zip packs, or PNG fallback."""
        return self.tiles.read_tile_bytes(z, xt, yt)

    def _store_tile_bytes(self, z, xt, yt, data):
        """Save tile bytes into offline.mbtiles if sqlite3/apsw exists, else PNG in tiles/."""
        self.tiles.store_tile_bytes(z, xt, yt, data)

    def _get_or_fetch_tile(self, z, xt, yt, cache_only=False):
        """Return tile bytes from .mbtiles/PNG cache, or fetch from OSM and store."""
        return self.tiles.get_or_fetch_tile(z, xt, yt, cache_only=cache_only)

    def download_map_tile(self, precache_zooms=True, cache_only=False):
        """Load 3x3 OSM grid from .mbtiles/cache and optionally pre-cache zoom pyramid."""
        import io
        import math

        self._map_loading = True
        try:
            self._download_map_tile_impl(precache_zooms, cache_only, io, math)
        finally:
            self._map_loading = False

    def _download_map_tile_impl(self, precache_zooms, cache_only, io, math):
        """Inner map tile loader and zoom pyramid pre-cacher.

        Krok 7 modularizacji: czysta matematyka kafelków
        (siatka 3x3, początek siatki, piramida zoomów) jest
        w brickmesh_map.py; tu zostaje renderowanie na pygame,
        pobieranie przez TileCache, logi i time.sleep.
        """
        net_ok = not cache_only

        def _render_current():
            nonlocal net_ok
            z = self.map_zoom
            cx_t, cy_t = center_tile(self.map_lat, self.map_lon, z)
            grid = pygame.Surface((768, 768))
            grid.fill(BG_COLOR)
            for _z, xt, yt in grid_tiles(self.map_lat, self.map_lon, z):
                try:
                    data, fetched = self._get_or_fetch_tile(z, xt, yt, cache_only=not net_ok)
                    if data:
                        tile_img = pygame.image.load(io.BytesIO(data))
                        grid.blit(tile_img, ((xt - cx_t + 1) * 256, (yt - cy_t + 1) * 256))
                    if fetched:
                        time.sleep(0.05)
                except Exception:
                    net_ok = False
            self.map_origin_px = map_origin_px(cx_t, cy_t)
            self.map_surf = grid

        _render_current()
        if not precache_zooms or not net_ok:
            return

        added = 0
        for z, rad in PYRAMID_ZOOMS:
            if not net_ok:
                break
            self.log(f"MBTiles pre-cache z={z} ({(rad * 2 + 1) ** 2} tiles)...")
            for xt, yt in pyramid_tiles(self.map_lat, self.map_lon, z, rad):
                if not net_ok:
                    break
                try:
                    _, fetched = self._get_or_fetch_tile(z, xt, yt, cache_only=not net_ok)
                    if fetched:
                        added += 1
                        time.sleep(0.06)
                except Exception:
                    net_ok = False
        _render_current()
        self.log(f"Map ready (+{added} new tiles, z=8..19, {len(self.node_coords)} nodes)")

    def set_manual_location(self, lat, lon):
        """Save manually pointed map center as My Location (and update XIAO if connected).

        Krok 7 modularizacji: konwersja współrzędnych, komunikat
        logu i strażnik wysyłki do XIAO są w brickmesh_map.py;
        tu zostaje zapis ustawień, log i wysłanie przez pętlę asyncio.
        """
        self.self_lat, self.self_lon = parse_manual_location(lat, lon)
        save_settings(self.protocol, self.preset_idx, self.lang, self.self_lat, self.self_lon)
        self.log(saved_pos_message(self.self_lat, self.self_lon))
        if can_push_coords(self.mc):
            asyncio.run_coroutine_threadsafe(
                self.mc.commands.set_coords(self.self_lat, self.self_lon), self._loop
            )

    def run_traceroute(self, target_name, target_id):
        """Run MeshCore Path Discovery (traceroute) to a selected node."""
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        self.log(f"Traceroute -> {target_name}...")

        async def _trace():
            res = await self.mc.commands.send_path_discovery_sync(target_id, timeout=12)
            if res is None or not isinstance(getattr(res, "payload", None), dict):
                self.trace_popup = [f"Traceroute: {target_name}", "No path response (timeout)."]
                self.log(f"Traceroute timeout: {target_name}")
                return
            pl = res.payload
            # Krok 5 modularizacji: formatowanie ścieżek i linii popupu
            # w brickmesh_nodes.py; tu zostaje tylko async i stan.
            self.trace_popup, out_s = traceroute_popup_lines(target_name, pl, self.node_targets)
            self.rssi_history.append(f"Trace {target_name}: {out_s}")
            self.log(f"Trace OK: {out_s}")

        asyncio.run_coroutine_threadsafe(_trace(), self._loop).result(timeout=16)

    def import_contacts_file(self):
        """Import contacts from contacts_import.txt (Name,hex_key per line)."""
        # Krok 3c modularizacji: parsowanie i plik w brickmesh_contacts.py;
        # tu zostaje tylko async (add_contact) i logowanie.
        imp_path = os.path.join(APP_DIR, "contacts_import.txt")
        if ensure_import_file(imp_path):
            self.log("Created empty contacts_import.txt")
            return
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        contacts = load_import_contacts(imp_path)
        added = 0

        async def _imp():
            nonlocal added
            for c in contacts:
                await self.mc.commands.add_contact(c)
                added += 1

        asyncio.run_coroutine_threadsafe(_imp(), self._loop).result(timeout=15)
        self.log(f"Imported {added} contacts from contacts_import.txt")
        if added:
            self.refresh_nodes()

    def login_room(self, target_name, target_id, pwd):
        """Logowanie do pokoju MeshCore (pkt 6, 7, 8, 10).

        Rozróżnia sukces / złe hasło / timeout: login_with_failed_
        detection() subskrybuje LOGIN_SUCCESS i LOGIN_FAILED ZANIM
        wyśle login (send_login_sync w 2.3.22 czeka tylko na sukces,
        więc złe hasło wyglądałoby jak timeout). Gdy ta ścieżka
        jest niedostępna, wraca do send_login_sync (None = timeout,
        bez rozróżnienia). Wynik pokazujemy W CZACIE, nie tylko
        w logach, a hasło zapisujemy per pokój dopiero po udanym
        logowaniu."""
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        pwd = (pwd or "").strip()
        if not pwd:
            # Puste hasło = próba gościa bez hasła; pokój może ją
            # przyjąć jako tylko-do-odczytu albo odrzucić (pkt 7).
            self._append_chat_line(
                target_name,
                f"* [{time.strftime('%m-%d %H:%M')}] Logowanie do {target_name} bez hasła — pokój może przyjąć je tylko do odczytu.",
            )
        self.log(f"Logging in to Room: {target_name}...")

        async def _login():
            outcome = "timeout"
            payload = {}
            try:
                outcome, payload = await login_with_failed_detection(
                    self.mc, target_id, pwd, timeout_s=12
                )
            except Exception as exc:
                self.log(f"Login failed-detection unavailable, fallback to send_login_sync: {exc}")
                res = await self.mc.commands.send_login_sync(target_id, pwd, timeout=12)
                if res is not None:
                    outcome = "success"
                    payload = getattr(res, "payload", None) or {}
                else:
                    outcome = "timeout"
                    payload = {}
            if outcome == "success":
                session = self.room_logins.mark_success(target_id, payload)
                if pwd:
                    self.room_passwords.set(target_id, pwd)
                text = login_outcome_text(
                    "success", target_name,
                    can_write=session["can_write"],
                    permissions=session["permissions"],
                )
                self._append_chat_line(target_name, f"* [{time.strftime('%m-%d %H:%M')}] {text}")
                self.log(f"Room Login OK: {target_name} (can_write={session['can_write']}, perms={session['permissions']})")
            elif outcome == "failed":
                self.room_logins.mark_failed(target_id)
                text = login_outcome_text("failed", target_name)
                self._append_chat_line(target_name, f"* [{time.strftime('%m-%d %H:%M')}] {text}")
                self.log(f"Room Login FAILED (złe hasło / brak dostępu): {target_name}")
            else:
                self.room_logins.mark_timeout(target_id)
                text = login_outcome_text("timeout", target_name)
                self._append_chat_line(target_name, f"* [{time.strftime('%m-%d %H:%M')}] {text}")
                self.log(f"Room Login timeout (not necessarily denied): {target_name}")

        asyncio.run_coroutine_threadsafe(_login(), self._loop).result(timeout=16)

    def accept_pending_contact(self, pubkey):
        """Zaakceptuj oczekujący kontakt (manual_add_contacts).

        Akceptacja = add_contact(kontakt z biblioteki) + usunięcie
        go z listy oczekujących (pop_pending_contact). Wołane
        w osobnym wątku (run_in_thread)."""
        # Krok 3c modularizacji: lookup i nazwa w brickmesh_contacts.py;
        # tu zostaje tylko async (add_contact / pop_pending_contact),
        # logowanie i odświeżenie listy.
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        key, contact = lookup_pending(self.pending_contacts, pubkey)
        if contact is None:
            self.log(f"Pending contact not found: {key[:6]}")
            return
        nm = pending_display_name(contact, key)
        try:
            asyncio.run_coroutine_threadsafe(
                self.mc.commands.add_contact(contact), self._loop
            ).result(timeout=15)
        except Exception as exc:
            self.log(f"Accept contact failed ({nm}): {exc}")
            return
        try:
            self.mc.pop_pending_contact(key)
        except Exception:
            pass
        self.pending_contacts.pop(key, None)
        self.log(f"Zaakceptowano kontakt: {nm} (może już do Ciebie pisać)")
        self.refresh_nodes()

    def reject_pending_contact(self, pubkey):
        """Odrzuć oczekujący kontakt (tylko z listy oczekujących).

        Kontakt nie jest jeszcze kontaktem w radiu, więc nie ma
        czego usuwać z radia — wystarczy pop_pending_contact.
        Wołane w osobnym wątku (run_in_thread)."""
        # Krok 3c modularizacji: lookup i nazwa w brickmesh_contacts.py.
        key, contact = lookup_pending(self.pending_contacts, pubkey)
        nm = pending_display_name(contact, key)
        try:
            if self.mc is not None:
                self.mc.pop_pending_contact(key)
        except Exception:
            pass
        self.pending_contacts.pop(key, None)
        self.log(f"Odrzucono oczekujący kontakt: {nm}")
        self.refresh_nodes()

    def _apply_flood_scope_thread(self):
        """Zastosuj zapisany region w radiu (sesja + domyślny)."""
        # Krok 6 modularizacji: strażniki w brickmesh_radio.py.
        msg = check_flood_scope(self.mc, self.flood_scope)
        if msg is not None:
            self.log(msg)
            return
        scope = self.flood_scope or ""
        try:
            asyncio.run_coroutine_threadsafe(
                self.mc.commands.set_flood_scope(scope), self._loop
            ).result(timeout=10)
            asyncio.run_coroutine_threadsafe(
                self.mc.commands.set_default_flood_scope(scope), self._loop
            ).result(timeout=10)
            self.log(f"Flood scope ustawiony: {scope} (też jako domyślny w radiu)")
        except Exception as exc:
            self.log(f"Flood scope failed ({scope}): {exc}")

    def _apply_path_hash_mode_thread(self):
        """Zastosuj tryb hash ścieżki w radiu (0/1/2)."""
        # Krok 6 modularizacji: strażnik w brickmesh_radio.py.
        msg = check_radio_connected(self.mc)
        if msg is not None:
            self.log(msg)
            return
        mode = self.path_hash_mode
        try:
            asyncio.run_coroutine_threadsafe(
                self.mc.commands.set_path_hash_mode(mode), self._loop
            ).result(timeout=10)
            self.log(f"Path hash mode: {path_hash_label(mode)}")
            warn = path_hash_warning(mode)
            if warn:
                self.log(warn)
        except Exception as exc:
            self.log(f"Path hash mode failed: {exc}")

    def _toggle_manual_add_thread(self):
        """Przełącz manual_add_contacts w radiu (oczekujący on/off)."""
        # Krok 6 modularizacji: strażnik i przełącznik w brickmesh_radio.py.
        msg = check_radio_connected(self.mc)
        if msg is not None:
            self.log(msg)
            return
        new_val = next_manual_add_value(self.manual_add_contacts)
        try:
            asyncio.run_coroutine_threadsafe(
                self.mc.commands.set_manual_add_contacts(new_val), self._loop
            ).result(timeout=10)
            self.manual_add_contacts = new_val
            if new_val:
                self.log("manual_add_contacts: ON — nowe osoby trafiają na listę oczekujących (Nodes -> Pending Contacts).")
            else:
                self.log("manual_add_contacts: OFF — nowe osoby są dodawane automatycznie.")
        except Exception as exc:
            self.log(f"manual_add_contacts failed: {exc}")

    def _nodes_items(self):
        """Pełna lista wierszy zakładki Nodes (public + węzły + stopka).

        Używana i w draw(), i w handle_action(), żeby indeksy się
        zgadzały (wcześniej handle_action liczył total inaczej niż
        draw i ostatnie pozycje stopki były nieosiągalne).
        Krok 5 modularizacji: lista jest budowana w brickmesh_nodes.py."""
        return nodes_items(self.nodes_list, len(self.pending_contacts))

    def export_my_contact(self):
        """Export local XIAO name and public key to my_contact.txt."""
        # Krok 2 modularizacji: format i strażnik w brickmesh_qr.py.
        # Krok 3c modularizacji: zapis pliku w brickmesh_contacts.py.
        contact = extract_self_contact(self.mc)
        if contact is None:
            self.log("Connect to MeshCore first!")
            return
        nm, pk = contact
        write_my_contact(os.path.join(APP_DIR, "my_contact.txt"), nm, pk)
        self.log(f"Exported to my_contact.txt ({nm})")

    def show_my_qr(self):
        """Generate and display a QR code popup for the local node contact."""
        # Krok 2 modularizacji: format i strażnik w brickmesh_qr.py,
        # macierz QR w brickmesh_qr.build_qr_matrix().
        contact = extract_self_contact(self.mc)
        if contact is None:
            self.log("Connect to MeshCore first!")
            return
        nm, pk = contact
        if not pk:
            self.log("No public key available.")
            return
        try:
            self.qr_popup = {"name": nm, "pk": pk, "matrix": build_qr_matrix(nm, pk)}
        except Exception as exc:
            self.log(f"QR error: {exc}")

    def run_range_ping(self):
        """Send a live MeshCore advert/ping if connected."""
        if self.mc is None:
            self.log("Not connected! Press Connect first.")
            return
        self.log("Sending MeshCore advert/ping...")

        async def _ping():
            await self.mc.commands.send_advert(flood=True)
            self.last_advert_ts = time.monotonic()
            self.rssi_history.append("Flood Advert sent (Public Ch 0)")
            try:
                st = await self.mc.commands.get_stats_packets()
                sp = getattr(st, "payload", {})
                # Krok 5 modularizacji: linia statystyk i przycinanie
                # historii w brickmesh_nodes.py.
                stats_line = format_stats_line(sp)
                if stats_line is not None:
                    self.rssi_history.append(stats_line)
            except Exception:
                pass
            self.rssi_history = trim_rssi_history(self.rssi_history)
            self.log("Flood Advert + stats done.")

        asyncio.run_coroutine_threadsafe(_ping(), self._loop).result(timeout=15)

    def apply_config_action(self, idx):
        """Apply radio/node config action on connected MeshCore."""
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return

        async def _cfg():
            if idx == 0:
                await self.mc.commands.set_name("BrickMesh")
                self.log("Node name set to: BrickMesh")
            elif idx == 1:
                await self.mc.commands.set_radio(869.618, 62.5, 8, 8)
                self.log("Radio set: EU/PL 869.618 MHz (BW62.5 SF8 CR8)")
            elif idx == 2:
                await self.mc.commands.send_advert(flood=True)
                self.last_advert_ts = time.monotonic()
                self.log("Flood Advert broadcast sent!")

        asyncio.run_coroutine_threadsafe(_cfg(), self._loop).result(timeout=15)

    def handle_osk_action(self):
        """Handle A/Enter press inside the on-screen keyboard."""
        handle_osk_action(self)


    def handle_action(self):
        """Handle A / Enter button press."""
        handle_action(self)


    def handle_nav(self, dx, dy):
        """Handle D-pad / arrow navigation."""
        handle_nav(self, dx, dy)


    def handle_events(self):
        """Process keyboard and gamepad/D-pad events."""
        handle_events(self)


    def draw_osk(self, w, h):
        """Draw crisp, readable keycap on-screen keyboard overlay with Shift."""
        draw_osk(self, w, h)


    def draw(self):
        """Render the current tab and status bar."""
        draw(self)


    def run(self):
        """Main event loop."""
        clock = pygame.time.Clock()
        usb_poll_ticks = 0
        nodes_poll_ticks = 0
        while self.running:
            self.handle_events()
            # Wygaszacz: po timeout bezczynności czarny ekran +
            # gaszenie podświetlenia; pętla, USB/BLE i odświeżanie
            # węzłów działają dalej bez zmian.
            screensaver_tick(self)
            usb_poll_ticks += 1
            nodes_poll_ticks += 1
            if usb_poll_ticks >= 45:  # ~1.5s at 30 FPS
                usb_poll_ticks = 0
                if not self.busy:
                    new_ports = detect_serial_ports()
                    if new_ports != self.serial_ports:
                        self.serial_ports = new_ports
                        if not new_ports:
                            # Kabel USB odlaczony: kasuj sesje TYLKO gdy
                            # jest USB. Sesja BLE ma dzialac dalej —
                            # USB to wtedy tylko zasilanie.
                            if should_clear_session_on_usb_loss(
                                self.connection_mode, self._mc_transport
                            ):
                                self.mc = None
                                self.mt = None
                                self._mc_transport = None
                            else:
                                self.log("USB odlaczone — sesja BLE dalej aktywna.")
                        self.log(f"USB: {', '.join(new_ports) or 'Disconnected'}")
            if nodes_poll_ticks >= 900:  # ~30s at 30 FPS
                nodes_poll_ticks = 0
                if self.mc is not None and not self.busy:
                    asyncio.run_coroutine_threadsafe(self._refresh_nodes_async(), self._loop)
            self.draw()
            clock.tick(30)
        if self.mc is not None:
            try:
                asyncio.run_coroutine_threadsafe(self.mc.disconnect(), self._loop).result(timeout=2)
            except Exception:
                pass
        # Wygaszacz: przy wyjściu z aplikacji przywróć podświetlenie.
        try:
            self.screensaver.exit()
        except Exception:
            pass
        pygame.quit()


if __name__ == "__main__":
    BrickMeshApp().run()
