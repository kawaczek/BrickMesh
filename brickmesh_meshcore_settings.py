#!/usr/bin/env python3
"""BrickMesh — ustawienia MeshCore: region, hash ścieżki, oczekujący.

Moduł czysty: żadnych importów pygame, self, I/O ani sieci (poza
jedną funkcją async do logowania, która dostaje `mc` jako argument
i importuje `meshcore` leniwie — tylko gdy jest wołana).
Testowany bez sprzętu (tests/test_meshcore_settings.py).

Fakty sprawdzone w zainstalowanej bibliotece meshcore 2.3.22
na leszym (~/brick/Apps/BrickMesh/lib/meshcore):
- set_flood_scope(scope): scope to str "#nazwa" (klucz = SHA256("#nazwa")
  [0:16]), "" / "0" = reset do domyślnego, "*" = wymuszony brak
  scope. set_default_flood_scope(scope) zapisuje scope w radiu.
  Brak regionu = repeatery mogą odrzucać floody, a odbiór nadal
  działa — najbardziej mylący cichy błąd (odbierasz, ale nikt
  nie odpowiada).
- set_path_hash_mode(mode) jest w commands/device.py (0 = 1 bajt/hop,
  1 = 2 bajty, 2 = 3 bajty). Repeatery na firmware <=1.13 odrzucają
  po cichu pakiety 2- i 3-bajtowe. Domyślnie 0.
- Oczekujący: MeshCore._pending_contacts (dict klucz publiczny ->
  kontakt), zapełniane przy NEW_CONTACT, gdy manual_add_contacts
  jest włączone. Akceptacja = commands.add_contact(kontakt) +
  pop_pending_contact(klucz). Odrzucenie = samo pop (kontakt
  nie jest jeszcze kontaktem, nie ma czego usuwać z radia).
- LOGIN_FAILED istnieje: PacketType 0x86, EventType "login_failed",
  reader.py wysyła event z atrybutem pubkey_prefix (pierwsze
  6 bajtów klucza, hex). ALE send_login_sync() w 2.3.22 czeka
  TYLKO na LOGIN_SUCCESS — złe hasło wygląda jak timeout.
  Dlatego login_with_failed_detection() poniżej subskrybuje
  OBA eventy ZANIM wyśle login (inaczej odpowiedź mogłaby
  przyjść przed subskrypcją i przepaść).
- Ramka logowania w 2.3.22: b"\\x1a" + klucz(32B) + hasło — BEZ
  końcowego 0x00, na którym polega parser firmware (doc Fox).
  To błąd BIBLIOTEKI, nie BrickMesh — patch jest osobno w pliku
  PATCH-meshcore-2.3.22-login-nul.patch, BrickMesh go NIE stosuje
  sam. Logowanie może działać mimo tego (zależy od firmware),
  ale przy problemach z loginem to pierwsze miejsce do sprawdzenia.
- ACK: EventType.ACK, kod w payload/attributes "code" (bytes albo
  hex). DeliveryTracker.acked(kod) usuwa oczekujący ACK.
"""

import asyncio

# --- Region / flood scope -------------------------------------------------

MAX_SCOPE_NAME_BYTES = 30  # set_default_flood_scope: nazwa < 31 bajtów


def normalize_flood_scope(value):
    """Normalizuj region wpisany przez użytkownika -> "" albo "#nazwa".

    "" / brak / "0" / "*" (gwiazdka = wymuszony brak scope w bibliotece)
    oznaczają brak regionu. Nazwa bez # dostaje # na początku.
    Za długa nazwa (>30 bajtów) jest odrzucana (zwraca None)."""
    if value is None:
        return ""
    s = str(value).strip()
    if s in ("", "0", "None", "*"):
        return ""
    if s.startswith("#"):
        name = s
    else:
        name = "#" + s
    if len(name.encode("utf-8")) > MAX_SCOPE_NAME_BYTES + 1:
        return None
    if any(ch.isspace() for ch in name):
        return None
    return name


