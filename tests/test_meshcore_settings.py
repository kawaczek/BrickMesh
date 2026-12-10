"""Testy brickmesh_meshcore_settings.py — region, hash ścieżki,
oczekujący, ACK, klasyfikacja logowania. Bez sprzętu, bez pygame."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_delivery import DeliveryTracker
from brickmesh_meshcore_settings import (
    ack_code_from_event,
    classify_login_event,
    flood_scope_explanation,
    handle_ack_event,
    login_with_failed_detection,
    next_path_hash_mode,
    normalize_flood_scope,
    normalize_pending_contact,
    path_hash_label,
    path_hash_warning,
    pending_contact_label,
    pending_contacts_list,
)


class _Ev:
    def __init__(self, payload=None, attributes=None):
        self.payload = payload or {}
        self.attributes = attributes or {}


def test_normalize_flood_scope():
    assert normalize_flood_scope("") == ""
    assert normalize_flood_scope(None) == ""
    assert normalize_flood_scope("0") == ""
    assert normalize_flood_scope("*") == ""
    assert normalize_flood_scope("gorzow") == "#gorzow"
    assert normalize_flood_scope("#gorzow") == "#gorzow"
    assert normalize_flood_scope("  #Gorzow  ") == "#Gorzow"
    assert normalize_flood_scope("a b") is None
    assert normalize_flood_scope("x" * 40) is None
    assert "region" in flood_scope_explanation("").lower()
    assert "#gorzow" in flood_scope_explanation("#gorzow")


def test_path_hash_modes():
    assert path_hash_label(0) == "1 bajt/hop (domyślny)"
    assert path_hash_label(1) == "2 bajty/hop"
    assert path_hash_label(2) == "3 bajty/hop"
    assert path_hash_label(99) == "nieznany"
    assert path_hash_warning(0) is None
    assert "1.13" in (path_hash_warning(1) or "")
    assert "1.13" in (path_hash_warning(2) or "")
    assert next_path_hash_mode(0) == 1
    assert next_path_hash_mode(1) == 2
    assert next_path_hash_mode(2) == 0
    assert next_path_hash_mode("złe") == 0


def test_pending_contacts():
    assert normalize_pending_contact({}) is None
    assert normalize_pending_contact("nie-dict") is None
    c = normalize_pending_contact({
        "public_key": "AABBCC" * 10 + "DD",
        "adv_name": "Janek",
        "type": 1,
        "last_advert": 123,
    })
    assert c["pubkey"] == ("aabbcc" * 10 + "dd")
    assert c["name"] == "Janek"
    lst = pending_contacts_list({
        "k2": {"public_key": "bb" * 32, "adv_name": "Zosia", "type": 1},
        "k1": {"public_key": "aa" * 32, "adv_name": "Ania", "type": 3},
        "bad": {"adv_name": "Bez klucza"},
    })
    assert [x["name"] for x in lst] == ["Ania", "Zosia"]
    assert "Ania" in pending_contact_label(lst[0])
    assert "pokój" in pending_contact_label(lst[0])


def test_ack_code_from_event():
    assert ack_code_from_event(None) == ""
    assert ack_code_from_event(_Ev()) == ""
    assert ack_code_from_event(_Ev(payload={"code": b"\x01\x02"})) == "0102"
    assert ack_code_from_event(_Ev(attributes={"code": "AABB"})) == "aabb"
    tracker = DeliveryTracker()
    assert tracker.register("0102") is True
    assert handle_ack_event(tracker, _Ev(payload={"code": b"\x01\x02"})) is True
    assert tracker.pending_count() == 0
    assert handle_ack_event(tracker, _Ev(payload={"code": "ffff"})) is False
    assert handle_ack_event(None, _Ev(payload={"code": "ffff"})) is False


def test_tracker_reserve_release():
    tracker = DeliveryTracker(max_pending=2)
    assert tracker.reserve() is True
    assert tracker.reserve() is True
    assert tracker.backpressure() is False
    # 2 zarezerwowane sloty < 7, więc backpressure nadal False;
    # trzeci slot ponad max_pending jest odrzucany.
    assert tracker.reserve() is False
    tracker.release()
    assert tracker.pending_count() == 1
    tracker.release()
    assert tracker.pending_count() == 0
    tracker.release()  # zwolnienie ponad stan nie psuje licznika
    assert tracker.pending_count() == 0


def test_classify_login_event():
    assert classify_login_event("login_success") == "success"
    assert classify_login_event("login_failed") == "failed"
    assert classify_login_event("message_sent") is None
    assert classify_login_event(None) is None


class _FakeEventType:
    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILED = "login_failed"


class _FakeMC:
    """Fake MeshCore: subscribe zapisuje handlery, send_login woła
    wybrany handler (failed albo success) zanim zwróci MSG_SENT."""

    def __init__(self, fire="failed"):
        self.fire = fire
        self.handlers = {}
        self.sent = []

    def subscribe(self, event_type, handler, attribute_filters=None):
        self.handlers[event_type] = handler
        return object()

    def unsubscribe(self, sub):
        pass

    class _Cmds:
        def __init__(self, outer):
            self.outer = outer

        async def send_login(self, dst, pwd):
            self.outer.sent.append((dst, pwd))
            ev = _Ev(
                payload={"permissions": 2},
                attributes={"pubkey_prefix": str(dst)[:12].lower()},
            )
            handler = self.outer.handlers.get(
                "login_failed" if self.outer.fire == "failed" else "login_success"
            )
            if handler:
                handler(ev)
            return _Ev(payload={"expected_ack": b"\x00"})

    @property
    def commands(self):
        return self._Cmds(self)


def _run_login(fire, target="aabbccddeeff" + "00" * 26):
    # Podmień import meshcore.EventType w module na fake.
    import brickmesh_meshcore_settings as mod

    real_meshcore = sys.modules.get("meshcore")
    fake = type(sys)("meshcore")
    fake.EventType = _FakeEventType
    sys.modules["meshcore"] = fake
    try:
        mc = _FakeMC(fire=fire)
        return asyncio.run(mod.login_with_failed_detection(mc, target, "hello", timeout_s=5))
    finally:
        if real_meshcore is None:
            sys.modules.pop("meshcore", None)
        else:
            sys.modules["meshcore"] = real_meshcore


def test_login_failed_detection():
    outcome, payload = _run_login("failed")
    assert outcome == "failed"
    outcome, payload = _run_login("success")
    assert outcome == "success"
    assert payload.get("permissions") == 2
