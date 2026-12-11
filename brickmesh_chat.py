#!/usr/bin/env python3
"""BrickMesh — czat i historia (krok 4 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- _load_chat_history() / _save_chat_history() -> load_chat_history()
  / save_chat_history() (chat_history.json, ostatnie 100 linii)
- _append_chat_line() -> append_chat_line() (bufor kanału max 100
  linii + globalna historia; zapis zostaje w delegacie w brickmesh.py)
- _resolve_sender() (zagnieżdżona w connect_usb_meshcore) ->
  resolve_sender() (prefiks klucza publicznego -> nazwa kontaktu)
- _on_rx() -> parse_rx_event() (czyste parsowanie i formatowanie
  odebranej wiadomości: DM vs kanał publiczny, SNR, linia czatu)
- send_mesh_message() -> parse_slash_command() (komendy /advert,
  /ping, /trace, /login, /clear)
- _send_dm_thread() / _send_channel_thread() -> formatowanie linii
  wyniku (you_line / dm_failed_line / channel_you_line /
  channel_error_line / is_channel_error_result)

W brickmesh.py zostają cienkie delegaty (stan aplikacji, async,
radio, logowanie, UI) — dokładnie jak w kroku 3c dla kontaktów.

Pominięte jako niewydzielalne bez zmiany zachowania:
- _on_ack() — to już jednolinijkowy delegat do handle_ack_event()
  z brickmesh_meshcore_settings.py; nie ma tu nic do przeniesienia.
- _on_adv() — tylko znaczniki czasu (last_rx_ts / last_advert_ts)
  i zaplanowanie _refresh_nodes_async() przez run_coroutine_threadsafe;
  czysty async + stan aplikacji, bez logiki do wydzielenia.
- send_mesh_message() — orkiestracja: gałęzie Meshtastic / MeshCore,
  prechecki pokoju i DM (już w brickmesh_rooms.py i
  brickmesh_delivery.py), wątki wysyłki; w brickmesh.py zostaje
  cała metoda, z nowym modułem korzysta tylko parsowanie komend.
- _send_dm_thread() / _send_channel_thread() — wywołania radia przez
  run_coroutine_threadsafe, DeliveryTracker (reserve/release),
  logowanie; w brickmesh.py zostają całe metody, z nowego modułu
  korzysta tylko formatowanie linii wyniku.
- draw() / handle_action() / handle_nav() i reszta UI — czat
  od strony widoku (bufory, unread_dm, wybór kanału) zostaje
  w brickmesh.py bez zmian.

Tylko stdlib (json, os, time) + no_ack_advice() z
brickmesh_delivery.py (też czysty stdlib). Żadnych nowych
importów top-level, których mogłoby nie być w Pythonie 3.12.8
na cegle (Knulli). Lekcja z kroku 2: ryzykowne importy tylko
leniwe, wewnątrz funkcji — tu nie ma żadnych.
"""

import json
import os
import time

from brickmesh_delivery import no_ack_advice

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CHAT_HISTORY_PATH = os.path.join(APP_DIR, "chat_history.json")
CHAT_HISTORY_LIMIT = 100
PUBLIC_CHANNEL = "#Public"


def load_chat_history(path=CHAT_HISTORY_PATH):
    """Load recent chat messages from chat_history.json."""
    if not os.path.exists(path):
        return ["[System] Waiting for MeshCore connection..."]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list) and data:
            return [str(m) for m in data[-100:]]
    except Exception:
        pass
    return ["[System] Waiting for MeshCore connection..."]


def save_chat_history(messages, path=CHAT_HISTORY_PATH):
    """Persist recent chat messages to chat_history.json."""
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(messages[-100:], f, ensure_ascii=False)
    except Exception:
        pass


def append_chat_line(chat_channels, chat_buffers, messages, chan, line):
    """Append a line to a specific mIRC channel buffer and global history."""
    if chan not in chat_channels:
        chat_channels.append(chan)
    buf = chat_buffers.setdefault(chan, [])
    buf.append(line)
    if len(buf) > 100:
        chat_buffers[chan] = buf[-100:]
    messages.append(line)


