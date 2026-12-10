# Patch: meshcore 2.3.22 — brakujący końcowy 0x00 w ramce logowania

> ⚠️ To jest patch do **biblioteki `meshcore`**, NIE do BrickMesh.
> BrickMesh go **nie stosuje sam** i nie patchuje biblioteki z aplikacji.
> Plik jest tu tylko po to, żeby poprawka podróżowała razem z kodem
> i żeby było wiadomo, co i jak zastosować.

## Co jest nie tak (sprawdzone na leszym, 2026-12-10)

W zainstalowanej bibliotece `meshcore` 2.3.22
(`~/brick/Apps/BrickMesh/lib/meshcore/commands/messaging.py`,
funkcja `_send_login_raw`):

```python
data = b"\x1a" + dst_bytes + pwd.encode("utf-8")
```

Ramka logowania (komenda `0x1A`) to: `[0x1A][klucz pokoju 32 B][hasło UTF-8][0x00]`.
Końcowego bajtu `0x00` **brakuje**. Dokumentacja protokołu (MeshCore Fox,
`docs/project/protocol-wire.md`) mówi, że parser firmware polega na tym
bajcie NUL przy odczycie hasła. Bez niego logowanie może się nie udać
albo zachowywać losowo — zależnie od firmware serwera pokoju.

## Drugi, osobny błąd w tej samej funkcji (NIE wymaga patcha biblioteki)

`send_login_sync()` w 2.3.22 czeka **tylko** na `LOGIN_SUCCESS`.
`LOGIN_FAILED` (0x86, event `login_failed`) jest przez bibliotekę
poprawnie odbierany, ale `send_login_sync` go ignoruje — złe hasło
wygląda więc jak timeout. BrickMesh obchodzi to w aplikacji
(`brickmesh_meshcore_settings.login_with_failed_detection`:
subskrybuje OBA eventy przed wysłaniem loginu), więc tego nie trzeba
łatać w bibliotece.

## Jak zastosować patch (tylko ręcznie, na kopii biblioteki)

1. Zrób kopię zapasową pliku:
   `cp lib/meshcore/commands/messaging.py lib/meshcore/commands/messaging.py.bak`
2. Zastosuj patch z katalogu BrickMesh:
   `patch -p1 -d lib < PATCH-meshcore-2.3.22-login-nul.patch`
   albo edytuj ręcznie jedną linijkę w `_send_login_raw`:
   dopisz `+ b"\x00"` na końcu `data = ...`.
3. Sprawdź, czy plik się kompiluje:
   `python3 -m py_compile lib/meshcore/commands/messaging.py`
4. Przetestuj na prawdziwym pokoju: logowanie hasłem gościa
   (powinno działać pisanie) i złym hasłem (powinien przyjść
   komunikat „złe hasło”, a nie cisza/timeout).

## Czego NIE robić

- Nie wgrywaj patcha „na ślepo” na Bricka bez testu logowania.
- Nie edytuj biblioteki z poziomu BrickMesh — patch jest świadomie
  osobnym plikiem, żeby nie psuć działającej instalacji.
- Docelowo poprawka powinna trafić do upstream `meshcore_py`
  (zgłoszenie / PR), a nie żyć jako lokalny patch.

## Status

- **Nieprzetestowany na sprzęcie** (stan na 2026-12-10): na leszym
  nie ma radia, a Brick był niedostępny. Logowanie do pokoju
  z drugim radiem XIAO pokaże, czy brak NUL-a rzeczywiście psuje
  login, czy firmware radzi sobie bez niego.
- Jeśli testy pokażą, że login działa bez patcha, patch zostaje
  tylko jako dokumentacja i NIE należy go stosować.
