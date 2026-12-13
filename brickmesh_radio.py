#!/usr/bin/env python3
"""BrickMesh — radio i połączenia (krok 6 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- connect_usb_meshcore() — zagnieżdżona _on_self_info (słownik
  xiao_status z SELF_INFO) -> build_xiao_status() (+ resolve_self_info()
  do wyciągania payloadu z eventu); ten sam słownik po połączeniu
  (blok po self.mc = mc) -> ta sama funkcja; pozycja własna
  z adv_lat/adv_lon -> self_position_from_info().
- connect_usb_meshcore() — zagnieżdżona _raw (parsowanie surowej
  ramki SELF_INFO z USB, payload[0] == 0x05) ->
  parse_raw_self_info_packet().
- connect_usb_meshcore() — budowa listy ponownych logowań do pokoi
  (zagnieżdżona _relogin_all) -> build_relogin_list().
- scan_ble_devices() — mapowanie znalezionych urządzeń na
  (nazwa, adres) -> format_ble_devices().
- connect_ble_device() — nazwa z self_info albo nazwa z BLE ->
  ble_display_name().
- _apply_flood_scope_thread() — strażniki (brak radia / pusty
  region) -> check_radio_connected() i check_flood_scope().
- _apply_path_hash_mode_thread() — strażnik braku radia ->
  check_radio_connected().
- _toggle_manual_add_thread() — strażnik braku radia ->
  check_radio_connected(); przełącznik wartości ->
  next_manual_add_value().

W brickmesh.py zostają cienkie delegaty (stan aplikacji, async,
radio, logowanie, UI) — dokładnie jak w krokach 4 i 5.

Pominięte jako niewydzielalne bez zmiany zachowania:
- connect_usb_meshcore() — orkiestracja: wykrywanie portów,
  gałąź Meshtastic (monkey-patch serial, lazy import
  meshtastic/usb_cdc_serial), async _connect() z subskrypcjami
  eventów, synchronizacja zegara, zapytanie o urządzenie,
  ustawianie flood scope / path hash mode po połączeniu,
  pending_contacts i start wątku _relogin_all; w brickmesh.py
  zostaje cała metoda, z nowego modułu korzysta tylko z czystych
  pomocników powyżej.
- _on_rx / _on_ack / _on_adv / _on_next_contact — zagnieżdżone
  handlery eventów: async, stan aplikacji (bufory czatu, dedup,
  nodes_list, node_targets, mapa), logowanie; w brickmesh.py
  zostają całe (parsowanie RX jest już w brickmesh_chat.py,
  budowa wierszy węzłów w brickmesh_nodes.py).
- scan_ble_devices() — lazy import bleak, async discover przez
  asyncio.run(); w brickmesh.py zostaje cała metoda, z nowego
  modułu korzysta tylko z mapowania wyników.
- connect_ble_device() — lazy import meshcore, zapis konfiguracji
  BLE, bluetoothctl trust, async create_ble przez pętlę aplikacji;
  w brickmesh.py zostaje cała metoda.
- _apply_flood_scope_thread() / _apply_path_hash_mode_thread() /
  _toggle_manual_add_thread() — wywołania radia przez
  run_coroutine_threadsafe z timeoutem, zapis stanu
  (manual_add_contacts) i logowanie; w brickmesh.py zostają całe
  metody, z nowego modułu korzystają tylko ze strażników
  i przełącznika wartości.
- draw() / handle_action() / handle_nav() i reszta UI — bez zmian.

Tylko stdlib obecny na cegle (Python 3.12.8 na Knulli): `struct`
to moduł rdzenia stdlib, import top-level jest bezpieczny.
Żadnych importów pygame, meshcore, bleak ani meshtastic.
"""

import struct

# --- Status radia (xiao_status) -------------------------------------------


def resolve_self_info(event, fallback):
    """Wyciągnij payload SELF_INFO z eventu albo fallback (mc.self_info).

    Zwraca dict (może pusty) — dokładnie wyrażenie z brickmesh.py:
    ``getattr(event, "payload", None) or fallback or {}``.
    """
    return getattr(event, "payload", None) or fallback or {}