def flood_scope_explanation(scope):
    """Wyjaśnienie po polsku, co znaczy ustawiony (albo brak) regionu."""
    if not scope:
        return (
            "Brak regionu: Twoje floody (pierwsze DM-y, advert) mogą być "
            "odrzucane przez repeatery, a Ty nadal będziesz odbierać "
            "wszystko — wygląda jak „nikt nie odpowiada”. Ustaw region, "
            "jeśli Twoja sieć go używa (np. #gorzow)."
        )
    return (
        f"Region {scope}: floody idą z tym scope. Repeatery bez tego "
        "regionu ich nie puszczą dalej. Puste pole = brak regionu."
    )


# --- Tryb hash ścieżki ----------------------------------------------------

PATH_HASH_MODES = {
    0: "1 bajt/hop (domyślny)",
    1: "2 bajty/hop",
    2: "3 bajty/hop",
}


def path_hash_label(mode):
    """Etykieta trybu hash ścieżki (0/1/2), 'nieznany' dla innych."""
    try:
        return PATH_HASH_MODES[int(mode)]
    except Exception:
        return "nieznany"


def path_hash_warning(mode):
    """Ostrzeżenie dla trybu 1/2, None dla trybu 0."""
    try:
        m = int(mode)
    except Exception:
        return None
    if m in (1, 2):
        return (
            "Uwaga: repeatery na firmware <=1.13 odrzucają po cichu "
            "pakiety 2- i 3-bajtowe. Jeśli wiadomości przestaną dochodzić, "
            "wróć do 1 bajta."
        )
    return None


def next_path_hash_mode(mode):
    """Następny tryb hash ścieżki: 0 -> 1 -> 2 -> 0."""
    try:
        return (int(mode) + 1) % 3
    except Exception:
        return 0


# --- Oczekujący kontakty --------------------------------------------------

def normalize_pending_contact(contact):
    """Kontakt oczekujący (dict z biblioteki) -> czysty dict do UI.

    Zwraca None, gdy nie ma klucza publicznego. Pola: pubkey (pełny,
    małe litery), name, type (int, domyślnie 1), last_advert."""
    if not isinstance(contact, dict):
        return None
    pk = contact.get("public_key") or contact.get("pubkey") or ""
    pk = str(pk).strip().lower()
    if not pk:
        return None
    name = contact.get("adv_name") or contact.get("name") or pk[:8]
    try:
        ctype = int(contact.get("type", 1) or 1)
    except Exception:
        ctype = 1
    try:
        last = int(contact.get("last_advert") or contact.get("lastmod") or 0)
    except Exception:
        last = 0
    return {"pubkey": pk, "name": str(name), "type": ctype, "last_advert": last}


def pending_contacts_list(pending):
    """Dict oczekujących (klucz -> kontakt) -> posortowana lista.

    Sortowanie po nazwie, bez rozróżniania wielkości liter.
    Nieprawidłowe wpisy są pomijane."""
    if not isinstance(pending, dict):
        return []
    out = []
    for _k, c in pending.items():
        norm = normalize_pending_contact(c)
        if norm is not None:
            out.append(norm)
    out.sort(key=lambda c: c["name"].lower())
    return out


def pending_contact_label(contact):
    """Etykieta wiersza oczekującego: 'Nazwa (ab12cd) — typ'."""
    norm = normalize_pending_contact(contact)
    if norm is None:
        return "?"
    from brickmesh_delivery import contact_type_label

    return (
        f"{norm['name']} ({norm['pubkey'][:6]}) — "
        f"{contact_type_label(norm['type'])}"
    )


# --- ACK: wyciąganie kodu z eventu ----------------------------------------

def ack_code_from_event(event):
    """Kod ACK z eventu (payload/attributes 'code') jako hex, albo ''.

    Kod może być bytes (hex), str (już hex) albo brak. Bez importu
    meshcore — działa na duck-typed eventach i w testach."""
    if event is None:
        return ""
    code = None
    for container in (getattr(event, "payload", None), getattr(event, "attributes", None)):
        if isinstance(container, dict) and container.get("code") is not None:
            code = container.get("code")
            break
    if code is None:
        return ""
    if isinstance(code, (bytes, bytearray)):
        return bytes(code).hex()
    return str(code).strip().lower()


