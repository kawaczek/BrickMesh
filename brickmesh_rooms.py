#!/usr/bin/env python3
"""BrickMesh — pokoje MeshCore (logowanie, hasła, uprawnienia).

Moduł czysty: żadnych importów pygame, meshcore, self ani sieci.
Stan logowania i hasła są tu, logika jest testowana bez sprzętu
(tests/test_rooms.py).

Fakty ze specyfikacji (meshcore 2.3.22 na leszym):
- Pokój (typ kontaktu 3) to BBS, nie kanał: przechowuje ostatnie
  32 posty, przy logowaniu odtwarza niewidziane. Kanał 0 #Public
  to rozgłoszenie — bez logowania, bez historii, bez ACK.
- send_login() zwraca tylko MSG_SENT. Wynik przychodzi później
  jako LOGIN_SUCCESS / LOGIN_FAILED. W 2.3.22 jest też
  send_login_sync() — czeka TYLKO na LOGIN_SUCCESS i zwraca None
  przy timeoutcie LUB przy braku odpowiedzi; None NIE znaczy
  na pewno „złe hasło" (login wielohopowy może się udać mimo
  timeoutu w aplikacji).
- LOGIN_SUCCESS (reader.py w 2.3.22): payload["permissions"] (bajt),
  payload["is_admin"] = (permissions & 1) == 1, opcjonalnie
  "acl_permissions", "server_timestamp", "fw_ver_level".
  Uprawnienia: bit admina to 1; permissions == 0 traktujemy jako
  tylko-do-odczytu (nie można pisać). To jest interpretacja
  best-effort — dokładna tabela bitów nie jest w specyfikacji
  jawnie opisana, więc przy niejasnych uprawnieniach pokazujemy
  ich wartość w czacie zamiast zgadywać.
- Hasło gościa domyślnie „hello", admina „password", puste hasło
  gościa = każdy może pisać. Radio NIE pamięta haseł do pokoi
  (tylko logowanie admina trwa na serwerze po restarcie) — aplikacja
  musi je przechowywać per pokój (klucz: pełny klucz publiczny
  pokoju) i wysyłać przy każdym logowaniu.
- UWAGA o prywatności: hasła są zapisywane jawnym tekstem w pliku
  room_passwords.json, tak jak inne ustawienia BrickMesh
  (settings.json, ble_config.json). Nie wpisuj tu hasła admina,
  jeśli nie musisz — wystarczy hasło gościa.
- Logowanie do pokoju A nie dotyczy pokoju B ani kanałów.
"""

import json
import os

DEFAULT_GUEST_PASSWORD = "hello"
DEFAULT_ADMIN_PASSWORD = "password"


def parse_login_success(payload):
    """Parsuj payload LOGIN_SUCCESS -> (can_write, is_admin, permissions).

    can_write: False, gdy permissions == 0 (tylko do odczytu) albo
    acl_permissions == 0, gdy to pole jest obecne. W pozostałych
    przypadkach True (admin lub gość z prawem pisania)."""
    if not isinstance(payload, dict):
        return True, False, None
    perms = payload.get("permissions")
    is_admin = bool(payload.get("is_admin"))
    if perms is None:
        acl = payload.get("acl_permissions")
        if acl is not None:
            try:
                return int(acl) != 0, is_admin, None
            except Exception:
                pass
        return True, is_admin, None
    try:
        perms_i = int(perms)
    except Exception:
        return True, is_admin, perms
    if perms_i == 0:
        return False, is_admin, perms_i
    acl = payload.get("acl_permissions")
    if acl is not None:
        try:
            if int(acl) == 0:
                return False, is_admin, perms_i
        except Exception:
            pass
    return True, is_admin, perms_i


