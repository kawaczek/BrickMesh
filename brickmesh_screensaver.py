#!/usr/bin/env python3
"""BrickMesh — wygaszacz ekranu (tryb ciemny, radio dalej działa).

Ekran ciemny i brak podświetlenia, a aplikacja dalej pracuje: pętla
główna, odbiór wiadomości, radio i logi nie są wstrzymywane. Nowa
wiadomość / DM nie budzi ekranu — tylko licznik nieprzeczytanych
(unread_dm) rośnie, jak dotąd.

Podświetlenie: standardowe ABI Linuksa, /sys/class/backlight/*/brightness
(0..max_brightness) + bl_power (FB_BLANK_POWERDOWN=4). Dokładna nazwa
urządzenia na Trimui Brick / Knulli nie jest udokumentowana, więc
kontroler szuka pierwszego pliku brightness pod /sys/class/backlight
i, zapasowo, pod /sys/class/leds/*backlight*. Gdy sysfs nie istnieje
albo nie da się go zapisać (np. brak uprawnień — plik brightness
domyślnie jest tylko dla roota), wygaszacz działa jako sam czarny
ekran (pygame fill black, bez rysowania UI), a brak dostępu do
podświetlenia jest logowany przy wejściu w tryb.

Tylko stdlib (glob, os, time) — nic, czego mogłoby nie być w Pythonie
3.12.8 na cegle (Knulli). Ścieżki sysfs i zegar są wstrzykiwane,
żeby dało się testować na katalogach tymczasowych, nigdy na
prawdziwym sysfs.
"""

import glob
import os
import time

# Dozwolone czasy bezczynności przed wygaszeniem (sekundy); 0 = nigdy.
SCREENSAVER_TIMEOUTS = (30, 60, 120, 300, 600, 0)
DEFAULT_SCREENSAVER_TIMEOUT = 60

# FB_BLANK_POWERDOWN z fb.h — wyłączenie podświetlenia przez bl_power.
BL_POWER_OFF = 4
BL_POWER_ON = 0


def normalize_screensaver_timeout(value, default=DEFAULT_SCREENSAVER_TIMEOUT):
    """Znormalizuj czas wygaszacza do jednej z dozwolonych wartości."""
    try:
        v = int(value)
    except Exception:
        return default
    if v in SCREENSAVER_TIMEOUTS:
        return v
    return default


def next_screensaver_timeout(current):
    """Następny czas wygaszacza w cyklu 30 s -> 1 min -> 2 min -> 5 min -> 10 min -> nigdy."""
    cur = normalize_screensaver_timeout(current)
    idx = SCREENSAVER_TIMEOUTS.index(cur)
    return SCREENSAVER_TIMEOUTS[(idx + 1) % len(SCREENSAVER_TIMEOUTS)]


def screensaver_timeout_label(value):
    """Etykieta czasu wygaszacza do kafelka Ustawień."""
    v = normalize_screensaver_timeout(value)
    if v == 0:
        return "Nigdy"
    if v < 60:
        return f"{v} s"
    return f"{v // 60} min"


def find_backlight_paths(backlight_base="/sys/class/backlight",
                         leds_base="/sys/class/leds"):
    """Znajdź pliki brightness/bl_power podświetlenia (lista, może pusta).

    Kolejność: najpierw /sys/class/backlight/*, potem
    /sys/class/leds/*backlight*. Wewnątrz katalogu preferowane
    nazwy z 'backlight', 'panel' albo 'lcd'.
    """
    found = []
    for pattern in (
        os.path.join(backlight_base, "*", "brightness"),
        os.path.join(leds_base, "*backlight*", "brightness"),
    ):
        for path in sorted(glob.glob(pattern)):
            if path not in found:
                found.append(path)
    return found


def _read_int(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return None


def _write_int(path, value):
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(int(value)))
        return True
    except Exception:
        return False


