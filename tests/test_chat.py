"""Testy jednostkowe dla brickmesh_chat.py (krok 4 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez radia.
Historia czatu jest testowana na plikach tymczasowych (tempfile),
nigdy na prawdziwym chat_history.json aplikacji.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_chat.py
albo prostym runnerem wołającym funkcje test_*.
"""

import json
import os
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_chat import (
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

DEFAULT = ["[System] Waiting for MeshCore connection..."]
NOW = "12-11 10:00"


def _resolve(targets):
    return lambda prefix: resolve_sender(targets, prefix)


# --- historia: load / save -----------------------------------------------

def test_load_chat_history_missing_file():
    assert load_chat_history("/tmp/nie-ma-takiego-pliku-xyz.json") == DEFAULT


def test_load_chat_history_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "chat_history.json")
        save_chat_history(["a", "b", "c"], path)
        assert load_chat_history(path) == ["a", "b", "c"]


def test_load_chat_history_keeps_last_100():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "chat_history.json")
        save_chat_history([f"m{i}" for i in range(150)], path)
        loaded = load_chat_history(path)
        assert len(loaded) == 100
        assert loaded[0] == "m50"
        assert loaded[-1] == "m149"


def test_load_chat_history_invalid_json():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "chat_history.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{nie json")
        assert load_chat_history(path) == DEFAULT


def test_load_chat_history_not_a_list():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "chat_history.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"a": 1}, f)
        assert load_chat_history(path) == DEFAULT


def test_load_chat_history_empty_list():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "chat_history.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump([], f)
        assert load_chat_history(path) == DEFAULT


def test_load_chat_history_stringifies_items():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "chat_history.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump([1, True, None], f)
        assert load_chat_history(path) == ["1", "True", "None"]


# --- append_chat_line -----------------------------------------------------

def test_append_chat_line_new_channel():
    channels = ["#Public"]
    buffers = {"#Public": ["old"]}
    messages = ["old"]
    append_chat_line(channels, buffers, messages, "Alice", "hi")
    assert channels == ["#Public", "Alice"]
    assert buffers["Alice"] == ["hi"]
    assert messages == ["old", "hi"]


def test_append_chat_line_existing_channel_no_dup():
    channels = ["#Public"]
    buffers = {"#Public": []}
    messages = []
    append_chat_line(channels, buffers, messages, "#Public", "x")
    assert channels == ["#Public"]
    assert buffers["#Public"] == ["x"]


def test_append_chat_line_buffer_capped_at_100():
    channels = []
    buffers = {}
    messages = []
    for i in range(105):
        append_chat_line(channels, buffers, messages, "#Public", f"m{i}")
    assert len(buffers["#Public"]) == 100
    assert buffers["#Public"][0] == "m5"
    assert buffers["#Public"][-1] == "m104"
    # Globalna historia nie jest przycinana przy dopisywaniu
    # (przycina ją dopiero zapis do pliku).
    assert len(messages) == 105


# --- resolve_sender -------------------------------------------------------

def test_resolve_sender_match():
    targets = {"e1": ("Alice", "abcdef123456"), "e2": ("Bob", "999999aaaaaa")}
    assert resolve_sender(targets, "abcdef") == "Alice"
    assert resolve_sender(targets, "ABCDEF") == "Alice"
    assert resolve_sender(targets, "9999") == "Bob"


def test_resolve_sender_no_match_fallback():
    targets = {"e1": ("Alice", "abcdef123456")}
    assert resolve_sender(targets, "zzzzzz") == "zzzzzz"
    assert resolve_sender(targets, "abcdefghij") == "abcdef"


def test_resolve_sender_empty_prefix():
    assert resolve_sender({}, "") == "Node"
    assert resolve_sender({}, None) == "Node"


def test_resolve_sender_non_string_target_skipped():
    targets = {"e1": ("Alice", 12345)}
    assert resolve_sender(targets, "123") == "123"


# --- parse_rx_event -------------------------------------------------------

def test_parse_rx_event_dm_priv_with_snr():
    targets = {"e1": ("Alice", "abcdef123456")}
    parsed = parse_rx_event(
        {"type": "PRIV", "pubkey_prefix": "abcdef", "text": "hej", "SNR": 3.5,
         "timestamp": 123},
        "Event(...)",
        _resolve(targets),
        now_s=NOW,
    )
    assert parsed["kind"] == "dm"
    assert parsed["channel"] == "Alice"
    assert parsed["sender"] == "Alice"
    assert parsed["line"] == "[12-11 10:00] <Alice (+3.5dB)> hej"
    assert parsed["snr"] == 3.5
    assert parsed["prefix"] == "abcdef"
    assert parsed["timestamp"] == 123
    assert parsed["text"] == "hej"