def resolve_sender(node_targets, prefix):
    """Resolve a pubkey prefix to a contact name (fallback: 6 znaków)."""
    for _ent, (nm, tid) in node_targets.items():
        if isinstance(tid, str) and prefix and tid.lower().startswith(prefix.lower()):
            return nm
    return prefix[:6] if prefix else "Node"


def parse_rx_event(payload, event_text, resolve_sender_fn, now_s=None):
    """Parse an incoming MeshCore message event into a chat line.

    payload — event.payload (dict albo cokolwiek innego),
    event_text — str(event) (fallback, gdy payload nie ma tekstu),
    resolve_sender_fn — funkcja prefiks -> nazwa nadawcy.
    now_s — sformatowany znacznik czasu ("%m-%d %H:%M"); None =
    bieżący czas (parametr tylko dla testów).

    Zwraca dict: kind ("dm" | "public"), channel (nazwa nadawcy
    albo "#Public"), line (gotowa linia czatu), sender (nazwa
    nadawcy albo None), snr, prefix, timestamp, text.
    Decyzja o dedupie (MessageDedup) i aktualizacja stanu aplikacji
    zostają w delegacie _on_rx() w brickmesh.py.
    """
    p = payload
    txt = p.get("text", event_text) if isinstance(p, dict) else event_text
    snr = p.get("SNR") if isinstance(p, dict) else None
    prefix = p.get("pubkey_prefix", "") if isinstance(p, dict) else ""
    ts = p.get("timestamp") if isinstance(p, dict) else None
    snr_s = f" ({snr:+.1f}dB)" if snr is not None else ""
    ts_s = now_s if now_s is not None else time.strftime("%m-%d %H:%M")
    if isinstance(p, dict) and (p.get("type") == "PRIV" or "pubkey_prefix" in p):
        sender = resolve_sender_fn(p.get("pubkey_prefix", ""))
        line = f"[{ts_s}] <{sender}{snr_s}> {txt}"
        return {
            "kind": "dm",
            "channel": sender,
            "line": line,
            "sender": sender,
            "snr": snr,
            "prefix": prefix,
            "timestamp": ts,
            "text": txt,
        }
    line = f"[{ts_s}{snr_s}] {txt}"
    return {
        "kind": "public",
        "channel": PUBLIC_CHANNEL,
        "line": line,
        "sender": None,
        "snr": snr,
        "prefix": prefix,
        "timestamp": ts,
        "text": txt,
    }


def parse_slash_command(raw):
    """Parse an mIRC-style slash command.

    Zwraca (cmd, arg) z cmd małymi literami (np. ("/ping", "")),
    albo None, gdy tekst nie jest komendą (nie zaczyna się od "/").
    """
    if not raw.startswith("/"):
        return None
    parts = raw.split(" ", 1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    return (cmd, arg)


def you_line(text, ts_s):
    """Format an outgoing '<You>' chat line."""
    return f"[{ts_s}] <You> {text}"


def dm_failed_line(target_name, text, ts_s):
    """Format the 'NIE DOSZŁO' line for a DM without ACK."""
    return f"* [{ts_s}] NIE DOSZŁO do {target_name}: {text} — {no_ack_advice()}"


def channel_you_line(text, ts_s):
    """Format an outgoing channel line (channels have no ACK)."""
    return f"[{ts_s}] <You> {text} (kanał — bez potwierdzenia)"


def channel_error_line(text, ts_s, detail):
    """Format a channel send error line."""
    return f"* [{ts_s}] Błąd wysyłki na kanał: {detail}"


def is_channel_error_result(res):
    """True when a send_chan_msg result is a command error."""
    rtype = getattr(getattr(res, "type", None), "value", getattr(res, "type", ""))
    return rtype in ("command_error", "ERROR")