class BacklightController:
    """Sterowanie podświetleniem przez sysfs (z wykrywaniem ścieżki).

    turn_off() zapamiętuje bieżącą jasność i gasi podświetlenie
    (brightness=0 + bl_power=4, gdy plik istnieje); restore()
    przywraca zapamiętaną jasność i bl_power=0. Gdy sysfs nie
    istnieje albo zapis się nie uda, metody zwracają False i nic
    nie psują — wygaszacz działa wtedy jako sam czarny ekran.
    """

    def __init__(self, backlight_base="/sys/class/backlight",
                 leds_base="/sys/class/leds"):
        self._backlight_base = backlight_base
        self._leds_base = leds_base
        self._brightness_path = None
        self._bl_power_path = None
        self._searched = False
        self._saved_brightness = None

    def _find(self):
        if self._searched:
            return
        self._searched = True
        paths = find_backlight_paths(self._backlight_base, self._leds_base)
        if paths:
            self._brightness_path = paths[0]
            sibling = os.path.join(os.path.dirname(paths[0]), "bl_power")
            if os.path.exists(sibling):
                self._bl_power_path = sibling

    @property
    def available(self):
        """True, gdy znaleziono zapisywalny plik brightness."""
        self._find()
        return self._brightness_path is not None

    @property
    def brightness_path(self):
        self._find()
        return self._brightness_path

    def read(self):
        """Bieżąca jasność (int) albo None, gdy nie da się odczytać."""
        self._find()
        if self._brightness_path is None:
            return None
        return _read_int(self._brightness_path)

    def max_brightness(self):
        """Maksymalna jasność albo None."""
        self._find()
        if self._brightness_path is None:
            return None
        return _read_int(os.path.join(
            os.path.dirname(self._brightness_path), "max_brightness"))

    def set(self, value):
        """Ustaw jasność (int, przycięta do 0..max). Zwraca True/False."""
        self._find()
        if self._brightness_path is None:
            return False
        mx = self.max_brightness()
        v = max(0, int(value))
        if mx is not None:
            v = min(mx, v)
        return _write_int(self._brightness_path, v)

    def turn_off(self):
        """Zgaś podświetlenie, zapamiętując bieżącą jasność."""
        self._find()
        if self._brightness_path is None:
            return False
        if self._saved_brightness is None:
            cur = self.read()
            self._saved_brightness = cur if cur is not None else 0
        ok = self.set(0)
        if self._bl_power_path is not None:
            ok = _write_int(self._bl_power_path, BL_POWER_OFF) or ok
        return ok

    def restore(self):
        """Przywróć zapamiętaną jasność i włącz podświetlenie."""
        self._find()
        if self._brightness_path is None:
            return False
        if self._bl_power_path is not None:
            _write_int(self._bl_power_path, BL_POWER_ON)
        saved = self._saved_brightness
        if saved is None:
            saved = self.max_brightness() or 0
        ok = self.set(saved)
        self._saved_brightness = None
        return ok


class ScreensaverState:
    """Stan wygaszacza: bezczynność, wejście, wyjście.

    Pętla główna aplikacji działa dalej — ten stan tylko mówi,
    czy rysować czarny ekran i czy podświetlenie jest zgaszone.
    """

    def __init__(self, timeout=DEFAULT_SCREENSAVER_TIMEOUT,
                 clock=None, backlight=None):
        self.timeout = normalize_screensaver_timeout(timeout)
        self._clock = clock if clock is not None else time.monotonic
        self._backlight = backlight if backlight is not None else BacklightController()
        self.active = False
        self.last_activity = self._clock()
        # True, gdy przy wejściu udało się zgasić podświetlenie
        # przez sysfs; False = tylko czarny ekran (brak dostępu).
        self.backlight_off = False

    def note_activity(self, now=None):
        """Zanotuj aktywność użytkownika (dowolny przycisk / D-pad)."""
        self.last_activity = self._clock() if now is None else now

    def idle_seconds(self, now=None):
        """Sekundy od ostatniej aktywności."""
        now = self._clock() if now is None else now
        return max(0.0, now - self.last_activity)

    def should_enter(self, now=None):
        """Czy pora wygasić ekran (nieaktywny + timeout minął)?"""
        if self.active or self.timeout <= 0:
            return False
        return self.idle_seconds(now) >= self.timeout

    def enter(self):
        """Wygasz: czarny ekran + gaś podświetlenie. Zwraca True."""
        if self.active:
            return True
        self.active = True
        self.backlight_off = bool(self._backlight.turn_off())
        return True

    def exit(self):
        """Obudź: przywróć podświetlenie, wróć do UI. Zwraca True."""
        if not self.active:
            return True
        self.active = False
        self._backlight.restore()
        self.backlight_off = False
        self.note_activity()
        return True