def build_xiao_status(info):
    """Zbuduj słownik xiao_status z payloadu SELF_INFO.

    Zwraca dict albo None, gdy info nie jest niepustym dict.
    Format VERBATIM z _on_self_info() i z bloku po połączeniu
    w connect_usb_meshcore().
    """
    if not isinstance(info, dict) or not info:
        return None
    return {
        "name": str(info.get("name", "Unnamed")),
        "freq": f"{info.get('radio_freq', '--')} MHz",
        "bw": str(info.get("radio_bw", "--")),
        "sf": str(info.get("radio_sf", "--")),
        "cr": str(info.get("radio_cr", "--")),
        "tx": f"{info.get('tx_power', '--')} dBm",
        "key": str(info.get("public_key", "--"))[:16] + "...",
    }


def parse_raw_self_info_packet(direction, payload):
    """Sparsuj surową ramkę SELF_INFO z USB (callback _raw).

    Tylko kierunek RX, co najmniej 58 bajtów i payload[0] == 0x05.
    Zwraca słownik xiao_status (format VERBATIM z _raw) albo None.
    """
    if direction != "RX" or len(payload) < 58 or payload[0] != 0x05:
        return None
    tx = payload[2]
    freq = struct.unpack_from("<I", payload, 48)[0] / 1000.0
    bw = struct.unpack_from("<I", payload, 52)[0] / 1000.0
    sf, cr = payload[56], payload[57]
    nm = payload[58:].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
    return {
        "name": nm or "Unnamed",
        "freq": f"{freq:.3f} MHz",
        "bw": f"{bw}",
        "sf": f"{sf}",
        "cr": f"{cr}",
        "tx": f"{tx} dBm",
        "key": payload[4:12].hex() + "...",
    }


def self_position_from_info(info):
    """Wyciągnij pozycję własną (adv_lat, adv_lon) z SELF_INFO.

    Zwraca (lat, lon) jako floaty albo None, gdy brak współrzędnych
    albo szerokość jest zerowa (|lat| <= 0.01). Strażnik
    ``self.self_lat is None`` zostaje w brickmesh.py.
    """
    if not isinstance(info, dict):
        return None
    slat = info.get("adv_lat", 0.0)
    slon = info.get("adv_lon", 0.0)
    if slat and slon and abs(float(slat)) > 0.01:
        return float(slat), float(slon)
    return None


# --- Ponowne logowanie do pokoi -------------------------------------------


def build_relogin_list(saved_passwords, node_targets):
    """Zbuduj listę (nazwa, klucz publiczny, hasło) do ponownego logowania.

    Dla każdego zapisanego hasła szuka w node_targets wpisu, którego
    klucz (drugi element krotki) pasuje case-insensitive. VERBATIM
    z bloku _relogin_all w connect_usb_meshcore().
    """
    to_login = []
    for pk, pw in saved_passwords.items():
        for _ent, (_n, _t) in node_targets.items():
            if isinstance(_t, str) and _t.lower() == pk.lower():
                to_login.append((_n, pk, pw))
                break
    return to_login


# --- BLE ------------------------------------------------------------------

# Serwis BLE rozglaszany przez firmware MeshCore companion (XIAO S3 WIO BLE).
# Skanowanie BLE bez filtrowania pokazuje wszystkie urzadzenia w okolicy
# (telefony, sluchawki, sasiedzi) — wszystkie jako "Unknown", wiec nie da
# sie odroznic radia od obcego urzadzenia. Filtrowanie po tym UUID pokazuje
# tylko prawdziwe radia MeshCore.
MESHCORE_BLE_SERVICE_UUID = "0000fef3-0000-1000-8000-00805f9b34fb"
MESHCORE_BLE_SERVICE_UUID_16 = "fef3"
# Usługa Nordic UART (6e400001) to transport, ktorym MeshCore BLE
# naprawde przesyla dane. Świeży firmware companion BLE (po erase)
# rozgłasza własnie ja (i nazwe "MeshCore-..."), a 0xFEF3 nie zawsze
# widac w reklamie — wiec sama 0xFEF3 nie wystarcza do wykrycia radia.
MESHCORE_BLE_UART_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


