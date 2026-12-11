"""Testy jednostkowe dla brickmesh_qr.py (krok 2 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Macierz QR jest testowana tylko, gdy pakiet `qrcode` jest
zainstalowany; na maszynie bez niego sprawdzamy, że build_qr_matrix
zgłasza ImportError (aplikacja łapie go jako „QR error").
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_qr.py
albo prostym runnerem wołającym funkcje test_*.
"""

import importlib.util
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_qr import (
    build_qr_matrix,
    contact_payload,
    extract_self_contact,
    format_contact_line,
)


class _FakeMc:
    def __init__(self, self_info):
        self.self_info = self_info


def test_format_contact_line():
    assert format_contact_line("Node1", "abc123") == "Node1,abc123\n"


def test_contact_payload_has_no_newline():
    assert contact_payload("Node1", "abc123") == "Node1,abc123"


def test_extract_self_contact_none_mc():
    assert extract_self_contact(None) is None


def test_extract_self_contact_no_self_info():
    assert extract_self_contact(_FakeMc(None)) is None
    assert extract_self_contact(_FakeMc("not-a-dict")) is None
    assert extract_self_contact(object()) is None


def test_extract_self_contact_ok():
    assert extract_self_contact(
        _FakeMc({"name": "Node1", "public_key": "abc123"})
    ) == ("Node1", "abc123")


def test_extract_self_contact_defaults():
    assert extract_self_contact(_FakeMc({})) == ("BrickMesh", "")
    assert extract_self_contact(_FakeMc({"public_key": "k"})) == ("BrickMesh", "k")
    assert extract_self_contact(
        _FakeMc({"name": "X", "public_key": "k"}), default_name="Dflt"
    ) == ("X", "k")


def test_build_qr_matrix():
    if importlib.util.find_spec("qrcode") is None:
        try:
            build_qr_matrix("Node1", "abc123")
        except ImportError:
            return
        raise AssertionError("expected ImportError when qrcode is missing")
    matrix = build_qr_matrix("Node1", "abc123")
    assert isinstance(matrix, list) and len(matrix) > 0
    assert all(isinstance(row, list) and len(row) == len(matrix[0]) for row in matrix)
    assert all(cell in (True, False, 0, 1) for row in matrix for cell in row)
    # Ten sam kontakt daje tę samą macierz (determinizm).
    assert build_qr_matrix("Node1", "abc123") == matrix
    assert build_qr_matrix("Inny", "zzz") != matrix