def handle_ack_event(tracker, event):
    """Podpięcie DeliveryTracker do prawdziwego eventu ACK.

    Wyciąga kod z eventu i wyrejestrowuje go z trackera.
    Zwraca True, gdy kod był nasz (oczekujący ACK)."""
    if tracker is None:
        return False
    code = ack_code_from_event(event)
    if not code:
        return False
    try:
        return bool(tracker.acked(code))
    except Exception:
        return False


# --- Logowanie: sukces / złe hasło / timeout ------------------------------

def classify_login_event(event_type_name, payload=None):
    """Klasyfikuj event logowania -> 'success' / 'failed' / None.

    event_type_name: wartość EventType (Enum, str). None, gdy to
    żaden z eventów logowania."""
    if event_type_name is None:
        return None
    val = getattr(event_type_name, "value", event_type_name)
    name = str(val).strip().lower()
    if name in ("login_success", "login_succes"):
        return "success"
    if name in ("login_failed", "login_fail"):
        return "failed"
    return None


async def login_with_failed_detection(mc, target_id, pwd, timeout_s=12):
    """Zaloguj do pokoju, rozróżniając sukces / złe hasło / timeout.

    Subskrybuje LOGIN_SUCCESS i LOGIN_FAILED ZANIM wyśle login
    (send_login), żeby odpowiedź nie przepadła. Zwraca:
    ("success", payload), ("failed", payload) albo ("timeout", None).
    Rzuca wyjątek, gdy biblioteka nie ma EventType albo subskrypcji
    — wołający ma wtedy wrócić do send_login_sync (stara ścieżka:
    None = timeout, bez rozróżnienia złego hasła).
    Dopasowanie po pubkey_prefix (pierwsze 12 znaków hex klucza):
    logowania są w BrickMesh serializowane, więc jedna para
    subskrypcji na raz jest bezpieczna; event dla innego pokoju
    jest ignorowany."""
    from meshcore import EventType

    prefix = str(target_id or "").strip().lower()[:12]
    result = {}
    done = asyncio.Event()

    def _prefix_of(ev):
        for container in (getattr(ev, "attributes", None), getattr(ev, "payload", None)):
            if isinstance(container, dict):
                v = container.get("pubkey_prefix")
                if v:
                    return str(v).strip().lower()
        return ""

    def _on_success(ev):
        if prefix and _prefix_of(ev) and _prefix_of(ev) != prefix:
            return
        if "outcome" not in result:
            result["outcome"] = "success"
            result["payload"] = getattr(ev, "payload", None) or {}
            done.set()

    def _on_failed(ev):
        if prefix and _prefix_of(ev) and _prefix_of(ev) != prefix:
            return
        if "outcome" not in result:
            result["outcome"] = "failed"
            result["payload"] = getattr(ev, "payload", None) or {}
            done.set()

    sub_ok = mc.subscribe(EventType.LOGIN_SUCCESS, _on_success)
    sub_fail = mc.subscribe(EventType.LOGIN_FAILED, _on_failed)
    try:
        sent = await mc.commands.send_login(target_id, pwd or "")
        # send_login zwraca MSG_SENT albo ERROR; błąd wysyłki to
        # porażka logowania, nie timeout.
        try:
            from brickmesh_delivery import is_error_event

            if is_error_event(sent):
                return "failed", None
        except Exception:
            pass
        try:
            await asyncio.wait_for(done.wait(), timeout=timeout_s)
        except asyncio.TimeoutError:
            return "timeout", None
        return result.get("outcome", "timeout"), result.get("payload")
    finally:
        for sub in (sub_ok, sub_fail):
            try:
                if sub is not None:
                    if hasattr(sub, "unsubscribe"):
                        sub.unsubscribe()
                    elif hasattr(mc, "unsubscribe"):
                        mc.unsubscribe(sub)
            except Exception:
                pass
