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
    no_ack_advice,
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

try:
    import pygame
except ImportError:
    print("ERROR: pygame is required. Install python3-pygame.")
    sys.exit(1)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
FIRMWARE_DIR = os.path.join(APP_DIR, "firmware")
CATALOG_PATH = os.path.join(APP_DIR, "firmware_catalog.json")
BLE_CONFIG_PATH = os.path.join(APP_DIR, "ble_config.json")
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")

# ROLE_DESCRIPTIONS przeniesione do brickmesh_utils.py (krok 1 modularizacji)
# i importowane na górze pliku, żeby nazwa nadal istniała w tym module.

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
RADIO_PRESETS = [
    ("EU/UK Narrow", 869.618, 62.5, 8, 8),
    ("EU/UK Wide", 869.525, 250.0, 11, 5),
    ("US/CA/AU", 910.525, 62.5, 7, 5),
    ("NZ", 917.375, 250.0, 11, 5),
]
QUICK_MESSAGES = [
    "OK",
    "Range test!",
    "I am here",
    "Copy? (RSSI/SNR)",
    "Heading back",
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


def load_catalog():
    """Load firmware catalog from firmware_catalog.json."""
    if not os.path.exists(CATALOG_PATH):
        return []
    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_catalog(items):
    """Persist firmware catalog to firmware_catalog.json."""
    with open(CATALOG_PATH, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


def load_ble_config():
    """Load saved BLE MAC and PIN from ble_config.json."""
    if not os.path.exists(BLE_CONFIG_PATH):
        return {"address": "", "pin": "123456"}
    with open(BLE_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_ble_config(address, pin="123456"):
    """Save BLE MAC and PIN for automatic reconnection."""
    with open(BLE_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump({"address": address, "pin": pin}, f, indent=2)


CHAT_HISTORY_PATH = os.path.join(APP_DIR, "chat_history.json")
SHORT_TABS_PL = ["Urządzenie", "Czat", "Węzły", "Mapa", "Ustawienia", "Narzędzia", "Konsola", "O aplikacji"]


# haversine_km() przeniesione do brickmesh_utils.py (krok 1 modularizacji)
# i importowane na górze pliku.


def load_settings():
    """Load persisted app settings from settings.json."""
    if not os.path.exists(SETTINGS_PATH):
        return {"protocol": "MeshCore", "preset_idx": 0, "lang": "EN"}
    with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_settings(protocol, preset_idx, lang="EN", self_lat=None, self_lon=None, font_delta=None, flood_scope=None, path_hash_mode=None):
    """Persist app settings to settings.json (preserving manual location & font size if omitted)."""
    cur = load_settings()
    data = {
        "protocol": protocol,
        "preset_idx": preset_idx,
        "lang": lang,
        "self_lat": cur.get("self_lat") if self_lat is None else self_lat,
        "self_lon": cur.get("self_lon") if self_lon is None else self_lon,
        "font_delta": cur.get("font_delta", 0) if font_delta is None else font_delta,
        # Region MeshCore ("#nazwa" albo "") i tryb hash ścieżki (0/1/2)
        # — zachowywane, gdy wołający ich nie poda.
        "flood_scope": cur.get("flood_scope", "") if flood_scope is None else flood_scope,
        "path_hash_mode": cur.get("path_hash_mode", 0) if path_hash_mode is None else int(path_hash_mode),
    }
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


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
        self.ble_pin = "123456"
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
        self._init_mbtiles()
        self.rssi_history = []
        self.last_advert_ts = None
        self.last_rx_ts = None
        self.last_rx_snr = None
        self.preset_idx = _st.get("preset_idx", 0) % len(RADIO_PRESETS)
        self.busy = False
        self.mc = None
        self.mt = None
        self.ble_bridge = None
        self.ble_bridge_on = False
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        if self.serial_ports:
            self.run_in_thread(self.connect_usb_meshcore)
        threading.Thread(target=self.download_map_tile, args=(False, True), daemon=True).start()

        # On-screen keyboard & tab menu state
        self.osk_open = False
        self.osk_shift = False
        self.osk_mode = "msg"
        self.editing_contact = None
        self._bat_pct = None
        self._bat_ts = 0.0
        self.qr_popup = None
        self.osk_row = 0
        self.osk_col = 0
        self.draft_text = ""
        self.menu_open = False
        self.menu_idx = 0
        self.preset_popup = False
        self.status_popup = False
        self.trace_popup = None
        self.contact_menu = None
        self.xiao_status = {"name": "--", "freq": "--", "bw": "--", "sf": "--", "cr": "--", "tx": "--", "key": "--"}
        self.flash_popup = None

        os.makedirs(FIRMWARE_DIR, exist_ok=True)

    def _get_battery_pct(self):
        """Read TrimUI Brick battery percentage from sysfs (cached 10s)."""
        now = time.monotonic()
        if now - self._bat_ts < 10.0:
            return self._bat_pct
        self._bat_ts = now
        try:
            import glob
            for p in glob.glob("/sys/class/power_supply/*/capacity"):
                with open(p, "r", encoding="utf-8") as f:
                    val = int(f.read().strip())
                    self._bat_pct = max(0, min(100, val))
                    return self._bat_pct
        except Exception:
            pass
        return self._bat_pct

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

    def connect_usb_meshcore(self):
        """Connect to MeshCore or Meshtastic over USB serial."""
        if self.mc is not None:
            self.log("Already connected to MeshCore!")
            return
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
                inf = getattr(event, "payload", None) or mc.self_info or {}
                if isinstance(inf, dict) and inf:
                    self.xiao_status = {
                        "name": str(inf.get("name", "Unnamed")),
                        "freq": f"{inf.get('radio_freq', '--')} MHz",
                        "bw": str(inf.get("radio_bw", "--")),
                        "sf": str(inf.get("radio_sf", "--")),
                        "cr": str(inf.get("radio_cr", "--")),
                        "tx": f"{inf.get('tx_power', '--')} dBm",
                        "key": str(inf.get("public_key", "--"))[:16] + "...",
                    }

            try:
                mc.subscribe(EventType.SELF_INFO, _on_self_info)
            except Exception:
                pass

            if port.startswith("usb:"):
                from usb_cdc_serial import UsbMeshCoreConnection

                def _raw(direction, payload):
                    self.log(f"{direction} ({len(payload)}B): {payload[:18].hex()}")
                    if direction == "RX" and len(payload) >= 58 and payload[0] == 0x05:
                        import struct
                        tx = payload[2]
                        freq = struct.unpack_from("<I", payload, 48)[0] / 1000.0
                        bw = struct.unpack_from("<I", payload, 52)[0] / 1000.0
                        sf, cr = payload[56], payload[57]
                        nm = payload[58:].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
                        self.xiao_status = {
                            "name": nm or "Unnamed",
                            "freq": f"{freq:.3f} MHz",
                            "bw": f"{bw}",
                            "sf": f"{sf}",
                            "cr": f"{cr}",
                            "tx": f"{tx} dBm",
                            "key": payload[4:12].hex() + "...",
                        }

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
            info = (getattr(res, "payload", None) if res else None) or mc.self_info or {}
            if isinstance(info, dict) and "radio_freq" in info:
                self.xiao_status = {
                    "name": str(info.get("name", "Unnamed")),
                    "freq": f"{info.get('radio_freq', '--')} MHz",
                    "bw": str(info.get("radio_bw", "--")),
                    "sf": str(info.get("radio_sf", "--")),
                    "cr": str(info.get("radio_cr", "--")),
                    "tx": f"{info.get('tx_power', '--')} dBm",
                    "key": str(info.get("public_key", "--"))[:16] + "...",
                }
                slat = info.get("adv_lat", 0.0)
                slon = info.get("adv_lon", 0.0)
                if self.self_lat is None and slat and slon and abs(float(slat)) > 0.01:
                    self.self_lat, self.self_lon = float(slat), float(slon)
            name = info.get("name", "MeshCore") if isinstance(info, dict) else "MeshCore"
            self.status_line = f"MeshCore USB: {name} ({port})"
            self.log(f"Connected to {name} ({port})")

            def _resolve_sender(prefix):
                for _ent, (nm, tid) in self.node_targets.items():
                    if isinstance(tid, str) and prefix and tid.lower().startswith(prefix.lower()):
                        return nm
                return prefix[:6] if prefix else "Node"

            def _on_rx(event):
                self.last_rx_ts = time.monotonic()
                p = getattr(event, "payload", None) or {}
                txt = p.get("text", str(event)) if isinstance(p, dict) else str(event)
                snr = p.get("SNR") if isinstance(p, dict) else None
                if snr is not None:
                    self.last_rx_snr = snr
                # Dedup (pkt 16): ta sama wiadomość może przyjść przez
                # MESSAGES_WAITING i przez push, a flood ma duplikaty.
                _prefix = p.get("pubkey_prefix", "") if isinstance(p, dict) else ""
                _ts = p.get("timestamp") if isinstance(p, dict) else None
                if self.msg_dedup.is_duplicate(_prefix, _ts, txt):
                    return
                snr_s = f" ({snr:+.1f}dB)" if snr is not None else ""
                if isinstance(p, dict) and (p.get("type") == "PRIV" or "pubkey_prefix" in p):
                    sender = _resolve_sender(p.get("pubkey_prefix", ""))
                    ts_s = time.strftime("%m-%d %H:%M")
                    line = f"[{ts_s}] <{sender}{snr_s}> {txt}"
                    if sender not in self.chat_channels:
                        self.chat_channels.append(sender)
                    self.chat_buffers.setdefault(sender, []).append(line)
                    if not (self.tab_idx == 1 and self.chat_target and self.chat_target[0] == sender):
                        self.unread_dm[sender] = self.unread_dm.get(sender, 0) + 1
                else:
                    ts_s = time.strftime("%m-%d %H:%M")
                    line = f"[{ts_s}{snr_s}] {txt}"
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
                _saved = dict(self.room_passwords.passwords)
                _to_login = []
                for _pk, _pw in _saved.items():
                    for _ent, (_n, _t) in self.node_targets.items():
                        if isinstance(_t, str) and _t.lower() == _pk.lower():
                            _to_login.append((_n, _pk, _pw))
                            break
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

    def scan_ble_devices(self):
        """Scan for nearby MeshCore BLE devices using bleak."""
        try:
            from bleak import BleakScanner
        except ImportError:
            self.log("bleak not installed (pip install bleak).")
            return

        async def _scan():
            self.log("Scanning BLE devices (5s)...")
            devices = await BleakScanner.discover(timeout=5.0)
            self.ble_devices = [
                (d.name or "Unknown", d.address)
                for d in devices
            ]
            if self.ble_devices:
                self.log(f"Found {len(self.ble_devices)} BLE device(s). Select & press A.")
            else:
                self.log("No BLE devices found.")

        asyncio.run(_scan())

    def connect_ble_device(self, name, addr):
        """Connect to a selected BLE MeshCore device."""
        self.log(f"Connecting BLE: {name} ({addr})...")
        try:
            from meshcore import MeshCore
        except ImportError as exc:
            self.log(f"MeshCore ImportError: {exc}")
            return

        save_ble_config(addr, self.ble_pin)
        subprocess.run(["bluetoothctl", "trust", addr], capture_output=True)

        async def _ble_conn():
            mc = await MeshCore.create_ble(addr, pin=self.ble_pin)
            self.mc = mc
            n = mc.self_info.get("name", name) if mc.self_info else name
            self.messages.append(f"[BLE] Connected: {n} ({addr})")
            self.log(f"Connected BLE: {n}")
            await self._refresh_nodes_async()

        asyncio.run_coroutine_threadsafe(_ble_conn(), self._loop).result(timeout=15)

    def _append_chat_line(self, chan, line):
        """Append a line to a specific mIRC channel buffer and global history."""
        if chan not in self.chat_channels:
            self.chat_channels.append(chan)
        buf = self.chat_buffers.setdefault(chan, [])
        buf.append(line)
        if len(buf) > 100:
            self.chat_buffers[chan] = buf[-100:]
        self.messages.append(line)
        self._save_chat_history()

    def send_mesh_message(self, text):
        """Send a MeshCore/Meshtastic message or handle mIRC slash commands."""
        raw = text.strip()
        if not raw:
            return
        chan = self.chat_target[0] if self.chat_target else "#Public"
        if raw.startswith("/"):
            parts = raw.split(" ", 1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""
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
            self._append_chat_line(target_name, f"[{ts_s}] <You> {text}")
            self.log(f"DM delivered -> {target_name}: {text}")
        else:
            self._append_chat_line(
                target_name,
                f"* [{ts_s}] NIE DOSZŁO do {target_name}: {text} — {no_ack_advice()}",
            )
            self.log(f"DM NOT delivered -> {target_name}: {text}")

    def _send_channel_thread(self, text, ts_s):
        """Wyślij wiadomość na kanał 0. Kanały nie mają ACK (pkt 3)."""
        try:
            res = asyncio.run_coroutine_threadsafe(
                self.mc.commands.send_chan_msg(0, text), self._loop
            ).result(timeout=15)
            rtype = getattr(getattr(res, "type", None), "value", getattr(res, "type", ""))
            if rtype in ("command_error", "ERROR"):
                self._append_chat_line("#Public", f"* [{ts_s}] Błąd wysyłki na kanał: {text}")
                self.log(f"Channel send error: {res}")
                return
        except Exception as exc:
            self._append_chat_line("#Public", f"* [{ts_s}] Błąd wysyłki na kanał: {exc}")
            self.log(f"Channel send error: {exc}")
            return
        self._append_chat_line("#Public", f"[{ts_s}] <You> {text} (kanał — bez potwierdzenia)")
        self.log(f"Sent (channel, no ACK): {text}")

    @staticmethod
    def _load_chat_history():
        """Load recent chat messages from chat_history.json."""
        if not os.path.exists(CHAT_HISTORY_PATH):
            return ["[System] Waiting for MeshCore connection..."]
        try:
            with open(CHAT_HISTORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and data:
                return [str(m) for m in data[-100:]]
        except Exception:
            pass
        return ["[System] Waiting for MeshCore connection..."]

    def _save_chat_history(self):
        """Persist recent chat messages to chat_history.json."""
        try:
            with open(CHAT_HISTORY_PATH, "w", encoding="utf-8") as f:
                json.dump(self.messages[-100:], f, ensure_ascii=False)
        except Exception:
            pass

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
            for rel in releases:
                tag = rel.get("tag_name", "")
                for asset in rel.get("assets", []):
                    name = asset.get("name", "")
                    if name.startswith("Xiao_S3_WIO_") and name.endswith("-merged.bin"):
                        role = name.split("-v")[0].replace("Xiao_S3_WIO_", "")
                        if role not in found_by_role:
                            found_by_role[role] = {
                                "name": f"MeshCore {role} ({tag})",
                                "filename": name,
                                "offset": "0x0",
                                "url": asset.get("browser_download_url", ""),
                            }
        except Exception as exc:
            self.log(f"GitHub fetch error: {exc}")
            return

        # Also fetch latest Meshtastic ESP32-S3 zip
        try:
            mt_url = "https://api.github.com/repos/meshtastic/firmware/releases/latest"
            mt_req = urllib.request.Request(mt_url, headers={"User-Agent": "BrickMesh/1.0"})
            with urllib.request.urlopen(mt_req, timeout=10) as resp:
                mt_rel = json.loads(resp.read().decode("utf-8"))
            mt_tag = mt_rel.get("tag_name", "")
            for asset in mt_rel.get("assets", []):
                aname = asset.get("name", "")
                if aname.startswith("firmware-esp32s3-") and aname.endswith(".zip"):
                    found_by_role["meshtastic_xiao_s3"] = {
                        "name": f"Meshtastic XIAO S3 ({mt_tag})",
                        "filename": aname,
                        "offset": "0x0",
                        "url": asset.get("browser_download_url", ""),
                    }
                    break
        except Exception as exc:
            self.log(f"Meshtastic fetch error: {exc}")

        if found_by_role:
            self.catalog = list(found_by_role.values())
            save_catalog(self.catalog)
            self.log(f"Updated {len(self.catalog)} Xiao_S3_WIO firmwares.")
        else:
            self.log("No Xiao_S3_WIO *-merged.bin found.")

    def download_and_flash(self, item):
        """Download firmware .bin over Wi-Fi if needed, then flash via esptool."""
        filename = item["filename"]
        local_path = os.path.join(FIRMWARE_DIR, filename)
        url = item.get("url", "")
        self.flash_popup = {"title": item["name"], "status": "Preparing...", "pct": 0.0, "done": False}

        if not os.path.exists(local_path):
            if not url:
                self.log(f"Missing local file and no URL: {filename}")
                return
            self.log(f"Downloading {filename}...")
            urllib.request.urlretrieve(url, local_path)
            self.log(f"Downloaded {filename}")

        if local_path.endswith(".zip"):
            self.log("Extracting XIAO S3 .bin from zip...")
            extracted_bin = None
            with zipfile.ZipFile(local_path, "r") as zf:
                candidates = [
                    n for n in zf.namelist()
                    if os.path.basename(n).startswith("firmware-")
                    and "seeed-xiao-s3" in n.lower()
                    and n.endswith(".bin")
                ]
                factory = [n for n in candidates if "update" not in n.lower()]
                pick = (factory or candidates or [None])[0]
                if pick:
                    out_name = os.path.basename(pick)
                    extracted_bin = os.path.join(FIRMWARE_DIR, out_name)
                    with zf.open(pick) as src, open(extracted_bin, "wb") as dst:
                        dst.write(src.read())
            if not extracted_bin:
                self.log("No seeed-xiao-s3 .bin found in zip!")
                return
            local_path = extracted_bin
            filename = os.path.basename(extracted_bin)

        ports = detect_serial_ports()
        if not ports:
            self.log("Waiting for XIAO USB (Hold BOOT + RESET)...")
            for _ in range(30):
                time.sleep(0.5)
                ports = detect_serial_ports()
                if ports:
                    break
        if not ports:
            self.log("XIAO not found! Hold BOOT + RESET and retry.")
            return

        port = ports[0]
        offset = item.get("offset", "0x0")
        self.log(f"Flashing {filename} to {port} @ {offset}...")
        if port.startswith("usb:"):
            import io
            import re
            import serial
            import esptool
            from usb_cdc_serial import UsbCdcSerial

            class _ProgressCapture(io.TextIOBase):
                def __init__(self, app_ref, orig):
                    self.app_ref = app_ref
                    self.orig = orig

                def write(self, s):
                    self.orig.write(s)
                    self.orig.flush()
                    if "Connecting..." in s or s == ".":
                        if self.app_ref.flash_popup is not None:
                            self.app_ref.flash_popup["status"] = "Connecting... Hold BOOT + RESET on XIAO!"
                    elif "Erasing" in s:
                        if self.app_ref.flash_popup is not None:
                            self.app_ref.flash_popup["status"] = "Erasing flash (takes ~15s)..."
                    m = re.search(r"(\d+\.\d+)%", s)
                    if m:
                        pct = float(m.group(1))
                        self.app_ref.status_line = f"Flashing {filename}: {pct:.1f}%"
                        if self.app_ref.flash_popup is not None:
                            self.app_ref.flash_popup["pct"] = pct
                            self.app_ref.flash_popup["status"] = f"Writing flash... {pct:.1f}%"
                    return len(s)

                def flush(self):
                    self.orig.flush()

            orig_serial = serial.Serial
            orig_for_url = serial.serial_for_url
            orig_stdout = sys.stdout
            serial.Serial = lambda *a, **kw: UsbCdcSerial()
            serial.serial_for_url = lambda *a, **kw: UsbCdcSerial()
            sys.stdout = _ProgressCapture(self, orig_stdout)
            try:
                flash_args = [
                    "--chip",
                    "esp32s3",
                    "--port",
                    port,
                    "--baud",
                    "460800",
                    "--before",
                    "no-reset",
                    "write-flash",
                ]
                if "meshtastic" in item["name"].lower():
                    flash_args.append("--erase-all")
                flash_args.extend([offset, local_path])
                esptool.main(flash_args)
                self.log(f"Flash OK: {item['name']} (100%)")
                if self.flash_popup is not None:
                    self.flash_popup.update({"pct": 100.0, "status": "Flash OK! Press [A] to close.", "done": True})
            except SystemExit as exc:
                if exc.code == 0:
                    self.log(f"Flash OK: {item['name']} (100%)")
                    if self.flash_popup is not None:
                        self.flash_popup.update({"pct": 100.0, "status": "Flash OK! Press [A] to close.", "done": True})
                else:
                    self.log("Flash failed! Hold BOOT + Reset and retry.")
                    if self.flash_popup is not None:
                        self.flash_popup.update({"status": "Flash failed! Press [A] to close.", "done": True})
            finally:
                sys.stdout = orig_stdout
                serial.Serial = orig_serial
                serial.serial_for_url = orig_for_url
            return

        cmd = [
            sys.executable,
            "-m",
            "esptool",
            "--chip",
            "esp32s3",
            "--port",
            port,
            "--baud",
            "460800",
            "write_flash",
            offset,
            local_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0:
            self.log(f"Flash OK: {item['name']}")
        else:
            self.log("Flash failed! Hold BOOT + Reset and retry.")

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

    def update_from_github(self):
        """Download latest BrickMesh app files from github.com/kawaczek/BrickMesh."""
        base = "https://raw.githubusercontent.com/kawaczek/BrickMesh/main"
        files = ["brickmesh.py", "usb_cdc_serial.py", "ble_nus_bridge.py", "brickmesh_utils.py", "brickmesh_delivery.py", "brickmesh_rooms.py", "brickmesh_meshcore_settings.py", "PATCH-meshcore-2.3.22-login-nul.patch", "PATCH-meshcore-2.3.22-login-nul.md", "launch.sh", "config.json", "firmware_catalog.json", "README.md"]
        self.flash_popup = {"title": "Update BrickMesh (GitHub)", "pct": 5, "status": "Connecting to GitHub...", "done": False}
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
            self.log("Updated BrickMesh from GitHub! Restart app.")
        except Exception as exc:
            self.flash_popup.update({"status": f"Update failed: {str(exc)[:38]}", "done": True})
            self.log(f"GitHub update error: {exc}")

    def toggle_ble_bridge(self):
        """Toggle BlueZ BLE NUS peripheral bridge (Android MeshCore <-> XIAO USB)."""
        if self.ble_bridge_on:
            if self.ble_bridge is not None:
                self.ble_bridge.stop()
                self.ble_bridge = None
            self.ble_bridge_on = False
            self.log("BLE Bridge stopped. Reconnecting USB...")
            time.sleep(0.3)
            self.connect_usb_meshcore()
            return
        if self.mc is not None:
            try:
                asyncio.run_coroutine_threadsafe(self.mc.disconnect(), self._loop).result(timeout=3)
            except Exception:
                pass
            self.mc = None
        self.mt = None
        time.sleep(0.4)
        from ble_nus_bridge import BleNusBridge
        b = BleNusBridge(log_cb=self.log, local_name="MeshCore-Brick")
        if b.start(open_usb=True):
            self.ble_bridge = b
            self.ble_bridge_on = True
            self.status_line = "BLE Bridge ON: MeshCore-Brick"
            self.log("BLE Bridge ON! Pair Android MeshCore -> MeshCore-Brick")
        else:
            self.ble_bridge_on = False
            self.log("BLE Bridge failed to start.")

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
                rows = []
                for k, v in contacts.items():
                    if isinstance(v, dict):
                        nm = v.get("adv_name", k[:8])
                        ctype_i = int(v.get("type", 1) or 1)
                        dname = self._format_node_name(nm, ctype_i)
                        ts = v.get("last_advert") or v.get("lastmod") or 0
                        seen = self._format_last_seen(ts)
                        plen = v.get("out_path_len", -1)
                        hop_s = f" {plen}h" if isinstance(plen, int) and 0 <= plen < 64 else ""
                        entry = f"{dname} ({k[:6]}){hop_s} - {seen}"
                        rows.append((0 if ctype_i == 3 else (1 if ctype_i == 2 else 2), -ts, entry, dname, k))
                rows.sort(key=lambda r: (r[0], r[1], r[2].lower()))
                self.nodes_list = [r[2] for r in rows]
                for _, _, entry, dname, k in rows:
                    self.node_targets[entry] = (dname, k)
                # Typ i trasa per klucz publiczny (pkt 13, 18): potrzebne
                # do ostrzeżeń przed DM-em i do wyboru timeoutu ACK.
                self.contact_types = {}
                self.contact_paths = {}
                for k, v in contacts.items():
                    if isinstance(v, dict):
                        try:
                            self.contact_types[str(k).lower()] = int(v.get("type", 1) or 1)
                        except Exception:
                            self.contact_types[str(k).lower()] = 1
                        try:
                            self.contact_paths[str(k).lower()] = int(v.get("out_path_len", -1))
                        except Exception:
                            self.contact_paths[str(k).lower()] = -1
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
        if self.mt is not None and getattr(self.mt, "nodes", None):
            rows = []
            for nid, n in self.mt.nodes.items():
                nm = n.get("user", {}).get("longName", str(nid))
                short = n.get("user", {}).get("shortName", "?")
                ts = n.get("lastHeard") or 0
                seen = self._format_last_seen(ts)
                entry = f"{nm} ({short}) - {seen}"
                rows.append((ts, entry, nm, nid))
            rows.sort(key=lambda r: r[0], reverse=True)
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

    @staticmethod
    def _open_sqlite(path):
        """Open SQLite DB using stdlib sqlite3 or apsw from lib/."""
        try:
            import sqlite3
            return sqlite3.connect(path), True
        except ImportError:
            import apsw
            return apsw.Connection(path), False

    def _init_mbtiles(self):
        """Initialize single-file offline.mbtiles SQLite cache if sqlite3 or apsw is available."""
        try:
            con, is_std = self._open_sqlite(self.mbtiles_path)
        except ImportError:
            self.mbtiles_ok = False
            return
        try:
            con.execute(
                "CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT)"
            )
            con.execute(
                "CREATE TABLE IF NOT EXISTS tiles ("
                "zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB, "
                "PRIMARY KEY (zoom_level, tile_column, tile_row))"
            )
            if is_std:
                con.commit()
            con.close()
            self.mbtiles_ok = True
        except Exception as exc:
            self.mbtiles_ok = False
            self.log(f"MBTiles init error: {exc}")

    def _mbtiles_files(self):
        """Return all .mbtiles files in tiles_dir (external packs first, then offline.mbtiles)."""
        files = []
        try:
            for fn in sorted(os.listdir(self.tiles_dir)):
                if fn.lower().endswith(".mbtiles"):
                    p = os.path.join(self.tiles_dir, fn)
                    if p != self.mbtiles_path:
                        files.append(p)
        except Exception:
            pass
        if os.path.exists(self.mbtiles_path):
            files.append(self.mbtiles_path)
        return files

    def _read_tile_bytes(self, z, xt, yt):
        """Read tile bytes from .mbtiles (sqlite3/apsw), .zip packs, or PNG fallback."""
        if getattr(self, "mbtiles_ok", False):
            tms_y = (2 ** z - 1) - yt
            for db_path in self._mbtiles_files():
                try:
                    con, _ = self._open_sqlite(db_path)
                    row = con.execute(
                        "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                        (z, xt, tms_y),
                    ).fetchone()
                    if row is None:
                        row = con.execute(
                            "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                            (z, xt, yt),
                        ).fetchone()
                    con.close()
                    if row and row[0]:
                        return bytes(row[0])
                except Exception:
                    pass
        try:
            for fn in sorted(os.listdir(self.tiles_dir)):
                if fn.lower().endswith(".zip"):
                    zp = os.path.join(self.tiles_dir, fn)
                    with zipfile.ZipFile(zp, "r") as zf:
                        for key in (f"{z}/{xt}/{yt}.png", f"{z}_{xt}_{yt}.png"):
                            if key in zf.namelist():
                                return zf.read(key)
        except Exception:
            pass
        png_path = os.path.join(self.tiles_dir, f"{z}_{xt}_{yt}.png")
        if os.path.exists(png_path):
            try:
                with open(png_path, "rb") as f:
                    return f.read()
            except Exception:
                pass
        return None

    def _store_tile_bytes(self, z, xt, yt, data):
        """Save tile bytes into offline.mbtiles if sqlite3/apsw exists, else PNG in tiles/."""
        if getattr(self, "mbtiles_ok", False):
            tms_y = (2 ** z - 1) - yt
            try:
                con, is_std = self._open_sqlite(self.mbtiles_path)
                con.execute(
                    "INSERT OR REPLACE INTO tiles (zoom_level, tile_column, tile_row, tile_data) VALUES (?, ?, ?, ?)",
                    (z, xt, tms_y, data),
                )
                if is_std:
                    con.commit()
                con.close()
                return
            except Exception:
                pass
        png_path = os.path.join(self.tiles_dir, f"{z}_{xt}_{yt}.png")
        try:
            with open(png_path, "wb") as f:
                f.write(data)
        except Exception:
            pass

    def _get_or_fetch_tile(self, z, xt, yt, cache_only=False):
        """Return tile bytes from .mbtiles/PNG cache, or fetch from OSM and store."""
        data = self._read_tile_bytes(z, xt, yt)
        if data is not None:
            return data, False
        if cache_only:
            return None, False
        n = 2 ** z
        if xt < 0 or yt < 0 or xt >= n or yt >= n:
            return None, False
        url = f"https://tile.openstreetmap.org/{z}/{xt}/{yt}.png"
        req = urllib.request.Request(url, headers={"User-Agent": "BrickMesh/1.0"})
        with urllib.request.urlopen(req, timeout=2.5) as r:
            data = r.read()
        self._store_tile_bytes(z, xt, yt, data)
        return data, True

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
        """Inner map tile loader and zoom pyramid pre-cacher."""
        net_ok = not cache_only

        def _render_current():
            nonlocal net_ok
            z = self.map_zoom
            n = 2 ** z
            xf = (self.map_lon + 180.0) / 360.0 * n
            yf = (1.0 - math.asinh(math.tan(math.radians(self.map_lat))) / math.pi) / 2.0 * n
            cx_t, cy_t = int(xf), int(yf)
            grid = pygame.Surface((768, 768))
            grid.fill(BG_COLOR)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    try:
                        data, fetched = self._get_or_fetch_tile(z, cx_t + dx, cy_t + dy, cache_only=not net_ok)
                        if data:
                            tile_img = pygame.image.load(io.BytesIO(data))
                            grid.blit(tile_img, ((dx + 1) * 256, (dy + 1) * 256))
                        if fetched:
                            time.sleep(0.05)
                    except Exception:
                        net_ok = False
            self.map_origin_px = ((cx_t - 1) * 256, (cy_t - 1) * 256)
            self.map_surf = grid

        _render_current()
        if not precache_zooms or not net_ok:
            return

        pyramid = [
            (8, 2), (9, 2), (10, 2), (11, 2),
            (12, 2), (13, 2), (14, 2),
            (15, 1), (16, 1), (17, 1), (18, 1), (19, 1),
        ]
        added = 0
        for z, rad in pyramid:
            if not net_ok:
                break
            n = 2 ** z
            xf = (self.map_lon + 180.0) / 360.0 * n
            yf = (1.0 - math.asinh(math.tan(math.radians(self.map_lat))) / math.pi) / 2.0 * n
            cx_t, cy_t = int(xf), int(yf)
            self.log(f"MBTiles pre-cache z={z} ({(rad * 2 + 1) ** 2} tiles)...")
            for dx in range(-rad, rad + 1):
                for dy in range(-rad, rad + 1):
                    if not net_ok:
                        break
                    try:
                        _, fetched = self._get_or_fetch_tile(z, cx_t + dx, cy_t + dy, cache_only=not net_ok)
                        if fetched:
                            added += 1
                            time.sleep(0.06)
                    except Exception:
                        net_ok = False
        _render_current()
        self.log(f"Map ready (+{added} new tiles, z=8..19, {len(self.node_coords)} nodes)")

    def set_manual_location(self, lat, lon):
        """Save manually pointed map center as My Location (and update XIAO if connected)."""
        self.self_lat = float(lat)
        self.self_lon = float(lon)
        save_settings(self.protocol, self.preset_idx, self.lang, self.self_lat, self.self_lon)
        self.log(f"Saved My Pos: {self.self_lat:.5f}, {self.self_lon:.5f}")
        if self.mc is not None and hasattr(self.mc.commands, "set_coords"):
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
            def _fmt_path(hex_p, hlen):
                if not hex_p:
                    return "Direct (0 hops)"
                step = max(2, int(hlen or 1) * 2)
                hops = [hex_p[i : i + step] for i in range(0, len(hex_p), step)]
                names = []
                for h in hops:
                    found = h
                    for _e, (nm, tid) in self.node_targets.items():
                        if isinstance(tid, str) and tid.lower().startswith(h.lower()):
                            found = f"{nm}({h})"
                            break
                    names.append(found)
                return " -> ".join(names)

            out_s = _fmt_path(pl.get("out_path", ""), pl.get("out_path_hash_len", 1))
            in_s = _fmt_path(pl.get("in_path", ""), pl.get("in_path_hash_len", 1))
            self.trace_popup = [
                f"Traceroute: {target_name}",
                f"OUT ({pl.get('out_path_len', 0)}h): {out_s}",
                f"IN  ({pl.get('in_path_len', 0)}h): {in_s}",
            ]
            self.rssi_history.append(f"Trace {target_name}: {out_s}")
            self.log(f"Trace OK: {out_s}")

        asyncio.run_coroutine_threadsafe(_trace(), self._loop).result(timeout=16)

    def import_contacts_file(self):
        """Import contacts from contacts_import.txt (Name,hex_key per line)."""
        imp_path = os.path.join(APP_DIR, "contacts_import.txt")
        if not os.path.exists(imp_path):
            with open(imp_path, "w", encoding="utf-8") as f:
                f.write("# Format: Name,64char_hex_public_key\n")
            self.log("Created empty contacts_import.txt")
            return
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        added = 0
        with open(imp_path, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f if ln.strip() and not ln.strip().startswith("#")]

        async def _imp():
            nonlocal added
            for ln in lines:
                parts = [p.strip() for p in ln.replace(";", ",").split(",")]
                if len(parts) >= 2 and len(parts[1]) >= 64:
                    nm, pk = parts[0][:31], parts[1][:64].lower()
                    ctype = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
                    c = {
                        "public_key": pk,
                        "type": ctype,
                        "flags": 0,
                        "out_path_len": 255,
                        "out_path_hash_mode": 0,
                        "out_path": "",
                        "adv_name": nm,
                        "last_advert": 0,
                        "adv_lat": 0.0,
                        "adv_lon": 0.0,
                    }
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
        if self.mc is None:
            self.log("Connect to MeshCore first!")
            return
        key = str(pubkey or "").lower()
        contact = self.pending_contacts.get(key)
        if contact is None:
            self.log(f"Pending contact not found: {key[:6]}")
            return
        nm = contact.get("adv_name", key[:8]) if isinstance(contact, dict) else key[:8]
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
        key = str(pubkey or "").lower()
        contact = self.pending_contacts.get(key)
        nm = contact.get("adv_name", key[:8]) if isinstance(contact, dict) else key[:8]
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
        if self.mc is None:
            self.log("Connect to XIAO first.")
            return
        scope = self.flood_scope or ""
        if not scope:
            self.log("Brak regionu — nic do ustawienia (puste pole).")
            return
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
        if self.mc is None:
            self.log("Connect to XIAO first.")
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
        if self.mc is None:
            self.log("Connect to XIAO first.")
            return
        new_val = not bool(self.manual_add_contacts) if self.manual_add_contacts is not None else True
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
        draw i ostatnie pozycje stopki były nieosiągalne)."""
        return (
            ["Channel 0: Public"]
            + list(self.nodes_list)
            + [
                "Refresh Nodes",
                "Import Contacts (contacts_import.txt)",
                "Add Contact (OSK)",
                "Export My Contact (my_contact.txt)",
                "Show My QR Code",
                f"Pending Contacts ({len(self.pending_contacts)})",
            ]
        )

    def export_my_contact(self):
        """Export local XIAO name and public key to my_contact.txt."""
        if self.mc is None or not isinstance(getattr(self.mc, "self_info", None), dict):
            self.log("Connect to MeshCore first!")
            return
        info = self.mc.self_info
        nm = info.get("name", "BrickMesh")
        pk = info.get("public_key", "")
        out_path = os.path.join(APP_DIR, "my_contact.txt")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(f"{nm},{pk}\n")
        self.log(f"Exported to my_contact.txt ({nm})")

    def show_my_qr(self):
        """Generate and display a QR code popup for the local node contact."""
        if self.mc is None or not isinstance(getattr(self.mc, "self_info", None), dict):
            self.log("Connect to MeshCore first!")
            return
        info = self.mc.self_info
        nm = info.get("name", "BrickMesh")
        pk = info.get("public_key", "")
        if not pk:
            self.log("No public key available.")
            return
        try:
            import qrcode
            qr = qrcode.QRCode(version=None, border=2, box_size=1)
            qr.add_data(f"{nm},{pk}")
            qr.make(fit=True)
            self.qr_popup = {"name": nm, "pk": pk, "matrix": qr.get_matrix()}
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
                if isinstance(sp, dict) and sp:
                    self.rssi_history.append(f"Stats: RX={sp.get('recv', '?')} TX={sp.get('sent', '?')}")
            except Exception:
                pass
            if len(self.rssi_history) > 10:
                self.rssi_history = self.rssi_history[-10:]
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
        rows = OSK_ROWS_UPPER if self.osk_shift else OSK_ROWS_LOWER
        key = rows[self.osk_row][self.osk_col]
        if key in ("SHIFT", "shift"):
            self.osk_shift = not self.osk_shift
            return
        if key == "SPACE":
            self.draft_text += " "
        elif key == "DEL":
            self.draft_text = self.draft_text[:-1]
        elif key == "SEND":
            if self.osk_mode == "msg":
                self.send_mesh_message(self.draft_text)
            elif self.osk_mode == "name":
                name_val = self.draft_text.strip()
                if name_val and self.mc is not None:
                    asyncio.run_coroutine_threadsafe(
                        self.mc.commands.set_name(name_val), self._loop
                    )
                    self.log(f"Node name set: {name_val}")
            elif self.osk_mode == "room_pw":
                if self.chat_target is not None:
                    self.run_in_thread(
                        self.login_room, self.chat_target[0], self.chat_target[1], self.draft_text.strip()
                    )
            elif self.osk_mode == "flood_scope":
                norm = normalize_flood_scope(self.draft_text)
                if norm is None:
                    self.log("Region: za długa nazwa (max 30 znaków) albo spacje — spróbuj np. gorzow")
                else:
                    self.flood_scope = norm
                    save_settings(
                        self.protocol, self.preset_idx, self.lang,
                        flood_scope=norm, path_hash_mode=self.path_hash_mode,
                    )
                    self.log(flood_scope_explanation(norm))
                    if norm and self.mc is not None:
                        self.run_in_thread(self._apply_flood_scope_thread)
            elif self.osk_mode == "radio":
                try:
                    parts = [float(x.strip()) for x in self.draft_text.split(",")]
                    if len(parts) == 4 and self.mc is not None:
                        asyncio.run_coroutine_threadsafe(
                            self.mc.commands.set_radio(parts[0], parts[1], int(parts[2]), int(parts[3])),
                            self._loop,
                        )
                        self.log(f"Radio set: {parts[0]} MHz")
                except Exception as exc:
                    self.log(f"Invalid radio format: {exc}")
            elif self.osk_mode == "add_contact":
                parts = [p.strip() for p in self.draft_text.replace(";", ",").split(",")]
                if len(parts) >= 2 and len(parts[1]) >= 64 and self.mc is not None:
                    nm, pk = parts[0][:31], parts[1][:64].lower()
                    ctype = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
                    c = {
                        "public_key": pk,
                        "type": ctype,
                        "flags": 0,
                        "out_path_len": 255,
                        "out_path_hash_mode": 0,
                        "out_path": "",
                        "adv_name": nm,
                        "last_advert": 0,
                        "adv_lat": 0.0,
                        "adv_lon": 0.0,
                    }
                    def _add():
                        asyncio.run_coroutine_threadsafe(
                            self.mc.commands.add_contact(c), self._loop
                        ).result(timeout=10)
                        self.log(f"Added contact: {nm}")
                        self.refresh_nodes()
                    self.run_in_thread(_add)
                else:
                    self.log("Format: Name,64hex[,type]")
            elif self.osk_mode == "edit_contact":
                if self.editing_contact is not None and self.mc is not None:
                    old_nm, pk = self.editing_contact
                    new_nm = self.draft_text.strip()
                    if not new_nm or new_nm.upper() == "DELETE":
                        def _del():
                            asyncio.run_coroutine_threadsafe(
                                self.mc.commands.remove_contact(pk), self._loop
                            ).result(timeout=10)
                            self.log(f"Deleted contact: {old_nm}")
                            self.refresh_nodes()
                        self.run_in_thread(_del)
                    else:
                        c = {
                            "public_key": pk,
                            "type": 1,
                            "flags": 0,
                            "out_path_len": 255,
                            "out_path_hash_mode": 0,
                            "out_path": "",
                            "adv_name": new_nm[:31],
                            "last_advert": 0,
                            "adv_lat": 0.0,
                            "adv_lon": 0.0,
                        }
                        def _upd():
                            asyncio.run_coroutine_threadsafe(
                                self.mc.commands.add_contact(c), self._loop
                            ).result(timeout=10)
                            self.log(f"Renamed contact: {old_nm} -> {new_nm[:31]}")
                            self.refresh_nodes()
                        self.run_in_thread(_upd)
                    self.editing_contact = None
            self.draft_text = ""
            self.osk_open = False
        elif key == "CLOSE":
            self.osk_open = False
        else:
            self.draft_text += key

    def handle_action(self):
        """Handle A / Enter button press."""
        if self.trace_popup is not None:
            self.trace_popup = None
            return
        if self.contact_menu is not None:
            cm = self.contact_menu
            self.contact_menu = None
            act = cm["idx"] % 6
            nm, tid = cm["name"], cm["id"]
            if act == 0:  # Open Chat / DM
                self.chat_target = (nm, tid)
                if nm not in self.chat_channels:
                    self.chat_channels.append(nm)
                self.unread_dm.pop(nm, None)
                self.tab_idx = 1
                self.focus = "content"
                self.selected_idx = 0
                # Podpowiedź w czacie przy otwarciu (pkt 4, 9, 18):
                # pokój wymaga logowania, repeater/czujnik to nie czat,
                # a DM wymaga wzajemnego dodania do znajomych.
                _ctype = self.contact_types.get(str(tid).lower(), 1)
                _ts = time.strftime("%m-%d %H:%M")
                if _ctype == 3:
                    _warn = room_post_precheck(self.room_logins, tid, nm)
                    if _warn:
                        self._append_chat_line(nm, f"* [{_ts}] {_warn}")
                    else:
                        _plen = self.contact_paths.get(str(tid).lower(), -1)
                        self._append_chat_line(
                            nm,
                            f"* [{_ts}] Pokój {nm} — zalogowany, możesz pisać "
                            f"(trasa: {describe_path_len(_plen)}).",
                        )
                elif _ctype in (2, 4):
                    self._append_chat_line(
                        nm,
                        f"* [{_ts}] {nm} to {contact_type_label(_ctype)} — to nie jest czat. "
                        "Użyj logowania/admina/CLI albo telemetrii.",
                    )
                else:
                    _in = str(tid).lower() in self.contact_types
                    _plen = self.contact_paths.get(str(tid).lower(), -1)
                    for _w in dm_precheck(_ctype, nm, _in, _plen):
                        self._append_chat_line(nm, f"* [{_ts}] {_w}")
            elif act == 1:  # Traceroute
                self.run_in_thread(self.run_traceroute, nm, tid)
            elif act == 2:  # Show on Map
                if nm in self.node_coords:
                    self.map_lat, self.map_lon = self.node_coords[nm]
                    self.tab_idx = 3
                    self.run_in_thread(self.download_map_tile, False)
                else:
                    self.log(f"No GPS coords for {nm}")
            elif act == 3:  # Login to Room
                self.chat_target = (nm, tid)
                self.osk_mode = "room_pw"
                self.draft_text = ""
                self.osk_open = True
            elif act == 4:  # Reset Path
                if self.mc is not None:
                    asyncio.run_coroutine_threadsafe(self.mc.commands.reset_path(tid), self._loop)
                    self.log(f"Path reset: {nm}")
            return
        if self.flash_popup is not None:
            if self.flash_popup.get("done"):
                self.flash_popup = None
            return
        if self.status_popup:
            self.status_popup = False
            return
        if self.preset_popup:
            p = RADIO_PRESETS[self.preset_idx]
            if self.mc is not None:
                async def _apply_p():
                    await self.mc.commands.set_radio(p[1], p[2], p[3], p[4])
                    await self.mc.commands.set_tx_power(22)
                asyncio.run_coroutine_threadsafe(_apply_p(), self._loop)
            self.log(f"Preset: {p[0]} ({p[1]} MHz, 22dBm)")
            save_settings(self.protocol, self.preset_idx, self.lang)
            self.preset_popup = False
            return
        if self.menu_open:
            self.tab_idx = self.menu_idx % len(TABS)
            self.selected_idx = 0
            self.menu_open = False
            self.focus = "content"
            return
        if self.osk_open:
            self.handle_osk_action()
            return

        if self.tab_idx == 0:  # Device & Link
            total = 7 + len(self.ble_devices)
            sel = self.selected_idx % total
            if sel == 0:
                self.run_in_thread(self.connect_usb_meshcore)
            elif sel == 1:
                self.run_in_thread(self.scan_ble_devices)
            elif sel == 2:
                def _disc():
                    if self.mc is not None:
                        try:
                            asyncio.run_coroutine_threadsafe(self.mc.disconnect(), self._loop).result(timeout=3)
                        except Exception:
                            pass
                        self.mc = None
                    self.mt = None
                    self.log("Disconnected.")
                self.run_in_thread(_disc)
            elif sel == 3:
                self.run_in_thread(self.toggle_ble_bridge)
            elif sel == 4:
                self.status_popup = True
                if self.mc is not None:
                    def _read_info():
                        async def _do():
                            try:
                                await asyncio.wait_for(self.mc.commands.send_appstart(), timeout=3.0)
                            except Exception:
                                pass
                        asyncio.run_coroutine_threadsafe(_do(), self._loop).result(timeout=6)
                    self.run_in_thread(_read_info)
            elif sel == 5:
                self.run_in_thread(self.apply_config_action, 2)
            elif sel == 6:
                if self.protocol == "Meshtastic":
                    if self.mt is None:
                        self.log("Connect to Meshtastic first.")
                    else:
                        self.run_in_thread(lambda: (self.mt.localNode.reboot(), self.log("Rebooting XIAO...")))
                elif self.mc is None:
                    self.log("Connect to XIAO first.")
                else:
                    def _reboot():
                        async def _do_reb():
                            try:
                                await self.mc.commands.reboot()
                            except Exception:
                                pass
                            try:
                                await self.mc.disconnect()
                            except Exception:
                                pass
                        asyncio.run_coroutine_threadsafe(_do_reb(), self._loop).result(timeout=5)
                        self.mc = None
                        self.log("Rebooting XIAO...")
                    self.run_in_thread(_reboot)
            else:
                name, addr = self.ble_devices[sel - 7]
                self.run_in_thread(self.connect_ble_device, name, addr)
        elif self.tab_idx == 1:  # Mesh Chat (or Right Nicklist)
            if self.focus == "nicklist":
                n_items = ["Status", "#Public (Ch 0)"] + self.nodes_list + [f"@{self.xiao_status['name']} (You)"]
                nsel = self.nick_idx % len(n_items)
                if nsel == 0:
                    self.status_view = True
                    self.chat_target = None
                    self.log("Viewing Status window")
                elif nsel == 1:
                    self.status_view = False
                    self.chat_target = None
                    self.unread_dm.pop("#Public", None)
                    self.log("Target: #Public (Ch 0)")
                elif nsel == len(n_items) - 1:
                    self.status_popup = True
                    return
                else:
                    self.status_view = False
                    entry = self.nodes_list[nsel - 2]
                    self.chat_target = self.node_targets.get(entry, (entry, entry))
                    nm = self.chat_target[0]
                    if nm not in self.chat_channels:
                        self.chat_channels.append(nm)
                    self.unread_dm.pop(nm, None)
                    self.log(f"Target: {nm}")
                self.focus = "content"
                self.selected_idx = 0
                return
            self.osk_mode = "msg"
            self.osk_open = True
            self.osk_row = 0
            self.osk_col = 0
        elif self.tab_idx == 2:  # Nodes & Contacts
            if self.pending_view:
                # W widoku oczekujących [A] akceptuje zaznaczony kontakt.
                lst = pending_contacts_list(self.pending_contacts)
                if lst:
                    c = lst[self.pending_idx % len(lst)]
                    self.run_in_thread(self.accept_pending_contact, c["pubkey"])
                else:
                    self.log("Brak oczekujących kontaktów.")
                return
            items = self._nodes_items()
            total = len(items)
            sel = self.selected_idx % total
            if sel == 0:
                self.chat_target = None
                self.tab_idx = 1
                self.selected_idx = 0
                self.log("Target: Channel 0 (Public)")
            elif sel <= len(self.nodes_list):
                entry = self.nodes_list[sel - 1]
                self.chat_target = self.node_targets.get(entry, (entry, entry))
                nm = self.chat_target[0]
                if nm not in self.chat_channels:
                    self.chat_channels.append(nm)
                self.unread_dm.pop(nm, None)
                self.tab_idx = 1
                self.selected_idx = 0
                self.log(f"DM target: {nm}")
            elif sel == len(self.nodes_list) + 1:
                self.run_in_thread(self.refresh_nodes)
            elif sel == len(self.nodes_list) + 2:
                self.run_in_thread(self.import_contacts_file)
            elif sel == len(self.nodes_list) + 3:
                self.osk_mode = "add_contact"
                self.draft_text = ""
                self.osk_open = True
                self.osk_row = 0
                self.osk_col = 0
                self.log("Enter: Name,64hex[,type]")
            elif sel == len(self.nodes_list) + 4:
                self.run_in_thread(self.export_my_contact)
            elif sel == len(self.nodes_list) + 5:
                self.show_my_qr()
            else:
                # Ostatnia pozycja stopki: lista oczekujących.
                self.pending_view = True
                self.pending_idx = 0
                self.log(f"Oczekujący: {len(self.pending_contacts)} — [A] zaakceptuj, [X] odrzuć, [B] wróć")
        elif self.tab_idx == 3:  # Offline Map
            self.run_in_thread(self.download_map_tile)
        elif self.tab_idx == 4:  # Radio & Settings
            if self.protocol == "Meshtastic":
                sel = self.selected_idx % 7
                if sel == 0:
                    if self.mt is None:
                        self.log("Connect to Meshtastic first.")
                    else:
                        def _set_reg():
                            self.mt.localNode.localConfig.lora.region = 3
                            self.mt.localNode.writeConfig("lora")
                            self.log("Meshtastic Region set: EU_868")
                        self.run_in_thread(_set_reg)
                elif sel == 1:
                    if self.mt is None:
                        self.log("Connect to Meshtastic first.")
                    else:
                        def _set_mod():
                            self.mt.localNode.localConfig.lora.modem_preset = 0
                            self.mt.localNode.writeConfig("lora")
                            self.log("Meshtastic Modem set: LONG_FAST")
                        self.run_in_thread(_set_mod)
                elif sel == 2:
                    self.protocol = "MeshCore"
                    self.selected_idx = 0
                    save_settings(self.protocol, self.preset_idx, self.lang)
                    self.log("Switched to MeshCore")
                elif sel == 3:
                    self.lang = "PL" if self.lang == "EN" else "EN"
                    save_settings(self.protocol, self.preset_idx, self.lang)
                    self.log(f"Language: {self.lang}")
                elif sel == 4:
                    self.cycle_font_size(2)
                elif sel == 5:
                    self.run_in_thread(self.install_dependencies_wifi)
                else:
                    self.run_in_thread(self.update_from_github)
            else:
                sel = self.selected_idx % 12
                if sel == 0:
                    self.osk_mode = "name"
                    self.draft_text = "BrickMesh"
                    self.osk_open = True
                elif sel == 1:
                    self.preset_popup = True
                elif sel == 2:
                    self.osk_mode = "radio"
                    p = RADIO_PRESETS[self.preset_idx]
                    self.draft_text = f"{p[1]},{p[2]},{p[3]},{p[4]}"
                    self.osk_open = True
                elif sel == 3:
                    if self.mc is None:
                        self.log("Connect to XIAO first.")
                    else:
                        p = RADIO_PRESETS[self.preset_idx]
                        asyncio.run_coroutine_threadsafe(
                            self.mc.commands.set_radio(p[1], p[2], p[3], p[4]), self._loop
                        )
                        self.log(f"Saved to XIAO: {p[0]} ({p[1]} MHz)")
                elif sel == 4:
                    self.protocol = "Meshtastic"
                    self.selected_idx = 0
                    save_settings(self.protocol, self.preset_idx, self.lang)
                    self.serial_ports = detect_serial_ports()
                    self.log(f"Protocol: {self.protocol} | Ports: {', '.join(self.serial_ports) or 'none'}")
                elif sel == 5:
                    self.lang = "PL" if self.lang == "EN" else "EN"
                    save_settings(self.protocol, self.preset_idx, self.lang)
                    self.log(f"Language: {self.lang}")
                elif sel == 6:
                    self.cycle_font_size(2)
                elif sel == 7:
                    self.run_in_thread(self.install_dependencies_wifi)
                elif sel == 8:
                    self.run_in_thread(self.update_from_github)
                elif sel == 9:
                    # Region MeshCore (flood scope): OSK, puste = brak.
                    self.osk_mode = "flood_scope"
                    self.draft_text = (self.flood_scope or "").lstrip("#")
                    self.osk_open = True
                    self.osk_row = 0
                    self.osk_col = 0
                    self.log("Region (puste = brak): wpisz np. gorzow")
                elif sel == 10:
                    # Tryb hash ścieżki: 0 -> 1 -> 2 -> 0.
                    self.path_hash_mode = next_path_hash_mode(self.path_hash_mode)
                    save_settings(
                        self.protocol, self.preset_idx, self.lang,
                        flood_scope=self.flood_scope,
                        path_hash_mode=self.path_hash_mode,
                    )
                    self.log(f"Path hash: {path_hash_label(self.path_hash_mode)}")
                    warn = path_hash_warning(self.path_hash_mode)
                    if warn:
                        self.log(warn)
                    self.run_in_thread(self._apply_path_hash_mode_thread)
                else:
                    # Manual Add Contacts on/off (oczekujący).
                    self.run_in_thread(self._toggle_manual_add_thread)
        elif self.tab_idx == 5:  # Flash & Range
            total = 4 + len(self.catalog)
            sel = self.selected_idx % total
            if sel == 0:
                self.run_in_thread(self.run_range_ping)
            elif sel == 1:
                if self.chat_target is not None:
                    self.run_in_thread(self.run_traceroute, self.chat_target[0], self.chat_target[1])
                else:
                    self.log("Select a node in Nodes tab first!")
            elif sel == 2:
                if self.chat_target is not None:
                    self.osk_mode = "room_pw"
                    self.draft_text = ""
                    self.osk_open = True
                else:
                    self.log("Select a Room in Nodes tab first!")
            elif sel == 3:
                self.run_in_thread(self.refresh_github_catalog)
            elif self.catalog:
                item = self.catalog[sel - 4]
                self.run_in_thread(self.download_and_flash, item)

    def handle_nav(self, dx, dy):
        """Handle D-pad / arrow navigation."""
        if self.status_popup:
            self.status_popup = False
            return
        if self.contact_menu is not None:
            if dy != 0:
                self.contact_menu["idx"] = (self.contact_menu["idx"] + dy) % 6
            return
        if self.preset_popup:
            if dy != 0:
                self.preset_idx = (self.preset_idx + dy) % len(RADIO_PRESETS)
            return
        if self.menu_open:
            if dy != 0:
                self.menu_idx = (self.menu_idx + dy) % len(TABS)
            return
        if self.osk_open:
            rows = OSK_ROWS_UPPER if self.osk_shift else OSK_ROWS_LOWER
            if dy != 0:
                self.osk_row = (self.osk_row + dy) % len(rows)
                self.osk_col = min(self.osk_col, len(rows[self.osk_row]) - 1)
            if dx != 0:
                self.osk_col = (self.osk_col + dx) % len(rows[self.osk_row])
            return
        if self.pending_view:
            if dy != 0:
                self.pending_idx = max(0, self.pending_idx + dy)
            return

        if self.tab_idx == 3:  # Offline Map pan
            step = 180.0 / (2 ** self.map_zoom)
            if dx != 0 or dy != 0:
                self.map_lon += dx * step
                self.map_lat -= dy * step
                if self.map_surf is not None and not self._map_loading:
                    import math
                    n = 2 ** self.map_zoom
                    cpx = ((self.map_lon + 180.0) / 360.0 * n) * 256
                    cpy = ((1.0 - math.asinh(math.tan(math.radians(self.map_lat))) / math.pi) / 2.0 * n) * 256
                    ox, oy = self.map_origin_px
                    if abs(cpx - ox - 384) > 200 or abs(cpy - oy - 384) > 200:
                        self.run_in_thread(self.download_map_tile, False)
            return
        if self.tab_idx == 1:
            if dx > 0:
                self.focus = "nicklist"
            elif dx < 0:
                self.focus = "content"
            elif dy != 0:
                if self.focus == "nicklist":
                    self.nick_idx = max(0, self.nick_idx + dy)
                else:
                    self.selected_idx = max(0, self.selected_idx + dy)
            return
        if dy != 0:
            self.selected_idx = max(0, self.selected_idx + dy)

    def handle_events(self):
        """Process keyboard and gamepad/D-pad events."""
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
            elif event.type == pygame.KEYDOWN:
                if event.key in (pygame.K_ESCAPE, pygame.K_q):
                    if self.osk_open:
                        self.osk_open = False
                    else:
                        self.running = False
                elif event.key == pygame.K_LEFT:
                    self.handle_nav(-1, 0)
                elif event.key == pygame.K_RIGHT:
                    self.handle_nav(1, 0)
                elif event.key == pygame.K_UP:
                    self.handle_nav(0, -1)
                elif event.key == pygame.K_DOWN:
                    self.handle_nav(0, 1)
                elif event.key in (pygame.K_EQUALS, pygame.K_PLUS):
                    self.cycle_font_size(2)
                elif event.key == pygame.K_MINUS:
                    self.cycle_font_size(-2)
                elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self.handle_action()
            elif event.type == pygame.JOYHATMOTION:
                hx, hy = event.value
                self.handle_nav(hx, -hy)
            elif event.type == pygame.JOYBUTTONDOWN:
                if event.button == 5:  # A (Trimui Brick Knulli)
                    if self.qr_popup is not None:
                        self.qr_popup = None
                    else:
                        self.handle_action()
                elif event.button == 4:  # B (Trimui Brick Knulli)
                    if self.qr_popup is not None:
                        self.qr_popup = None
                    elif self.contact_menu is not None:
                        self.contact_menu = None
                    elif self.trace_popup is not None:
                        self.trace_popup = None
                    elif self.status_popup:
                        self.status_popup = False
                    elif self.flash_popup is not None:
                        self.flash_popup = None
                    elif self.preset_popup:
                        self.preset_popup = False
                    elif self.menu_open:
                        self.menu_open = False
                    elif self.osk_open:
                        self.draft_text = self.draft_text[:-1]
                    elif self.pending_view:
                        self.pending_view = False
                    elif self.focus == "nicklist":
                        self.focus = "content"
                elif event.button == 6 and self.osk_open:  # X in OSK -> Shift
                    self.osk_shift = not self.osk_shift
                elif event.button == 7 and self.osk_open:  # Y in OSK -> Space
                    self.draft_text += " "
                elif event.button == 7 and (
                    (self.tab_idx == 1 and self.focus == "nicklist") or self.tab_idx == 2
                ):  # Y -> Contact Context Menu
                    if self.pending_view:
                        self.pending_view = False
                    elif self.contact_menu is not None:
                        self.contact_menu = None
                    else:
                        if self.tab_idx == 1:
                            n_items = ["Status", "#Public (Ch 0)"] + self.nodes_list + [f"@{self.xiao_status['name']} (You)"]
                            idx_n = (self.nick_idx % len(n_items)) - 1
                        else:
                            t_items = ["Channel 0: Public"] + self.nodes_list + ["Refresh", "Import", "Add", "Export"]
                            idx_n = self.selected_idx % len(t_items)
                        if 1 <= idx_n <= len(self.nodes_list):
                            entry = self.nodes_list[idx_n - 1]
                            nm, tid = self.node_targets.get(entry, (entry, entry))
                            self.contact_menu = {"name": nm, "id": tid, "idx": 0}
                elif event.button == 8 and self.tab_idx == 2 and not self.osk_open:  # L1 in Nodes -> Edit/Delete Contact
                    t_items = ["Channel 0: Public"] + self.nodes_list + ["Refresh", "Import", "Add", "Export"]
                    idx_n = self.selected_idx % len(t_items)
                    if 1 <= idx_n <= len(self.nodes_list):
                        entry = self.nodes_list[idx_n - 1]
                        nm, tid = self.node_targets.get(entry, (entry, entry))
                        self.editing_contact = (nm, tid)
                        self.osk_mode = "edit_contact"
                        self.draft_text = nm
                        self.osk_open = True
                        self.osk_row = 0
                        self.osk_col = 0
                        self.log(f"Edit '{nm}' (empty or DELETE to remove)")
                elif event.button in (6, 7) and self.tab_idx == 1:  # X/Y in Chat -> Cycle mIRC windows
                    step = 1 if event.button == 6 else -1
                    cur = "Status" if self.status_view else (self.chat_target[0] if self.chat_target else "#Public")
                    if cur not in self.chat_channels:
                        self.chat_channels.append(cur)
                    nxt = self.chat_channels[(self.chat_channels.index(cur) + step) % len(self.chat_channels)]
                    if nxt == "Status":
                        self.status_view = True
                        self.chat_target = None
                    elif nxt == "#Public":
                        self.status_view = False
                        self.chat_target = None
                    else:
                        self.status_view = False
                        for _e, (nm, tid) in self.node_targets.items():
                            if nm == nxt:
                                self.chat_target = (nm, tid)
                                break
                    self.unread_dm.pop(nxt, None)
                elif event.button == 6 and self.tab_idx == 2:  # X -> Refresh Nodes / w widoku oczekujących: odrzuć zaznaczonego
                    if self.pending_view:
                        _lst = pending_contacts_list(self.pending_contacts)
                        if _lst:
                            _c = _lst[self.pending_idx % len(_lst)]
                            self.run_in_thread(self.reject_pending_contact, _c["pubkey"])
                    else:
                        self.run_in_thread(self.refresh_nodes)
                elif event.button == 7 and self.tab_idx == 2:  # Y -> Show node on Map
                    total = len(self.nodes_list) + 4
                    idx_n = self.selected_idx % total
                    if 1 <= idx_n <= len(self.nodes_list):
                        entry = self.nodes_list[idx_n - 1]
                        nm, _ = self.node_targets.get(entry, (entry, entry))
                        if nm in self.node_coords:
                            self.map_lat, self.map_lon = self.node_coords[nm]
                            self.tab_idx = 3
                            self.run_in_thread(self.download_map_tile, False)
                        else:
                            self.log(f"No GPS coords for {nm}")
                elif event.button == 14 and self.tab_idx == 1 and self.focus == "nicklist":  # Select -> Trace from Chat nicklist
                    n_items = ["Status", "#Public (Ch 0)"] + self.nodes_list + [f"@{self.xiao_status['name']} (You)"]
                    nsel = self.nick_idx % len(n_items)
                    if 2 <= nsel <= len(self.nodes_list) + 1:
                        entry = self.nodes_list[nsel - 2]
                        nm, tid = self.node_targets.get(entry, (entry, entry))
                        self.run_in_thread(self.run_traceroute, nm, tid)
                elif event.button == 14 and self.tab_idx == 2:  # Select -> Traceroute selected node
                    total = len(self.nodes_list) + 4
                    idx_n = self.selected_idx % total
                    if 1 <= idx_n <= len(self.nodes_list):
                        entry = self.nodes_list[idx_n - 1]
                        nm, tid = self.node_targets.get(entry, (entry, entry))
                        self.run_in_thread(self.run_traceroute, nm, tid)
                elif event.button == 6 and self.tab_idx == 3:  # X -> Zoom In
                    self.map_zoom = min(19, self.map_zoom + 1)
                    self.run_in_thread(self.download_map_tile, False)
                elif event.button == 7 and self.tab_idx == 3:  # Y -> Zoom Out
                    self.map_zoom = max(6, self.map_zoom - 1)
                    self.run_in_thread(self.download_map_tile, False)
                elif event.button == 12:  # Menu button toggles tab menu
                    self.menu_open = not self.menu_open
                    self.menu_idx = self.tab_idx
                # Select (14) + Start (13) combo to exit; Start alone on Map saves My Pos
                exit_combo = any(
                    js.get_numbuttons() > 14 and js.get_button(14) and js.get_button(13)
                    for js in self.joysticks
                )
                if exit_combo:
                    self.running = False
                elif event.button == 13 and self.tab_idx == 3:
                    self.set_manual_location(self.map_lat, self.map_lon)

    def draw_osk(self, w, h):
        """Draw crisp, readable keycap on-screen keyboard overlay with Shift."""
        ow, oh = w - 36, 336
        ox, oy = 18, h - oh - 72
        pygame.draw.rect(self.screen, PANEL_COLOR, (ox, oy, ow, oh), border_radius=12)
        pygame.draw.rect(self.screen, ACCENT_COLOR, (ox, oy, ow, oh), 2, border_radius=12)

        # Input box
        pygame.draw.rect(self.screen, BG_COLOR, (ox + 14, oy + 12, ow - 28, 44), border_radius=8)
        pygame.draw.rect(self.screen, CARD_BORDER, (ox + 14, oy + 12, ow - 28, 44), 1, border_radius=8)
        draft_surf = self.font_md.render(f"> {self.draft_text[-36:]}_", True, TEXT_COLOR)
        self.screen.blit(draft_surf, (ox + 24, oy + 22))

        rows = OSK_ROWS_UPPER if self.osk_shift else OSK_ROWS_LOWER
        y = oy + 68
        for r_idx, row in enumerate(rows):
            x = ox + 16
            is_action_row = r_idx == len(rows) - 1
            for c_idx, key in enumerate(row):
                selected = r_idx == self.osk_row and c_idx == self.osk_col
                kw = max(108, len(key) * 16 + 34) if is_action_row else max(60, (ow - 124) // 10)
                kh = 44
                bg = ACCENT_COLOR if selected else (CARD_BORDER if (key in ("SHIFT", "shift") and self.osk_shift) else BG_COLOR)
                fg = BG_COLOR if selected else TEXT_COLOR
                pygame.draw.rect(self.screen, bg, (x, y, kw, kh), border_radius=7)
                pygame.draw.rect(self.screen, TEXT_COLOR if selected else CARD_BORDER, (x, y, kw, kh), 2 if selected else 1, border_radius=7)
                surf = self.font_md.render(key, True, fg)
                self.screen.blit(surf, (x + (kw - surf.get_width()) // 2, y + (kh - surf.get_height()) // 2))
                x += kw + 8
            y += 52

    def draw(self):
        """Render the current tab and status bar."""
        w, h = self.screen.get_size()
        self.screen.fill(BG_COLOR)

        # Full-Width Layout (Main Menu is on [Menu] button; Chat has right-side Contacts!)
        content_x = 14
        content_w = w - 28

        # Header Bar
        proto_col = ACCENT_COLOR if self.protocol == "MeshCore" else (77, 166, 255)
        pygame.draw.rect(self.screen, PANEL_COLOR, (14, 10, w - 28, 48), border_radius=10)
        pygame.draw.rect(self.screen, CARD_BORDER, (14, 10, w - 28, 48), 1, border_radius=10)
        tab_labels = SHORT_TABS_PL if self.lang == "PL" else SHORT_TABS
        title = self.font_md.render("BrickMesh", True, proto_col)
        self.screen.blit(title, (28, 22))
        sig = self.font_sm.render(f"by kawak.pl  |  {tab_labels[self.tab_idx]}", True, MUTED_COLOR)
        self.screen.blit(sig, (28 + title.get_width() + 10, 25))

        if self.busy:
            badge_txt, badge_col = "BUSY...", WARN_COLOR
        elif self.ble_bridge_on:
            badge_txt, badge_col = "BLE BRIDGE", (168, 118, 255)
        elif self.mc is not None or self.mt is not None:
            badge_txt, badge_col = "CONNECTED", proto_col
        else:
            badge_txt, badge_col = "OFFLINE", ERR_COLOR
        bat_pct = self._get_battery_pct()
        bat_txt = f"{bat_pct}%" if bat_pct is not None else "--%"
        bat_col = proto_col if (bat_pct is None or bat_pct > 25) else ERR_COLOR
        bat_surf = self.font_sm.render(bat_txt, True, BG_COLOR)
        bat_w = bat_surf.get_width() + 16
        bat_x = w - bat_w - 26
        pygame.draw.rect(self.screen, bat_col, (bat_x, 20, bat_w, 28), border_radius=14)
        self.screen.blit(bat_surf, (bat_x + 8, 24))

        badge = self.font_sm.render(badge_txt, True, BG_COLOR)
        bw = badge.get_width() + 18
        bx_pill = bat_x - bw - 10
        pygame.draw.rect(self.screen, badge_col, (bx_pill, 20, bw, 28), border_radius=14)
        self.screen.blit(badge, (bx_pill + 9, 24))

        # Protocol Pill next to Status Pill
        p_surf = self.font_sm.render(self.protocol.upper(), True, BG_COLOR)
        pw_pill = p_surf.get_width() + 18
        px_pill = bx_pill - pw_pill - 10
        pygame.draw.rect(self.screen, proto_col, (px_pill, 20, pw_pill, 28), border_radius=14)
        self.screen.blit(p_surf, (px_pill + 9, 24))

        # Main Content Area
        if self.tab_idx == 1:  # mIRC Split: Left Window (Status/Chat) + Right Contacts Nicklist
            nick_w = 248
            chat_w = content_w - nick_w - 10
            nick_x = content_x + chat_w + 10
            ch_border = proto_col if self.focus == "content" else CARD_BORDER
            nk_border = proto_col if self.focus == "nicklist" else CARD_BORDER
            pygame.draw.rect(self.screen, PANEL_COLOR, (content_x, 68, chat_w, h - 144), border_radius=10)
            pygame.draw.rect(self.screen, ch_border, (content_x, 68, chat_w, h - 144), 2 if self.focus == "content" else 1, border_radius=10)
            pygame.draw.rect(self.screen, PANEL_COLOR, (nick_x, 68, nick_w, h - 144), border_radius=10)
            pygame.draw.rect(self.screen, nk_border, (nick_x, 68, nick_w, h - 144), 2 if self.focus == "nicklist" else 1, border_radius=10)
        else:
            pygame.draw.rect(self.screen, PANEL_COLOR, (content_x, 68, content_w, h - 144), border_radius=10)
            pygame.draw.rect(self.screen, proto_col, (content_x, 68, content_w, h - 144), 1, border_radius=10)

        y = 84
        cx = content_x + 16
        if self.tab_idx == 0:  # Device & Link
            self.screen.blit(self.font_md.render("Device & Connection", True, proto_col), (cx, y))
            y += 32
            dev_items = [
                "Connect USB (Auto)",
                "Scan BLE Devices",
                "Disconnect",
                f"BLE Bridge (Android): {'ON' if self.ble_bridge_on else 'OFF'}",
                "XIAO Device Status",
                "Broadcast Advert Now",
                "Reboot XIAO",
            ] + [f"BLE: {n} ({a})" for n, a in self.ble_devices]
            sel = self.selected_idx % len(dev_items)
            for idx, item in enumerate(dev_items):
                is_sel = idx == sel and self.focus == "content"
                if is_sel:
                    pygame.draw.rect(self.screen, proto_col, (cx - 6, y - 3, content_w - 20, 25), border_radius=6)
                    color = BG_COLOR
                else:
                    color = proto_col if idx == sel else TEXT_COLOR
                self.screen.blit(self.font_sm.render(item, True, color), (cx, y))
                y += 27
            y += 10
            ports_txt = ", ".join(self.serial_ports) if self.serial_ports else "None detected"
            self.screen.blit(self.font_sm.render(f"USB Ports: {ports_txt}", True, MUTED_COLOR), (cx, y))
            y += 24
            st = self.xiao_status
            self.screen.blit(self.font_sm.render(f"XIAO: {st['name']} | {st['freq']} | TX {st['tx']}", True, MUTED_COLOR), (cx, y))
        elif self.tab_idx == 1:  # mIRC-style Mesh Chat + Right Contacts Nicklist
            nick_w = 248
            chat_w = content_w - nick_w - 10
            nick_x = content_x + chat_w + 10
            cur_chan = "Status" if self.status_view else (self.chat_target[0] if self.chat_target else "#Public")
            tx = cx
            for ch_name in self.chat_channels[-5:]:
                is_cur = ch_name == cur_chan
                u = self.unread_dm.get(ch_name, 0)
                lbl = f" {ch_name}{'*' if u else ''} "
                csurf = self.font_sm.render(lbl, True, BG_COLOR if is_cur else (WARN_COLOR if u else MUTED_COLOR))
                cw_t = csurf.get_width() + 6
                if tx + cw_t < content_x + chat_w - 8:
                    pygame.draw.rect(self.screen, proto_col if is_cur else BG_COLOR, (tx - 2, y - 2, cw_t, 24), border_radius=5)
                    if not is_cur:
                        pygame.draw.rect(self.screen, CARD_BORDER, (tx - 2, y - 2, cw_t, 24), 1, border_radius=5)
                    self.screen.blit(csurf, (tx + 1, y + 1))
                tx += cw_t + 6
            y += 30
            if self.status_view:
                st = self.xiao_status
                hdr_s = f"* XIAO: {st['name']} | {st['freq']} | TX {st['tx']} | USB: {', '.join(self.serial_ports) or 'None'}"
                self.screen.blit(self.font_sm.render(hdr_s[:64], True, proto_col), (cx, y))
                y += 26
                max_lines = max(8, (h - 165 - y) // 23)
                for ln in self.logs[-max_lines:]:
                    self.screen.blit(self.font_sm.render(ln[:64], True, MUTED_COLOR), (cx, y))
                    y += 23
            else:
                buf = self.chat_buffers.get(cur_chan, self.messages)
                max_lines = max(8, (h - 165 - y) // 23)
                for msg in buf[-max_lines:]:
                    if "<You>" in msg:
                        mcol = proto_col
                    elif msg.startswith("* "):
                        mcol = WARN_COLOR
                    else:
                        mcol = TEXT_COLOR
                    self.screen.blit(self.font_sm.render(msg[:64], True, mcol), (cx, y))
                    y += 23
            iy = h - 110
            is_sel = self.focus == "content"
            if is_sel:
                pygame.draw.rect(self.screen, proto_col, (cx - 6, iy - 4, chat_w - 22, 28), border_radius=6)
                color = BG_COLOR
            else:
                pygame.draw.rect(self.screen, BG_COLOR, (cx - 6, iy - 4, chat_w - 22, 28), border_radius=6)
                pygame.draw.rect(self.screen, CARD_BORDER, (cx - 6, iy - 4, chat_w - 22, 28), 1, border_radius=6)
                color = TEXT_COLOR
            self.screen.blit(self.font_sm.render("> Write Message ([A] Open Keyboard)...", True, color), (cx, iy))

            # Right-side mIRC Contacts / Nicklist (Status, #Public, #Rooms, -Repeaters, Users, @You)
            ny = 82
            nx = nick_x + 12
            self.screen.blit(self.font_sm.render(f"Contacts ({len(self.nodes_list) + 1})", True, proto_col), (nx, ny))
            ny += 28
            self_lbl = f"@{self.xiao_status['name']} (You)"
            n_items = ["Status", "#Public (Ch 0)"] + self.nodes_list + [self_lbl]
            nsel = self.nick_idx % len(n_items)
            max_n = 15
            nstart = max(0, min(nsel - max_n + 1, len(n_items) - max_n))
            for idx in range(nstart, min(len(n_items), nstart + max_n)):
                item = n_items[idx]
                is_self_row = idx == len(n_items) - 1
                is_status_row = idx == 0
                is_pub_row = idx == 1
                nm_key = item if (is_status_row or is_pub_row or is_self_row) else self.node_targets.get(item, (item, ""))[0]
                is_act = (
                    (is_status_row and self.status_view)
                    or (is_pub_row and not self.status_view and self.chat_target is None)
                    or (not is_status_row and not is_pub_row and not is_self_row and not self.status_view and self.chat_target is not None and self.chat_target[0] == nm_key)
                )
                u_cnt = self.unread_dm.get(nm_key, 0) if (2 <= idx < len(n_items) - 1) else 0
                lbl = f"{'*' if is_act else ' '} {nm_key[:16]}{f' [{u_cnt}!]' if u_cnt else ''}"
                is_sel = idx == nsel and self.focus == "nicklist"
                if is_sel:
                    pygame.draw.rect(self.screen, proto_col, (nx - 4, ny - 2, nick_w - 16, 22), border_radius=5)
                    ncol = BG_COLOR
                else:
                    ncol = proto_col if (is_act or is_self_row) else (WARN_COLOR if u_cnt else TEXT_COLOR)
                self.screen.blit(self.font_sm.render(lbl, True, ncol), (nx, ny))
                ny += 24
        elif self.tab_idx == 2:  # Nodes & Contacts
            self.screen.blit(self.font_md.render("Nodes & Contacts ([A] DM  [X] Refresh  [Y] Menu  [L1] Edit)", True, proto_col), (cx, y))
            y += 34
            items = self._nodes_items()
            sel = self.selected_idx % len(items)
            sel_nm = (
                self.node_targets.get(items[sel], (items[sel], ""))[0]
                if 1 <= sel <= len(self.nodes_list)
                else None
            )
            # Geographic Compass Radar on the right side
            rx, ry, rr = w - 110, 175, 70
            pygame.draw.circle(self.screen, BG_COLOR, (rx, ry), rr)
            pygame.draw.circle(self.screen, CARD_BORDER, (rx, ry), rr, 1)
            pygame.draw.circle(self.screen, CARD_BORDER, (rx, ry), rr // 2, 1)
            self.screen.blit(self.font_sm.render("N", True, MUTED_COLOR), (rx - 5, ry - rr - 18))
            pygame.draw.circle(self.screen, (77, 166, 255), (rx, ry), 5)
            import math
            clat = self.self_lat if self.self_lat is not None else self.map_lat
            clon = self.self_lon if self.self_lon is not None else self.map_lon
            dists = {
                nm: haversine_km(clat, clon, nlat, nlon)
                for nm, (nlat, nlon) in self.node_coords.items()
            }
            max_km = max([1.0] + [d * 1.15 for d in dists.values()])
            sel_info = f"R={max_km:.1f}km ({len(dists)} GPS)"
            for nm, (nlat, nlon) in self.node_coords.items():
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
                    pygame.draw.line(self.screen, proto_col, (rx, ry), (nx, ny), 2)
                    pygame.draw.circle(self.screen, proto_col, (nx, ny), 6)
                    deg = int((math.degrees(brg) + 360) % 360)
                    sel_info = f"{d_km:.1f}km {deg}°"
                else:
                    pygame.draw.circle(self.screen, WARN_COLOR, (nx, ny), 4)
            self.screen.blit(self.font_sm.render(sel_info, True, TEXT_COLOR), (rx - rr, ry + rr + 8))
            max_rows = 10
            start = max(0, min(sel - max_rows + 1, len(items) - max_rows))
            list_w = content_w - 180
            for idx in range(start, min(len(items), start + max_rows)):
                item = items[idx]
                is_active = (
                    (idx == 0 and self.chat_target is None)
                    or (1 <= idx <= len(self.nodes_list) and self.chat_target is not None and self.node_targets.get(item) == self.chat_target)
                )
                nm_key = self.node_targets.get(item, (item, ""))[0]
                u_cnt = self.unread_dm.get(nm_key, 0) if 1 <= idx <= len(self.nodes_list) else 0
                badge_u = f" [{u_cnt}!]" if u_cnt else ""
                label = (f"* {item}" if is_active else f"  {item}") + badge_u
                is_sel = idx == sel and self.focus == "content"
                if is_sel:
                    pygame.draw.rect(self.screen, proto_col, (cx - 6, y - 3, list_w, 24), border_radius=6)
                    color = BG_COLOR
                else:
                    color = proto_col if is_active else TEXT_COLOR
                self.screen.blit(self.font_sm.render(label, True, color), (cx, y))
                y += 26
            if not self.nodes_list:
                empty_msg = (
                    "Connected: 0 nodes in range."
                    if (self.mc is not None or self.mt is not None)
                    else "Not connected. Connect in Device tab."
                )
                self.screen.blit(self.font_sm.render(empty_msg, True, MUTED_COLOR), (cx, y + 6))
        elif self.tab_idx == 3:  # Offline Map
            self.screen.blit(
                self.font_sm.render(
                    f"Map z={self.map_zoom} ({self.map_lat:.4f},{self.map_lon:.4f}) [Start] Set Pos",
                    True,
                    proto_col,
                ),
                (cx, y),
            )
            y += 28
            mw, mh = content_w - 28, h - y - 82
            mx, my = cx, y
            pygame.draw.rect(self.screen, BG_COLOR, (mx, my, mw, mh), border_radius=6)
            if self.map_surf is not None:
                import math
                n = 2 ** self.map_zoom
                cpx = ((self.map_lon + 180.0) / 360.0 * n) * 256
                cpy = ((1.0 - math.asinh(math.tan(math.radians(self.map_lat))) / math.pi) / 2.0 * n) * 256
                ox, oy = self.map_origin_px
                src_x = int(cpx - ox - mw // 2)
                src_y = int(cpy - oy - mh // 2)
                clip_prev = self.screen.get_clip()
                self.screen.set_clip(pygame.Rect(mx, my, mw, mh))
                self.screen.blit(self.map_surf, (mx - src_x, my - src_y))
                if self.self_lat is not None and self.self_lon is not None:
                    spx = ((self.self_lon + 180.0) / 360.0 * n) * 256
                    spy = ((1.0 - math.asinh(math.tan(math.radians(self.self_lat))) / math.pi) / 2.0 * n) * 256
                    ysx = int(mx + (spx - cpx) + mw // 2)
                    ysy = int(my + (spy - cpy) + mh // 2)
                    pygame.draw.circle(self.screen, (77, 166, 255), (ysx, ysy), 7)
                    pygame.draw.circle(self.screen, TEXT_COLOR, (ysx, ysy), 7, 2)
                for nm, (nlat, nlon) in self.node_coords.items():
                    npx = ((nlon + 180.0) / 360.0 * n) * 256
                    npy = ((1.0 - math.asinh(math.tan(math.radians(nlat))) / math.pi) / 2.0 * n) * 256
                    sx = int(mx + (npx - cpx) + mw // 2)
                    sy = int(my + (npy - cpy) + mh // 2)
                    pygame.draw.circle(self.screen, WARN_COLOR, (sx, sy), 6)
                    pygame.draw.circle(self.screen, BG_COLOR, (sx, sy), 6, 2)
                    d_txt = f" {haversine_km(self.self_lat, self.self_lon, nlat, nlon):.1f}km" if (self.self_lat is not None and self.self_lon is not None) else ""
                    lbl = self.font_sm.render(f"{nm[:12]}{d_txt}", True, TEXT_COLOR)
                    pygame.draw.rect(self.screen, BG_COLOR, (sx + 8, sy - 10, lbl.get_width() + 6, 20), border_radius=4)
                    self.screen.blit(lbl, (sx + 11, sy - 9))
                self.screen.set_clip(clip_prev)
            else:
                self.screen.blit(self.font_sm.render("Press [A] to download/load 3x3 OSM map", True, MUTED_COLOR), (mx + 16, my + mh // 2))
            # Center crosshair for manual position picking
            ccx, ccy = mx + mw // 2, my + mh // 2
            pygame.draw.line(self.screen, ERR_COLOR, (ccx - 10, ccy), (ccx + 10, ccy), 2)
            pygame.draw.line(self.screen, ERR_COLOR, (ccx, ccy - 10), (ccx, ccy + 10), 2)
            pygame.draw.rect(self.screen, CARD_BORDER, (mx, my, mw, mh), 1, border_radius=6)
        elif self.tab_idx == 4:  # Radio & Settings
            self.screen.blit(self.font_md.render("Radio & App Settings", True, proto_col), (cx, y))
            y += 32
            if self.protocol == "Meshtastic":
                cfg_items = [
                    "Set Region: EU_868",
                    "Set Modem: LONG_FAST",
                    f"Protocol: {self.protocol} (Press [A] to switch)",
                    f"Language: {self.lang} (Press [A] to switch)",
                    f"Font Size: {18 + self.font_delta}pt ([A] Cycle)",
                    "[Wi-Fi] Install Dependencies (lib/)",
                    "[Wi-Fi] Update BrickMesh from GitHub",
                ]
            else:
                p = RADIO_PRESETS[self.preset_idx]
                _mac = (
                    "ON" if self.manual_add_contacts is True
                    else "OFF" if self.manual_add_contacts is False
                    else "?"
                )
                cfg_items = [
                    "Node Name...",
                    f"Radio Preset: {p[0]} ({p[1]} MHz)",
                    "Radio Manual (MHz,BW,SF,CR)...",
                    "Save Preset to XIAO",
                    f"Protocol: {self.protocol} (Press [A] to switch)",
                    f"Language: {self.lang} (Press [A] to switch)",
                    f"Font Size: {18 + self.font_delta}pt ([A] Cycle)",
                    "[Wi-Fi] Install Dependencies (lib/)",
                    "[Wi-Fi] Update BrickMesh from GitHub",
                    f"Flood Scope (region): {self.flood_scope or 'brak'} [A] wpisz",
                    f"Path Hash: {path_hash_label(self.path_hash_mode)} [A] zmień",
                    f"Manual Add Contacts: {_mac} [A] przełącz",
                ]
            sel = self.selected_idx % len(cfg_items)
            for idx, label in enumerate(cfg_items):
                is_sel = idx == sel and self.focus == "content"
                if is_sel:
                    pygame.draw.rect(self.screen, proto_col, (cx - 6, y - 3, content_w - 20, 26), border_radius=6)
                    color = BG_COLOR
                else:
                    color = proto_col if idx == sel else TEXT_COLOR
                self.screen.blit(self.font_sm.render(label, True, color), (cx, y))
                y += 28
            y += 12
            for log_line in self.logs[-6:]:
                self.screen.blit(self.font_sm.render(log_line[:64], True, MUTED_COLOR), (cx, y))
                y += 22
        elif self.tab_idx == 5:  # Flash & Range
            self.screen.blit(self.font_md.render("Flash XIAO & Range Test", True, proto_col), (cx, y))
            y += 32
            tr_lbl = f"Traceroute -> {self.chat_target[0]}" if self.chat_target else "Traceroute (select node first)"
            rm_lbl = f"Login to Room -> {self.chat_target[0]}" if self.chat_target else "Login to Room (select Room first)"
            entries = [
                "Range Test: Ping & Measure RSSI/SNR",
                tr_lbl,
                rm_lbl,
                "[Wi-Fi] Refresh GitHub Firmware List",
            ] + [
                f"Flash: {item['name']} {'[CACHED]' if os.path.exists(os.path.join(FIRMWARE_DIR, item['filename'])) else '[WIFI]'}"
                for item in self.catalog
            ]
            sel = self.selected_idx % len(entries)
            for idx, label in enumerate(entries):
                is_sel = idx == sel and self.focus == "content"
                if is_sel:
                    pygame.draw.rect(self.screen, proto_col, (cx - 6, y - 3, content_w - 20, 25), border_radius=6)
                    color = BG_COLOR
                else:
                    color = proto_col if idx == sel else TEXT_COLOR
                self.screen.blit(self.font_sm.render(label[:56], True, color), (cx, y))
                y += 27
            if sel >= 4 and self.catalog:
                desc = get_role_description(self.catalog[sel - 4]["name"])
                self.screen.blit(self.font_sm.render(f"Info: {desc}", True, WARN_COLOR), (cx, y + 6))
                y += 26
            for line in self.rssi_history[-4:]:
                self.screen.blit(self.font_sm.render(line, True, MUTED_COLOR), (cx, y))
                y += 22
        elif self.tab_idx == 6:  # Console Logs
            self.screen.blit(self.font_md.render("Live Console (XIAO & App Logs)", True, proto_col), (cx, y))
            y += 32
            for log_line in self.logs[-16:]:
                self.screen.blit(self.font_sm.render(log_line[:68], True, TEXT_COLOR), (cx, y))
                y += 22
        elif self.tab_idx == 7:  # About
            self.screen.blit(self.font_md.render("BrickMesh by kawak.pl", True, proto_col), (cx, y))
            y += 32
            about_lines = [
                ("MeshCore & Meshtastic communicator + flasher for Trimui Brick (Knulli).", TEXT_COLOR),
                ("Hardware: Seeed XIAO ESP32-S3 + Wio-SX1262 (userspace pyusb CDC-ACM).", MUTED_COLOR),
                ("Platform: Trimui Brick (Knulli / PortMaster) | Vibecoded with Gemini 4 Hydrogen.", MUTED_COLOR),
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
                    self.screen.blit(self.font_sm.render(ln[:74], True, col), (cx, y))
                y += 23

        if self.osk_open:
            self.draw_osk(w, h)
        if self.flash_popup is not None:
            pw, ph = w - 120, 170
            px, py = 60, (h - ph) // 2
            pygame.draw.rect(self.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, ACCENT_COLOR, (px, py, pw, ph), 2, border_radius=10)
            self.screen.blit(self.font_md.render(self.flash_popup["title"][:42], True, ACCENT_COLOR), (px + 20, py + 20))
            self.screen.blit(self.font_sm.render(self.flash_popup["status"], True, TEXT_COLOR), (px + 20, py + 62))
            bar_w = pw - 40
            pygame.draw.rect(self.screen, BG_COLOR, (px + 20, py + 104, bar_w, 24), border_radius=4)
            fill_w = int(bar_w * max(0.0, min(100.0, self.flash_popup["pct"])) / 100.0)
            if fill_w > 0:
                pygame.draw.rect(self.screen, ACCENT_COLOR, (px + 20, py + 104, fill_w, 24), border_radius=4)
        if self.contact_menu is not None:
            pw, ph = 420, 260
            px, py = (w - pw) // 2, (h - ph) // 2
            pygame.draw.rect(self.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
            self.screen.blit(self.font_md.render(self.contact_menu["name"][:26], True, proto_col), (px + 18, py + 14))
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
                sel_c = idx == (self.contact_menu["idx"] % len(cm_items))
                if sel_c:
                    pygame.draw.rect(self.screen, proto_col, (px + 14, cy - 3, pw - 28, 28), border_radius=6)
                    col = BG_COLOR
                else:
                    col = TEXT_COLOR
                self.screen.blit(self.font_sm.render(lbl, True, col), (px + 22, cy + 2))
                cy += 32
        if self.pending_view:
            # Lista oczekujących kontaktów (manual_add_contacts).
            pw, ph = 620, 340
            px, py = (w - pw) // 2, (h - ph) // 2
            pygame.draw.rect(self.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, WARN_COLOR, (px, py, pw, ph), 2, border_radius=10)
            self.screen.blit(self.font_md.render("Oczekujący kontakty", True, WARN_COLOR), (px + 20, py + 14))
            self.screen.blit(self.font_sm.render("[A] Zaakceptuj  [X] Odrzuć  [B] Wróć", True, MUTED_COLOR), (px + 20, py + 44))
            _pend_lst = pending_contacts_list(self.pending_contacts)
            _py = py + 78
            if not _pend_lst:
                self.screen.blit(self.font_sm.render("Brak oczekujących. Nowe osoby trafią tu,", True, TEXT_COLOR), (px + 20, _py))
                self.screen.blit(self.font_sm.render("gdy manual_add_contacts jest ON (Ustawienia).", True, TEXT_COLOR), (px + 20, _py + 24))
            else:
                for _pi, _pc in enumerate(_pend_lst[:8]):
                    _is_sel = _pi == (self.pending_idx % len(_pend_lst))
                    if _is_sel:
                        pygame.draw.rect(self.screen, proto_col, (px + 14, _py - 3, pw - 28, 26), border_radius=6)
                        _col = BG_COLOR
                    else:
                        _col = TEXT_COLOR
                    self.screen.blit(self.font_sm.render(pending_contact_label(_pc)[:52], True, _col), (px + 22, _py))
                    _py += 30
        if self.trace_popup is not None:
            pw, ph = 560, 170
            px, py = (w - pw) // 2, (h - ph) // 2
            pygame.draw.rect(self.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
            ty = py + 18
            for i, ln in enumerate(self.trace_popup):
                col = proto_col if i == 0 else TEXT_COLOR
                self.screen.blit(self.font_sm.render(ln[:54], True, col), (px + 20, ty))
                ty += 34
            self.screen.blit(self.font_sm.render("[A/B] Close", True, MUTED_COLOR), (px + 20, py + ph - 32))
        if self.status_popup:
            pw, ph = 520, 230
            px, py = (w - pw) // 2, (h - ph) // 2
            pygame.draw.rect(self.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, proto_col, (px, py, pw, ph), 2, border_radius=10)
            self.screen.blit(self.font_md.render("XIAO Device Status ([A/B] Close)", True, proto_col), (px + 20, py + 14))
            st = self.xiao_status
            lines = [
                f"Name:   {st['name']}",
                f"Radio:  {st['freq']} | BW {st['bw']} | SF {st['sf']} | CR {st['cr']}",
                f"TX Pwr: {st['tx']}",
                f"Key:    {st['key']}",
                f"USB:    {', '.join(self.serial_ports) or 'None'} | Nodes: {len(self.nodes_list)}",
            ]
            sy = py + 56
            for ln in lines:
                self.screen.blit(self.font_sm.render(ln, True, TEXT_COLOR), (px + 20, sy))
                sy += 30
        if self.preset_popup:
            pw, ph = 520, len(RADIO_PRESETS) * 40 + 60
            px, py = (w - pw) // 2, (h - ph) // 2
            pygame.draw.rect(self.screen, PANEL_COLOR, (px, py, pw, ph), border_radius=10)
            pygame.draw.rect(self.screen, ACCENT_COLOR, (px, py, pw, ph), 2, border_radius=10)
            self.screen.blit(self.font_md.render("Select Radio Preset ([A] Apply)", True, ACCENT_COLOR), (px + 20, py + 14))
            ry = py + 54
            for idx, p in enumerate(RADIO_PRESETS):
                sel = idx == self.preset_idx
                col = ACCENT_COLOR if sel else TEXT_COLOR
                pref = "> " if sel else "  "
                txt = f"{pref}{p[0]}: {p[1]} MHz (BW{p[2]} SF{p[3]} CR{p[4]})"
                self.screen.blit(self.font_sm.render(txt, True, col), (px + 20, ry))
                ry += 38
        if self.menu_open:
            menu_rect = pygame.Rect(40, 70, 340, len(TABS) * 38 + 30)
            pygame.draw.rect(self.screen, PANEL_COLOR, menu_rect, border_radius=8)
            pygame.draw.rect(self.screen, ACCENT_COLOR, menu_rect, 2, border_radius=8)
            my = 86
            for idx, name in enumerate(TABS):
                sel = idx == self.menu_idx
                color = ACCENT_COLOR if sel else TEXT_COLOR
                prefix = "> " if sel else "  "
                self.screen.blit(self.font_md.render(prefix + name, True, color), (56, my))
                my += 36

        pygame.draw.rect(self.screen, PANEL_COLOR, (0, h - 68, w, 68))
        adv_s = f"{int(time.monotonic() - self.last_advert_ts)}s" if self.last_advert_ts else "--"
        rx_s = f"{int(time.monotonic() - self.last_rx_ts)}s" if self.last_rx_ts else "--"
        if self.tab_idx == 1:
            ctx_hint = "[A] Open  [Y] Contact Menu  [Sel] Trace  [Menu] Tabs" if self.focus == "nicklist" else "[A] Send  [Right] Contacts  [X/Y] Win  [Menu] Tabs"
        elif self.tab_idx == 2:
            ctx_hint = "[A] DM  [X] Refresh  [Y] Map  [Sel] Trace  [B] Back"
        elif self.tab_idx == 3:
            ctx_hint = "[A] Cache  [X/Y] Zoom  [Start] Set Pos  [B] Back"
        else:
            ctx_hint = "[A] OK  [B] Back  [Menu] Tabs  [Sel+Start] Exit"
        snr_lbl = f" SNR:{self.last_rx_snr:+.1f}" if self.last_rx_snr is not None else ""
        hints_surf = self.font_sm.render(
            f"{ctx_hint} | Adv:{adv_s} RX:{rx_s}{snr_lbl}", True, MUTED_COLOR
        )
        self.screen.blit(hints_surf, (20, h - 62))
        status_surf = self.font_sm.render(
            self.status_line, True, WARN_COLOR if self.busy else TEXT_COLOR
        )
        self.screen.blit(status_surf, (20, h - 32))

        if self.qr_popup is not None:
            mat = self.qr_popup["matrix"]
            n_mod = len(mat)
            cell = max(4, min(8, 320 // max(1, n_mod)))
            qr_sz = n_mod * cell
            box_w = max(360, qr_sz + 48)
            box_h = qr_sz + 100
            bx = (w - box_w) // 2
            by = (h - box_h) // 2
            pygame.draw.rect(self.screen, CARD_BG, (bx, by, box_w, box_h), border_radius=12)
            pygame.draw.rect(self.screen, proto_col, (bx, by, box_w, box_h), 2, border_radius=12)
            title_s = self.font_md.render(f"My QR: {self.qr_popup['name']}", True, proto_col)
            self.screen.blit(title_s, (bx + (box_w - title_s.get_width()) // 2, by + 14))
            qx = bx + (box_w - qr_sz) // 2
            qy = by + 48
            pygame.draw.rect(self.screen, (255, 255, 255), (qx, qy, qr_sz, qr_sz))
            for r_i, row in enumerate(mat):
                for c_i, val in enumerate(row):
                    if val:
                        pygame.draw.rect(self.screen, (0, 0, 0), (qx + c_i * cell, qy + r_i * cell, cell, cell))
            hint_s = self.font_sm.render("[A / B] Close", True, MUTED_COLOR)
            self.screen.blit(hint_s, (bx + (box_w - hint_s.get_width()) // 2, by + box_h - 32))

        pygame.display.flip()

    def run(self):
        """Main event loop."""
        clock = pygame.time.Clock()
        usb_poll_ticks = 0
        nodes_poll_ticks = 0
        while self.running:
            self.handle_events()
            usb_poll_ticks += 1
            nodes_poll_ticks += 1
            if usb_poll_ticks >= 45:  # ~1.5s at 30 FPS
                usb_poll_ticks = 0
                if not self.busy:
                    new_ports = detect_serial_ports()
                    if new_ports != self.serial_ports:
                        self.serial_ports = new_ports
                        if not new_ports:
                            self.mc = None
                            self.mt = None
                        self.log(f"USB: {', '.join(new_ports) or 'Disconnected'}")
            if nodes_poll_ticks >= 900:  # ~30s at 30 FPS
                nodes_poll_ticks = 0
                if self.mc is not None and not self.busy:
                    asyncio.run_coroutine_threadsafe(self._refresh_nodes_async(), self._loop)
            self.draw()
            clock.tick(30)
        if self.ble_bridge is not None:
            self.ble_bridge.stop()
        if self.mc is not None:
            try:
                asyncio.run_coroutine_threadsafe(self.mc.disconnect(), self._loop).result(timeout=2)
            except Exception:
                pass
        pygame.quit()


if __name__ == "__main__":
    BrickMeshApp().run()
