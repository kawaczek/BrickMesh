"""Testy jednostkowe dla brickmesh_delivery.py (poprawki MeshCore).

Tylko czyste asserty + fake MeshCore (bez sprzętu, bez sieci).
Uruchomienie na leszym:
    python3 -m pytest tests/test_delivery.py
albo prostym runnerem wołającym funkcje test_*.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_delivery import (
    MAX_DM_CHARS,
    MAX_ROOM_POST_CHARS,
    DeliveryTracker,
    MessageDedup,
    ack_timeout_seconds,
    contact_type_action,
    contact_type_label,
    describe_path_len,
    dm_precheck,
    expected_ack_hex,
    is_error_event,
    is_msg_sent_event,
    no_ack_advice,
    send_dm_with_ack,
    split_message,
)


class FakeEvent:
    def __init__(self, type_name, payload=None, attributes=None):
        self.type = type_name
        self.payload = payload or {}
        self.attributes = attributes or {}


class FakeCommands:
    def __init__(self, retry_result="ok"):
        self.retry_result = retry_result
        self.sent = []

    async def send_msg_with_retry(self, dst, msg):
        self.sent.append((dst, msg))
        if self.retry_result == "ok":
            return FakeEvent("message_sent", {"expected_ack": b"\x01\x02\x03\x04"})
        if self.retry_result == "none":
            return None
        return FakeEvent("command_error", {"reason": "timeout"})

    async def send_msg(self, dst, msg):
        self.sent.append((dst, msg))
        return FakeEvent("message_sent", {"expected_ack": b"\x01\x02\x03\x04"})


class FakeMc:
    def __init__(self, retry_result="ok"):
        self.commands = FakeCommands(retry_result)


def test_split_message_short():
    assert split_message("hej") == ["hej"]
    assert split_message("") == []


def test_split_message_long_splits_on_spaces():
    text = "a" * 100 + " " + "b" * 100
    parts = split_message(text, 133)
    assert len(parts) == 2
    assert all(len(p) <= 133 for p in parts)
    assert " ".join(parts) == text


def test_split_message_long_word():
    parts = split_message("x" * 300, 133)
    assert len(parts) == 3
    assert all(len(p) <= 133 for p in parts)
    assert "".join(parts) == "x" * 300


def test_split_message_no_mid_char_cut():
    text = "zażółć gęślą jaźń " * 10
    parts = split_message(text, 133)
    assert "".join(p if i == 0 else " " + p for i, p in enumerate(parts)).strip() == text.strip()
    assert all(len(p) <= 133 for p in parts)


def test_describe_path_len():
    assert describe_path_len(-1) == "flood (brak znanej trasy)"
    assert describe_path_len(0) == "bezpośrednio"
    assert describe_path_len(1) == "1 hop"
    assert describe_path_len(3) == "3 hopów"


def test_ack_timeout_uses_suggested():
    assert ack_timeout_seconds(5000, 0) == 10.0  # 5s*1.2=6 -> min 10
    assert ack_timeout_seconds(20000, -1) == 24.0
    assert ack_timeout_seconds(40000, -1) == 30.0  # clamp góra
    assert ack_timeout_seconds(None, 0) == 10.0
    assert ack_timeout_seconds(None, -1) == 20.0


def test_event_helpers():
    sent = FakeEvent("message_sent", {"expected_ack": b"\xde\xad"})
    assert is_msg_sent_event(sent)
    assert not is_error_event(sent)
    assert expected_ack_hex(sent) == "dead"
    err = FakeEvent("command_error", {"reason": "timeout"})
    assert is_error_event(err)
    assert not is_msg_sent_event(err)
    assert is_error_event(None)
    assert expected_ack_hex(None) == ""


def test_dm_precheck_repeater_and_sensor_block():
    w = dm_precheck(2, "-Rep", True, 0)
    assert w and "repeater" in w[0].lower()
    w = dm_precheck(4, "Czujnik", True, 0)
    assert w and "czujnik" in w[0].lower()


def test_dm_precheck_room_is_not_dm():
    w = dm_precheck(3, "#Pokój", True, 0)
    assert w and "pokój" in w[0].lower() and "login" in w[0].lower()


def test_dm_precheck_unknown_contact_warns_mutual():
    w = dm_precheck(1, "Janek", False, -1)
    assert any("kontaktach" in x for x in w)
    assert any("dodania" in x for x in w)
    assert any("flood" in x.lower() for x in w)


def test_dm_precheck_known_contact_no_warning():
    assert dm_precheck(1, "Janek", True, 0) == []


def test_contact_type_labels():
    assert contact_type_label(1) == "użytkownik"
    assert contact_type_label(2) == "repeater"
    assert contact_type_label(3) == "pokój"
    assert contact_type_label(4) == "czujnik"
    assert contact_type_action(2) == "login/admin/CLI, nie czat"
    assert contact_type_action(3) == "logowanie, potem post jak DM"


def test_delivery_tracker_backpressure():
    t = DeliveryTracker()
    for i in range(7):
        assert t.register(f"ack{i}")
    assert t.backpressure()
    assert t.pending_count() == 7
    assert t.acked("ack0")
    assert not t.backpressure()
    assert not t.acked("nie-ma")


def test_message_dedup():
    d = MessageDedup()
    assert not d.is_duplicate("a1b2c3", 1000, "hej")
    assert d.is_duplicate("a1b2c3", 1000, "hej")
    assert not d.is_duplicate("a1b2c3", 1001, "hej")
    assert not d.is_duplicate("inny", 1000, "hej")


def test_no_ack_advice_mentions_causes():
    advice = no_ack_advice()
    assert "flood advert" in advice.lower()
    assert "reset" in advice.lower()
    assert "region" in advice.lower()


def test_send_dm_with_ack_ok():
    mc = FakeMc("ok")
    delivered, result = asyncio.run(send_dm_with_ack(mc, "abc123", "hej"))
    assert delivered is True
    assert result is not None
    assert mc.commands.sent == [("abc123", "hej")]


def test_send_dm_with_ack_none_is_not_delivered():
    mc = FakeMc("none")
    delivered, result = asyncio.run(send_dm_with_ack(mc, "abc123", "hej"))
    assert delivered is False
    assert result is None


def test_send_dm_with_ack_error_is_not_delivered():
    mc = FakeMc("error")
    delivered, result = asyncio.run(send_dm_with_ack(mc, "abc123", "hej"))
    assert delivered is False


def test_limits_constants():
    assert MAX_DM_CHARS == 133
    assert MAX_ROOM_POST_CHARS == 150