def test_parse_rx_event_dm_by_prefix_key_only():
    # DM rozpoznawany też po samym kluczu pubkey_prefix (bez type=PRIV).
    parsed = parse_rx_event(
        {"pubkey_prefix": "abc", "text": "siema"},
        "Event(...)",
        _resolve({}),
        now_s=NOW,
    )
    assert parsed["kind"] == "dm"
    assert parsed["sender"] == "abc"
    assert parsed["line"] == "[12-11 10:00] <abc> siema"


def test_parse_rx_event_public_channel():
    parsed = parse_rx_event(
        {"text": "witajcie", "SNR": -2.0},
        "Event(...)",
        _resolve({}),
        now_s=NOW,
    )
    assert parsed["kind"] == "public"
    assert parsed["channel"] == "#Public"
    assert parsed["sender"] is None
    assert parsed["line"] == "[12-11 10:00 (-2.0dB)] witajcie"


def test_parse_rx_event_public_no_snr():
    parsed = parse_rx_event({"text": "x"}, "Event(...)", _resolve({}), now_s=NOW)
    assert parsed["line"] == "[12-11 10:00] x"
    assert parsed["snr"] is None


def test_parse_rx_event_missing_text_uses_event_str():
    parsed = parse_rx_event({"SNR": 1.0}, "Event(payload={...})", _resolve({}), now_s=NOW)
    assert parsed["text"] == "Event(payload={...})"
    assert parsed["line"] == "[12-11 10:00 (+1.0dB)] Event(payload={...})"


def test_parse_rx_event_non_dict_payload():
    parsed = parse_rx_event(None, "Event(raw)", _resolve({}), now_s=NOW)
    assert parsed["kind"] == "public"
    assert parsed["text"] == "Event(raw)"
    assert parsed["prefix"] == ""
    assert parsed["timestamp"] is None


# --- parse_slash_command --------------------------------------------------

def test_parse_slash_command_plain_text():
    assert parse_slash_command("hello") is None
    assert parse_slash_command("") is None


def test_parse_slash_command_basic():
    assert parse_slash_command("/ping") == ("/ping", "")
    assert parse_slash_command("/clear") == ("/clear", "")


def test_parse_slash_command_with_arg():
    assert parse_slash_command("/login sekret123") == ("/login", "sekret123")
    assert parse_slash_command("/login   spacje  ") == ("/login", "spacje")


def test_parse_slash_command_case_insensitive():
    assert parse_slash_command("/PING") == ("/ping", "")
    assert parse_slash_command("/Trace") == ("/trace", "")


def test_parse_slash_command_bare_slash():
    assert parse_slash_command("/") == ("/", "")


# --- formatowanie linii wyniku -------------------------------------------

def test_you_line():
    assert you_line("hej", NOW) == "[12-11 10:00] <You> hej"


def test_dm_failed_line():
    line = dm_failed_line("Alice", "hej", NOW)
    assert line.startswith("* [12-11 10:00] NIE DOSZŁO do Alice: hej — Brak ACK")


def test_channel_you_line():
    assert channel_you_line("hej", NOW) == (
        "[12-11 10:00] <You> hej (kanał — bez potwierdzenia)"
    )


def test_channel_error_line():
    assert channel_error_line("hej", NOW, "boom") == (
        "* [12-11 10:00] Błąd wysyłki na kanał: boom"
    )


def test_is_channel_error_result():
    # Wynik z enumem (type.value), jak zwraca biblioteka MeshCore.
    assert is_channel_error_result(SimpleNamespace(type=SimpleNamespace(value="command_error"))) is True
    assert is_channel_error_result(SimpleNamespace(type=SimpleNamespace(value="MSG_SENT"))) is False
    # Wynik ze zwykłym stringiem w type.
    assert is_channel_error_result(SimpleNamespace(type="ERROR")) is True
    assert is_channel_error_result(SimpleNamespace(type="ok")) is False
    # Brak atrybutu type w ogóle.
    assert is_channel_error_result(SimpleNamespace()) is False
