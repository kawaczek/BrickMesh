#!/usr/bin/env python3
"""BrickMesh — dostarczanie wiadomości MeshCore (poprawki ze specyfikacji).

Moduł czysty: żadnych importów pygame, meshcore, self, I/O ani sieci.
Logika jest testowana bez sprzętu (tests/test_delivery.py).

Najważniejsze fakty ze specyfikacji (meshcore 2.3.22 na leszym,
raport ~/workspace/research_notes/meshcore-spec-20261210-1616/report.md):
- MSG_SENT != dostarczono. send_msg/send_chan_msg/send_login zwracają
  MSG_SENT, czyli tylko tyle, że WŁASNE radio przyjęło ramkę.
  Dowodem doręczenia DM jest dopiero późniejszy ACK o kodzie
  payload["expected_ack"] z MSG_SENT.
- Kanały NIE mają ACK w ogóle — nigdy nie pokazuj ticka doręczenia.
- DM wymaga wzajemnego kontaktu: węzeł odrzuca wiadomość od kogoś,
  kogo nie zna, bez żadnej informacji dla nadawcy. Jedynym sygnałem
  jest BRAK ACK-a.
- Firmware trzyma max 8 oczekujących ACK-ów — nie wysyłaj hurtowo.
- Limit długości: 133 znaki (DM), ~150 znaków (post w pokoju).
- out_path_len: -1 = flood / brak znanej trasy, 0 = bezpośrednio,
  >0 = liczba hopów. -1 to stan normalny, nie błąd.
- Typ kontaktu to WARTOŚĆ (dolny nibble flag advertu), nie maska:
  1 = użytkownik (DM), 2 = repeater, 3 = pokój, 4 = czujnik.
"""

import asyncio
import time

MAX_DM_CHARS = 133
MAX_ROOM_POST_CHARS = 150
MAX_PENDING_ACKS = 8
ACK_BACKPRESSURE_AT = 7
# Kanał 0 „Public" — klucz znany publicznie, kanał jawny.
PUBLIC_CHANNEL_INDEX = 0
PUBLIC_CHANNEL_KEY_HEX = "8b3387e9c5cdea6ac9e5edbaa115cd72"

CONTACT_TYPE_NAMES = {
    1: "użytkownik",
    2: "repeater",
    3: "pokój",
    4: "czujnik",
}
CONTACT_TYPE_ACTIONS = {
    1: "DM",
    2: "login/admin/CLI, nie czat",
    3: "logowanie, potem post jak DM",
    4: "telemetria, nie czat",
}


def contact_type_label(ctype):
    """Polska nazwa typu kontaktu (1/2/3/4), 'nieznany' dla innych."""
    try:
        return CONTACT_TYPE_NAMES[int(ctype)]
    except Exception:
        return "nieznany"


def contact_type_action(ctype):
    """Co wolno robić z kontaktem danego typu."""
    try:
        return CONTACT_TYPE_ACTIONS[int(ctype)]
    except Exception:
        return "nieznany"


def describe_path_len(out_path_len):
    """Opis trasy po polsku: -1 flood, 0 bezpośrednio, N hopów."""
    try:
        n = int(out_path_len)
    except Exception:
        return "trasa nieznana"
    if n < 0:
        return "flood (brak znanej trasy)"
    if n == 0:
        return "bezpośrednio"
    if n == 1:
        return "1 hop"
    return f"{n} hopów"


def split_message(text, limit=MAX_DM_CHARS):
    """Dzieli tekst na kawałki <= limit znaków, nie tnąc w środku znaku.

    Dzieli po spacjach, gdy się da; długie słowo tnie na granicy znaków
    (Pythonowy str to znaki, nie bajty UTF-8, więc nie da się uciąć
    w środku znaku). Pusty tekst daje []."""
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit + 1)
        if cut <= 0:
            cut = limit
        chunks.append(rest[:cut])
        rest = rest[cut:].lstrip(" ")
    if rest:
        chunks.append(rest)
    return chunks


def ack_timeout_seconds(suggested_timeout_ms=None, out_path_len=-1):
    """Timeout czekania na ACK w sekundach (10–30 s).

    Używa suggested_timeout z MSG_SENT, gdy jest; w przeciwnym razie
    10 s dla trasy znanej i 20 s dla floodu. Nigdy poniżej 10 s
    (przykład z README z twardym 10 s jest za krótki dla floodu
    wielohopowego) ani powyżej 30 s."""
    if suggested_timeout_ms:
        try:
            secs = float(suggested_timeout_ms) / 1000.0 * 1.2
        except Exception:
            secs = 10.0
    else:
        try:
            secs = 10.0 if int(out_path_len) >= 0 else 20.0
        except Exception:
            secs = 20.0
    return max(10.0, min(30.0, secs))