def _is_meshcore_uuid(uuid):
    """Czy UUID serwisu BLE to serwis MeshCore (pelny albo 16-bitowy)."""
    u = str(uuid).lower()
    return u in (MESHCORE_BLE_SERVICE_UUID, MESHCORE_BLE_SERVICE_UUID_16)


def format_ble_devices(devices):
    """Zmapuj urządzenia z BleakScanner.discover na (nazwa, adres).

    Nazwa pusta/None -> "Unknown". VERBATIM ze scan_ble_devices().
    """
    return [(d.name or "Unknown", d.address) for d in devices]


def format_ble_scan(found):
    """Zmapuj wyniki BleakScanner.discover(return_adv=True) na liste
    (nazwa, adres, rssi, czy_meshcore), posortowana po sile sygnalu.

    `found` to dict {adres: (urzadzenie, dane_reklamy)}. Nazwa pusta/None
    -> "Unknown". RSSI brak -> None (takie wpisy na koniec listy).
    """
    out = []
    if isinstance(found, dict):
        items = found.items()
    else:  # lista urzadzen bez danych reklamy (stare wywolanie)
        items = [(d.address, (d, None)) for d in found]
    for addr, pair in items:
        dev, adv = pair if isinstance(pair, tuple) else (pair, None)
        uuids = []
        rssi = None
        adv_name = None
        if adv is not None:
            uuids = list(getattr(adv, "service_uuids", []) or [])
            rssi = getattr(adv, "rssi", None)
            adv_name = getattr(adv, "local_name", None)
        # Nazwa z reklamy BLE (adv.local_name) jest biezaca; dev.name
        # to alias BlueZ, ktory potrafi byc stary/cache'owany. Np.
        # radio o nazwie wezla "Meshbrick" rozglasza sie jako
        # "MeshCore-Meshbrick", a aplikacja telefonu pokazuje
        # domyslne "MeshCore-7383DEDA" (poczatek klucza publicznego).
        # Adres MAC w okienku skanu rozstrzyga, ze to to samo radio.
        name = adv_name or getattr(dev, "name", None) or "Unknown"
        is_mc = any(_is_meshcore_uuid(u) for u in uuids)
        if not is_mc:
            # Radio companion BLE: nazwa "MeshCore-..." + usluga Nordic
            # UART. Sama nazwa to za malo (kazdy moze sie tak nazwac),
            # sama usluga UART tez (uzywa jej sporo gadzetow) — dopiero
            # razem znacza "to radio MeshCore".
            uuids_l = [str(u).lower() for u in uuids]
            if name.lower().startswith("meshcore") and MESHCORE_BLE_UART_SERVICE_UUID in uuids_l:
                is_mc = True
        out.append((name, addr, rssi, is_mc))
    out.sort(key=lambda t: (t[2] is None, -(t[2] or 0)))
    return out


def ble_display_name(self_info, fallback):
    """Nazwa urządzenia BLE: z self_info albo nazwa ze skanowania.

    VERBATIM z _ble_conn() w connect_ble_device().
    """
    return self_info.get("name", fallback) if self_info else fallback


# --- Strażniki i przełączniki (wątki apply/toggle) -------------------------


def check_radio_connected(mc):
    """Strażnik braku radia dla wątków apply/toggle.

    Zwraca komunikat do zalogowania albo None, gdy radio jest.
    """
    if mc is None:
        return "Connect to XIAO first."
    return None


def check_flood_scope(mc, scope):
    """Strażnik _apply_flood_scope_thread: brak radia / pusty region.

    Zwraca komunikat do zalogowania albo None, gdy można ustawiać.
    """
    msg = check_radio_connected(mc)
    if msg is not None:
        return msg
    if not (scope or ""):
        return "Brak regionu — nic do ustawienia (puste pole)."
    return None


def next_manual_add_value(current):
    """Następna wartość manual_add_contacts po przełączeniu.

    VERBATIM z _toggle_manual_add_thread(): None -> True (pierwsze
    włączenie), w przeciwnym razie negacja obecnej wartości.
    """
    if current is None:
        return True
    return not bool(current)
