"""Testy jednostkowe dla brickmesh_contacts.py (krok 3c modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Pliki contacts_import.txt / my_contact.txt są testowane na plikach
tymczasowych (tempfile), nigdy na prawdziwych plikach aplikacji.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_contacts.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_contacts import (
    build_contact_dict,
    ensure_import_file,
    is_valid_pubkey,
    load_import_contacts,
    lookup_pending,
    normalize_pubkey,
    parse_contact_line,
    parse_import_text,
    pending_display_name,
    write_my_contact,
)

KEY = "a" * 64
KEY_UPPER = "A" * 64
KEY2 = "b" * 64


def test_normalize_pubkey():
    assert normalize_pubkey("AbC123") == "abc123"
    assert normalize_pubkey(None) == ""
    assert normalize_pubkey("") == ""


def test_is_valid_pubkey():
    assert is_valid_pubkey(KEY) is True
    assert is_valid_pubkey("a" * 65) is True  # dłuższy też przechodził
    assert is_valid_pubkey("a" * 63) is False
    assert is_valid_pubkey("") is False
    assert is_valid_pubkey(None) is False
    # Bez walidacji hex — jak w oryginalnym kodzie.
    assert is_valid_pubkey("z" * 64) is True


def test_build_contact_dict_defaults():
    c = build_contact_dict("Node1", KEY)
    assert c == {
        "public_key": KEY,
        "type": 1,
        "flags": 0,
        "out_path_len": 255,
        "out_path_hash_mode": 0,
        "out_path": "",
        "adv_name": "Node1",
        "last_advert": 0,
        "adv_lat": 0.0,
        "adv_lon": 0.0,
    }


def test_build_contact_dict_type_and_truncate():
    c = build_contact_dict("N" * 40, KEY, ctype=3)
    assert c["type"] == 3
    assert c["adv_name"] == "N" * 31


def test_parse_contact_line_ok():
    c = parse_contact_line(f"Node1,{KEY}")
    assert c is not None
    assert c["adv_name"] == "Node1"
    assert c["public_key"] == KEY
    assert c["type"] == 1


def test_parse_contact_line_semicolon_and_type():
    c = parse_contact_line(f"Room;{KEY};3")
    assert c is not None
    assert c["type"] == 3
    # Typ nie-liczbowy -> domyślnie 1 (jak w oryginalnym kodzie).
    assert parse_contact_line(f"Node1,{KEY},x")["type"] == 1


def test_parse_contact_line_normalizes():
    c = parse_contact_line(f"  Spacje  ,  {KEY_UPPER}  ")
    assert c["adv_name"] == "Spacje"
    assert c["public_key"] == KEY
    # Nazwa i klucz ucinane, jak w oryginalnym kodzie.
    c = parse_contact_line(f"{'N' * 40},{'c' * 70}")
    assert c["adv_name"] == "N" * 31
    assert c["public_key"] == "c" * 64


def test_parse_contact_line_invalid():
    assert parse_contact_line("") is None
    assert parse_contact_line("TylkoNazwa") is None
    assert parse_contact_line(f"Node1,{'a' * 63}") is None
    assert parse_contact_line(f",{KEY}") is not None  # pusta nazwa przechodziła


def test_parse_import_text():
    text = (
        "# Format: Name,64char_hex_public_key\n"
        "\n"
        f"Node1,{KEY}\n"
        f"Room;{KEY2};3\n"
        "ZlyWierszBezKlucza\n"
        f"ZaKrotki,{'a' * 10}\n"
    )
    contacts = parse_import_text(text)
    assert len(contacts) == 2
    assert contacts[0]["adv_name"] == "Node1"
    assert contacts[1]["type"] == 3


def test_parse_import_text_real_file_shape():
    # Kształt prawdziwego contacts_import.txt z repo (komentarz
    # z typami + dwie linie kontaktów).
    with open(os.path.join(os.path.dirname(__file__), "..", "contacts_import.txt"),
              encoding="utf-8") as f:
        contacts = parse_import_text(f.read())
    assert len(contacts) == 2
    assert contacts[0]["type"] == 3
    assert contacts[1]["type"] == 1


def test_ensure_import_file():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "contacts_import.txt")
        assert ensure_import_file(path) is True
        assert os.path.exists(path)
        with open(path, encoding="utf-8") as f:
            assert f.read() == "# Format: Name,64char_hex_public_key\n"
        # Drugie wywołanie: plik istnieje, nic nie nadpisuje.
        with open(path, "a", encoding="utf-8") as f:
            f.write("Node1," + KEY + "\n")
        assert ensure_import_file(path) is False
        with open(path, encoding="utf-8") as f:
            assert "Node1" in f.read()


def test_load_import_contacts():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "contacts_import.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# komentarz\nNode1,{KEY}\n")
        contacts = load_import_contacts(path)
        assert len(contacts) == 1
        assert contacts[0]["adv_name"] == "Node1"


def test_lookup_pending():
    pending = {KEY: {"adv_name": "Oczekujacy", "public_key": KEY}}
    key, contact = lookup_pending(pending, KEY_UPPER)
    assert key == KEY
    assert contact["adv_name"] == "Oczekujacy"
    key, contact = lookup_pending(pending, "f" * 64)
    assert contact is None
    assert key == "f" * 64
    # Brak słownika / pusty klucz — jak w oryginalnym kodzie.
    assert lookup_pending(None, KEY) == (KEY, None)
    assert lookup_pending(pending, None) == ("", None)


def test_pending_display_name():
    assert pending_display_name({"adv_name": "Ola"}, "abcdef01") == "Ola"
    assert pending_display_name({}, "abcdef0123456789") == "abcdef01"
    assert pending_display_name(None, "abcdef0123456789") == "abcdef01"
    assert pending_display_name("nie-dict", "abcdef0123456789") == "abcdef01"


def test_write_my_contact():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "my_contact.txt")
        write_my_contact(path, "Node1", KEY)
        with open(path, encoding="utf-8") as f:
            assert f.read() == f"Node1,{KEY}\n"