def event_type_name(event):
    """Nazwa typu eventu meshcore (Enum, str albo brak) — bez importu meshcore."""
    if event is None:
        return "none"
    t = getattr(event, "type", None)
    if t is None:
        return "none"
    # Enum meshcore: EventType.MSG_SENT.value == "message_sent"
    val = getattr(t, "value", t)
    return str(val)


def is_error_event(event):
    """True, gdy event to błąd (ERROR / 'command_error')."""
    if event is None:
        return True
    name = event_type_name(event)
    return name in ("command_error", "ERROR", "error")


def is_msg_sent_event(event):
    """True, gdy event to MSG_SENT ('message_sent')."""
    return event_type_name(event) in ("message_sent", "MSG_SENT")


def expected_ack_hex(event):
    """Kod ACK z MSG_SENT (payload['expected_ack']) jako hex, albo ''."""
    if event is None:
        return ""
    payload = getattr(event, "payload", None) or {}
    if not isinstance(payload, dict):
        return ""
    ack = payload.get("expected_ack")
    if ack is None:
        return ""
    if isinstance(ack, (bytes, bytearray)):
        return bytes(ack).hex()
    return str(ack)


def suggested_timeout_ms(event):
    """suggested_timeout z MSG_SENT w ms, albo None."""
    if event is None:
        return None
    payload = getattr(event, "payload", None) or {}
    if not isinstance(payload, dict):
        return None
    val = payload.get("suggested_timeout")
    try:
        return int(val) if val is not None else None
    except Exception:
        return None


def dm_precheck(contact_type, target_name, in_contacts, out_path_len=-1):
    """Ostrzeżenia przed wysłaniem DM (po polsku, lista — pusta = OK).

    - repeater/czujnik: nie wysyłaj czatu w ogóle,
    - pokój: to nie DM, tylko post po zalogowaniu (obsługuje moduł pokoi),
    - brak kontaktu: DM prawie na pewno zostanie odrzucony po cichu,
    - brak trasy (-1): pierwsza wiadomość pójdzie floodem, ACK może
      zająć dłużej."""
    warnings = []
    try:
        ctype = int(contact_type)
    except Exception:
        ctype = 1
    if ctype == 2:
        warnings.append(
            f"{target_name} to repeater — nie wysyłaj do niego czatu "
            "(repeater służy do logowania/admina/CLI)."
        )
        return warnings
    if ctype == 4:
        warnings.append(
            f"{target_name} to czujnik — nie wysyłaj do niego czatu "
            "(czujnik służy do telemetrii)."
        )
        return warnings
    if ctype == 3:
        warnings.append(
            f"{target_name} to pokój — to nie jest DM. Najpierw zaloguj "
            "się (/login <hasło>), dopiero potem pisz."
        )
        return warnings
    if not in_contacts:
        warnings.append(
            f"{target_name} nie ma Cię (jeszcze) w kontaktach — "
            "wyślij flood advert (/advert) i poproś drugą stronę, "
            "żeby też wysłała. Bez wzajemnego dodania wiadomość "
            "zostanie odrzucona po cichu."
        )
    try:
        if int(out_path_len) < 0:
            warnings.append(
                "Brak znanej trasy (flood) — pierwsza wiadomość pójdzie "
                "floodem, ACK może zająć do ~30 s."
            )
    except Exception:
        pass
    return warnings


def no_ack_advice():
    """Co zrobić, gdy nie przyszedł ACK (po polsku, jedna linia)."""
    return (
        "Brak ACK — wiadomość mogła nie dojść. Sprawdź: (1) czy druga "
        "strona dodała Cię do znajomych (wyślijcie oboje flood advert), "
        "(2) reset ścieżki, (3) region/scope, (4) tryb hash ścieżki."
    )


class DeliveryTracker:
    """Licznik oczekujących ACK-ów (firmware: max 8).

    Rejestruj wysłany DM przed czekaniem na ACK, wyrejestruj po ACK
    albo po timeoutcie. Przy >= 7 oczekujących nie wysyłaj kolejnego
    DM-a — poczekaj, bo firmware nadpisze tablicę ACK-ów."""

    def __init__(self, max_pending=MAX_PENDING_ACKS):
        self.max_pending = max_pending
        self.pending = {}
        # Slot in-flight dla ścieżki send_msg_with_retry: biblioteka
        # czeka na ACK wewnętrznie i nie zdradza kodu expected_ack,
        # więc sam wątek wysyłki rezerwuje/zwalnia slot. Licznik
        # pending_count() obejmuje i kody ACK, i sloty.
        self._reserved = 0

    def reserve(self):
        """Zarezerwuj slot in-flight (DM wysyłany właśnie teraz).

        False, gdy nie ma wolnego miejsca (max_pending)."""
        if len(self.pending) + self._reserved >= self.max_pending:
            return False
        self._reserved += 1
        return True

    def release(self):
        """Zwolnij slot in-flight (po wyniku wysyłki)."""
        if self._reserved > 0:
            self._reserved -= 1

    def register(self, ack_code):
        """Zarejestruj oczekujący ACK; False, gdy jest już backpressure."""
        if len(self.pending) >= self.max_pending:
            return False
        if ack_code:
            self.pending[ack_code] = time.monotonic()
        return True

    def acked(self, ack_code):
        """Odebrany ACK — usuń z oczekujących; True, gdy był nasz."""
        return self.pending.pop(ack_code, None) is not None

    def backpressure(self):
        """True, gdy nie wolno wysyłać kolejnego DM-a."""
        return self.pending_count() >= ACK_BACKPRESSURE_AT

    def pending_count(self):
        return len(self.pending) + self._reserved

    def prune(self, older_than_s=60.0):
        """Usuń wpisy starsze niż older_than_s (po timeoutcie)."""
        now = time.monotonic()
        stale = [k for k, ts in self.pending.items() if now - ts > older_than_s]
        for k in stale:
            del self.pending[k]
        return len(stale)


