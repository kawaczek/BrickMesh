#!/usr/bin/env python3
"""BrickMesh — QR code i eksport własnego kontaktu (krok 2 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- export_my_contact() -> format_contact_line() + extract_self_contact()
- show_my_qr() -> contact_payload() + extract_self_contact()
  + build_qr_matrix()

Moduł nie używa pygame ani stanu aplikacji — pracuje na nazwie
i kluczu publicznym węzła. Strażnik „połącz się najpierw" jest
wspólny dla obu metod (extract_self_contact zwraca None, gdy
obiekt MeshCore nie ma słownika self_info).

Przeniesione w kroku 2:
- format_contact_line() — linia „nazwa,klucz" do my_contact.txt
- contact_payload() — dane zakodowane w kodzie QR
- extract_self_contact() — (nazwa, klucz publiczny) z obiektu
  MeshCore albo None, gdy nie jest połączony
- build_qr_matrix() — macierz kodu QR (wymaga pakietu qrcode;
  ImportError, gdy go nie ma — aplikacja łapie go jako „QR error")

Nie ma tu importów pygame ani meshcore.
"""


def format_contact_line(name, pk):
    """Format one contact line for my_contact.txt: 'name,public_key'."""
    return f"{name},{pk}\n"


def contact_payload(name, pk):
    """Data encoded in the QR code: 'name,public_key'."""
    return f"{name},{pk}"


def extract_self_contact(mc, default_name="BrickMesh"):
    """Return (name, public_key) from a MeshCore object, or None.

    None means 'not connected': mc is None or its self_info is not
    a dict — exactly the guard both app methods used before.
    """
    if mc is None or not isinstance(getattr(mc, "self_info", None), dict):
        return None
    info = mc.self_info
    return (info.get("name", default_name), info.get("public_key", ""))


def build_qr_matrix(name, pk):
    """Build a QR code matrix for the contact payload.

    Raises ImportError when the `qrcode` package is missing.
    """
    import qrcode

    qr = qrcode.QRCode(version=None, border=2, box_size=1)
    qr.add_data(contact_payload(name, pk))
    qr.make(fit=True)
    return qr.get_matrix()