class RoomLoginState:
    """Stan zalogowania do pokoi: pubkey pokoju -> sesja.

    Sesja: {"logged_in": bool, "can_write": bool, "is_admin": bool,
    "permissions": int|None, "outcome": "success"|"failed"|"timeout"|None}"""

    def __init__(self):
        self.rooms = {}

    def _key(self, pubkey):
        return str(pubkey or "").lower()

    def mark_success(self, pubkey, payload=None):
        can_write, is_admin, perms = parse_login_success(payload or {})
        self.rooms[self._key(pubkey)] = {
            "logged_in": True,
            "can_write": can_write,
            "is_admin": is_admin,
            "permissions": perms,
            "outcome": "success",
        }
        return self.rooms[self._key(pubkey)]

    def mark_failed(self, pubkey):
        self.rooms[self._key(pubkey)] = {
            "logged_in": False,
            "can_write": False,
            "is_admin": False,
            "permissions": None,
            "outcome": "failed",
        }
        return self.rooms[self._key(pubkey)]

    def mark_timeout(self, pubkey):
        # Timeout != pewna porażka: login mógł się udać, a odpowiedź
        # nie zdążyła wrócić (wiele hopów). Nie kasujemy ewentualnej
        # wcześniejszej sesji, tylko oznaczamy wynik.
        prev = self.rooms.get(self._key(pubkey), {})
        self.rooms[self._key(pubkey)] = {
            "logged_in": bool(prev.get("logged_in")),
            "can_write": bool(prev.get("can_write")),
            "is_admin": bool(prev.get("is_admin")),
            "permissions": prev.get("permissions"),
            "outcome": "timeout",
        }
        return self.rooms[self._key(pubkey)]

    def logout(self, pubkey):
        self.rooms.pop(self._key(pubkey), None)

    def is_logged_in(self, pubkey):
        return bool(self.rooms.get(self._key(pubkey), {}).get("logged_in"))

    def can_write(self, pubkey):
        return bool(self.rooms.get(self._key(pubkey), {}).get("can_write"))

    def outcome(self, pubkey):
        return self.rooms.get(self._key(pubkey), {}).get("outcome")


def room_post_precheck(state, pubkey, target_name):
    """Sprawdź, czy wolno pisać do pokoju. Zwraca ostrzeżenie albo None.

    - nie zalogowany: blokada + przypomnienie o /login,
    - zalogowany, ale tylko do odczytu: blokada + wyjaśnienie."""
    if not state.is_logged_in(pubkey):
        return (
            f"Nie jesteś zalogowany do pokoju {target_name}. "
            "Posty bez logowania nie zapisują się na serwerze. "
            "Najpierw: /login <hasło> albo wybierz „Login to Room”."
        )
    if not state.can_write(pubkey):
        return (
            f"Jesteś zalogowany do pokoju {target_name} tylko do odczytu "
            "(złe/puste hasło albo brak uprawnień). Nie możesz pisać — "
            "zaloguj się ponownie z hasłem gościa."
        )
    return None


def login_outcome_text(outcome, target_name, can_write=None, permissions=None):
    """Tekst wyniku logowania do czatu (po polsku)."""
    if outcome == "success":
        if can_write is False:
            return (
                f"[Pokój] Zalogowano do {target_name}, ale TYLKO DO ODCZYTU "
                f"(uprawnienia={permissions}). Nie możesz pisać."
            )
        if permissions is not None:
            return (
                f"[Pokój] Zalogowano do {target_name} "
                f"(uprawnienia={permissions}). Możesz pisać."
            )
        return f"[Pokój] Zalogowano do {target_name}. Możesz pisać."
    if outcome == "failed":
        return (
            f"[Pokój] Logowanie do {target_name} nieudane — złe hasło "
            "albo brak dostępu."
        )
    # timeout
    return (
        f"[Pokój] Logowanie do {target_name}: brak odpowiedzi "
        "(timeout). To NIE znaczy na pewno, że hasło jest złe — "
        "przy wielu hopach odpowiedź może się spóźnić, a logowanie "
        "mogło się udać. Poczekaj chwilę i spróbuj ponownie."
    )


class RoomPasswordStore:
    """Hasła do pokoi, per pełny klucz publiczny pokoju (plik JSON).

    Plik jest jawny (jak settings.json). Nie przechowuj hasła admina,
    jeśli wystarczy gościa."""

    def __init__(self, path=None):
        self.path = path
        self.passwords = {}
        if path:
            self.load()

    def load(self, path=None):
        p = path or self.path
        if not p or not os.path.exists(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.passwords = {str(k).lower(): str(v) for k, v in data.items()}
        except Exception:
            self.passwords = {}
        return self.passwords

    def save(self, path=None):
        p = path or self.path
        if not p:
            return False
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(self.passwords, f, indent=2)
            return True
        except Exception:
            return False

    def get(self, pubkey):
        return self.passwords.get(str(pubkey or "").lower())

    def set(self, pubkey, password):
        if not pubkey or password is None:
            return False
        self.passwords[str(pubkey).lower()] = str(password)
        return self.save()

    def forget(self, pubkey):
        self.passwords.pop(str(pubkey or "").lower(), None)
        return self.save()