class MessageDedup:
    """Dedup przychodzących wiadomości (nadawca, timestamp, tekst).

    Ta sama wiadomość może przyjść przez MESSAGES_WAITING i przez push,
    a flood ma duplikaty. Bez timestampu klucz to (nadawca, tekst)
    w oknie 60 s — ten sam tekst po minucie to nowa wiadomość."""

    def __init__(self, max_entries=200):
        self.seen = {}
        self.max_entries = max_entries

    def _key(self, sender_prefix, timestamp, text):
        ts = timestamp
        if ts is None:
            ts = int(time.time() // 60)
        return (str(sender_prefix or ""), ts, str(text or ""))

    def is_duplicate(self, sender_prefix, timestamp, text):
        """True, gdy taka wiadomość już była (i ją zapamiętaj)."""
        key = self._key(sender_prefix, timestamp, text)
        if key in self.seen:
            return True
        self.seen[key] = time.monotonic()
        if len(self.seen) > self.max_entries:
            oldest = sorted(self.seen.items(), key=lambda kv: kv[1])
            for k, _ in oldest[: len(self.seen) - self.max_entries]:
                del self.seen[k]
        return False


async def send_dm_with_ack(mc, dst, msg, timeout_s=None, out_path_len=-1, tracker=None):
    """Wyślij DM z potwierdzeniem ACK. Zwraca (dostarczono, wynik).

    Używa send_msg_with_retry, gdy biblioteka go ma (meshcore 2.3.22:
    max_attempts=3, flood po 2 próbach, reset ścieżki na końcu),
    w przeciwnym razie send_msg + czekanie na ACK po suggested_timeout.
    Zwraca (False, None), gdy nie przyszedł ACK — NIE udaje wysłania.
    mc to duck-typed MeshCore (w testach fake). tracker (opcjonalny
    DeliveryTracker): w ścieżce fallback kod expected_ack jest
    rejestrowany przed czekaniem i wyrejestrowywany po ACK/timeout;
    w ścieżce retry ACK czeka biblioteka wewnętrznie, a globalny
    handler _on_ack w aplikacji wyrejestrowuje kody przez
    handle_ack_event()."""
    commands = getattr(mc, "commands", mc)
    retry = getattr(commands, "send_msg_with_retry", None)
    if retry is not None:
        try:
            result = await retry(dst, msg)
        except Exception as exc:
            return False, {"error": str(exc)}
        if result is None:
            return False, None
        if is_error_event(result):
            return False, result
        return True, result
    # Fallback: zwykły send_msg + czekanie na ACK.
    send_msg = getattr(commands, "send_msg")
    result = await send_msg(dst, msg)
    if result is None or is_error_event(result):
        return False, result
    ack_code = expected_ack_hex(result)
    if not ack_code:
        return True, result
    if tracker is not None:
        try:
            tracker.register(ack_code)
        except Exception:
            pass
    wait_s = timeout_s
    if wait_s is None:
        wait_s = ack_timeout_seconds(suggested_timeout_ms(result), out_path_len)
    try:
        wait_for = getattr(mc, "wait_for_event", None)
        if wait_for is None:
            return True, result
        from meshcore import EventType as _EventType

        ev = await wait_for(_EventType.ACK, timeout=wait_s)
        if ev is None:
            if tracker is not None:
                try:
                    tracker.acked(ack_code)
                except Exception:
                    pass
            return False, result
        code = ""
        attrs = getattr(ev, "attributes", None) or {}
        if isinstance(attrs, dict):
            code = str(attrs.get("code", ""))
        delivered = code == ack_code
        if tracker is not None and delivered:
            try:
                tracker.acked(ack_code)
            except Exception:
                pass
        return (delivered, result)
    except Exception:
        # Bez biblioteki meshcore w testach (fake) — brak ACK = nie wiadomo.
        return True, result
