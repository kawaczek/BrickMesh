#!/usr/bin/env python3
"""BrickMesh — kontakty (krok 3c modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- import_contacts_file() -> parse_import_text() + build_contact_dict()
  + ensure_import_file() / load_import_contacts()
- accept_pending_contact() / reject_pending_contact()
  -> normalize_pubkey() + lookup_pending() + pending_display_name()
- export_my_contact() -> write_my_contact() (format linii
  format_contact_line() jest w brickmesh_qr.py od kroku 2)
- OSK „add_contact" / „edit_contact" -> parse_contact_line()
  + build_contact_dict() (ta sama linia „Name,64hex[,type]")

Funkcje są czyste względem UI, async i radia: parsują i walidują
dane kontaktów oraz pliki contacts_import.txt / my_contact.txt.
Wywołania async (add_contact / remove_contact / pop_pending_contact
przez run_coroutine_threadsafe) i logowanie zostają w cienkich
metodach BrickMeshApp w brickmesh.py.

Pominięte jako niewydzielalne bez zmiany zachowania:
- show_my_qr() — cała logika jest już w brickmesh_qr.py od kroku 2
  (extract_self_contact + build_qr_matrix); w brickmesh.py zostaje
  tylko przypisanie self.qr_popup, czyli stan UI.
- _on_next_contact() (handler eventu NEXT_CONTACT) i refresh_nodes()
  — odbiór kontaktów z biblioteki MeshCore, splecione z async
  i stanem aplikacji (contact_types / contact_paths).
- _toggle_manual_add_thread() — przełącznik manual_add_contacts,
  woła radio przez async; to ustawienie radia, nie kontakt.
- contact_menu w handle_action / draw — menu kontekstowe (UI).

Tylko stdlib (os) — nic, czego mogłoby nie być w Pythonie 3.12.8
na cegle (Knulli). Lekcja z kroku 2: ryzykowne importy tylko leniwe,
wewnątrz funkcji — tu nie ma żadnych.
"""

import os

from brickmesh_qr import format_contact_line

APP_DIR = os.path.dirname(os.path.abspath(__file__))
IMPORT_FILENAME = "contacts_import.txt"
EXPORT_FILENAME = "my_contact.txt"
IMPORT_HEADER = "# Format: Name,64char_hex_public_key\n"

# Domyślne pola kontaktu MeshCore — dokładnie takie, jakie
# import_contacts_file() i OSK budowały inline przed krokiem 3c.
_CONTACT_DEFAULTS = {
    "flags": 0,
    "out_path_len": 255,
    "out_path_hash_mode": 0,
    "out_path": "",
    "last_advert": 0,
    "adv_lat": 0.0,
    "adv_lon": 0.0,
}


def normalize_pubkey(pubkey):
    """Normalize a public key for dict lookup (lowercase string)."""
    return str(pubkey or "").lower()


def is_valid_pubkey(pk):
    """A usable public key is a string of at least 64 chars.

    Tyle sprawdzał oryginalny kod (len(parts[1]) >= 64) — bez
    walidacji hex, żeby nie odrzucać niczego, co wcześniej przechodziło.
    """
    return isinstance(pk, str) and len(pk) >= 64


def build_contact_dict(name, pk, ctype=1):
    """Build a MeshCore contact dict from name, public key and type.

    Name is truncated to 31 chars — exactly what import, OSK
    add_contact and OSK edit_contact did inline before step 3c.
    """
    c = {
        "public_key": pk,
        "type": ctype,
        "adv_name": name[:31],
    }
    c.update(_CONTACT_DEFAULTS)
    return c


def parse_contact_line(line):
    """Parse one 'Name,64hex[,type]' line into a contact dict or None.

    Separatorem może być przecinek albo średnik (jak w imporcie
    i w OSK). Nazwa ucinana do 31 znaków, klucz do 64 i mały
    literami, typ domyślnie 1 (Chat). Nieprawidłowa linia -> None.
    """
    parts = [p.strip() for p in str(line).replace(";", ",").split(",")]
    if len(parts) < 2 or not is_valid_pubkey(parts[1]):
        return None
    nm = parts[0][:31]
    pk = parts[1][:64].lower()
    ctype = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
    return build_contact_dict(nm, pk, ctype)


def parse_import_text(text):
    """Parse contacts_import.txt content into a list of contact dicts.

    Pomija puste linie, komentarze (# na początku) i linie
    nieprawidłowe — dokładnie tak, jak robił to import w brickmesh.py.
    """
    contacts = []
    for ln in str(text).splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        c = parse_contact_line(ln)
        if c is not None:
            contacts.append(c)
    return contacts


def ensure_import_file(path=None):
    """Create an empty contacts_import.txt if missing; True if created."""
    path = os.path.join(APP_DIR, IMPORT_FILENAME) if path is None else path
    if os.path.exists(path):
        return False
    with open(path, "w", encoding="utf-8") as f:
        f.write(IMPORT_HEADER)
    return True


def load_import_contacts(path=None):
    """Load and parse contacts_import.txt into a list of contact dicts."""
    path = os.path.join(APP_DIR, IMPORT_FILENAME) if path is None else path
    with open(path, "r", encoding="utf-8") as f:
        return parse_import_text(f.read())


def lookup_pending(pending, pubkey):
    """Look up a pending contact by public key.

    Returns (key, contact-or-None); key to znormalizowany klucz,
    którego używają accept/reject do logów i pop_pending_contact.
    """
    key = normalize_pubkey(pubkey)
    contact = pending.get(key) if isinstance(pending, dict) else None
    return key, contact


def pending_display_name(contact, key):
    """Display name for a pending contact (adv_name or key prefix)."""
    if isinstance(contact, dict):
        return contact.get("adv_name", key[:8])
    return key[:8]


def write_my_contact(path, name, pk):
    """Write one 'name,public_key' line to my_contact.txt."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(format_contact_line(name, pk))
