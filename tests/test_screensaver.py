"""Testy jednostkowe dla wygaszacza ekranu (brickmesh_screensaver.py + UI).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Odczyt/zapis sysfs jest testowany na katalogach tymczasowych
(tempfile) udających /sys/class/backlight, nigdy na prawdziwym
sysfs. Rysowanie czarnego ekranu weryfikuje osobny smoke test
na leszym (fałszywe pygame).
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_screensaver.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_screensaver import (
    SCREENSAVER_TIMEOUTS,
    BacklightController,
    ScreensaverState,
    find_backlight_paths,
    next_screensaver_timeout,
    normalize_screensaver_timeout,
    screensaver_timeout_label,
)
from brickmesh_settings import load_settings, save_settings
import brickmesh_ui as ui


def _fake_backlight(tmp, brightness="200", max_brightness="255"):
    """Fałszywy /sys/class/backlight/panel z brightness/max/bl_power."""
    dev = os.path.join(tmp, "backlight", "panel")
    os.makedirs(dev, exist_ok=True)
    with open(os.path.join(dev, "brightness"), "w", encoding="utf-8") as f:
        f.write(brightness + "\n")
    with open(os.path.join(dev, "max_brightness"), "w", encoding="utf-8") as f:
        f.write(max_brightness + "\n")
    with open(os.path.join(dev, "bl_power"), "w", encoding="utf-8") as f:
        f.write("0\n")
    return os.path.join(tmp, "backlight"), os.path.join(tmp, "leds")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def _clock():
    now = [1000.0]
    return now, lambda: now[0]


# --- czasy: lista z zadania (30 s / 1 / 2 / 5 / 10 min / nigdy) ---


def test_timeout_list_matches_task():
    assert SCREENSAVER_TIMEOUTS == (30, 60, 120, 300, 600, 0)


def test_normalize_valid_and_invalid():
    for v in (30, 60, 120, 300, 600, 0):
        assert normalize_screensaver_timeout(v) == v
    assert normalize_screensaver_timeout(45) == 60  # zła wartość -> domyślna 1 min
    assert normalize_screensaver_timeout("90") == 60
    assert normalize_screensaver_timeout(None) == 60


def test_next_timeout_cycles_through_all():
    assert next_screensaver_timeout(30) == 60
    assert next_screensaver_timeout(60) == 120
    assert next_screensaver_timeout(120) == 300
    assert next_screensaver_timeout(300) == 600
    assert next_screensaver_timeout(600) == 0
    assert next_screensaver_timeout(0) == 30


def test_timeout_labels():
    assert screensaver_timeout_label(30) == "30 s"
    assert screensaver_timeout_label(60) == "1 min"
    assert screensaver_timeout_label(120) == "2 min"
    assert screensaver_timeout_label(300) == "5 min"
    assert screensaver_timeout_label(600) == "10 min"
    assert screensaver_timeout_label(0) == "Nigdy"


def test_settings_roundtrip_screensaver_timeout():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "settings.json")
        save_settings("MeshCore", 0, "PL", screensaver_timeout=600, path=path)
        assert load_settings(path)["screensaver_timeout"] == 600
        # Inne zapisanie bez timeoutu zachowuje poprzedni wybór.
        save_settings("MeshCore", 0, "PL", path=path)
        assert load_settings(path)["screensaver_timeout"] == 600
        save_settings("MeshCore", 0, "PL", screensaver_timeout=0, path=path)
        assert load_settings(path)["screensaver_timeout"] == 0


# --- podświetlenie (fałszywy sysfs) ---


def test_find_backlight_paths():
    with tempfile.TemporaryDirectory() as tmp:
        bl, leds = _fake_backlight(tmp)
        paths = find_backlight_paths(bl, leds)
        assert len(paths) == 1
        assert paths[0].endswith("panel/brightness")
    with tempfile.TemporaryDirectory() as tmp:
        assert find_backlight_paths(
            os.path.join(tmp, "backlight"), os.path.join(tmp, "leds")
        ) == []


def test_backlight_turn_off_and_restore():
    with tempfile.TemporaryDirectory() as tmp:
        bl, leds = _fake_backlight(tmp, brightness="200")
        ctl = BacklightController(bl, leds)
        assert ctl.available
        assert ctl.read() == 200
        assert ctl.max_brightness() == 255
        assert ctl.turn_off()
        dev = os.path.join(bl, "panel")
        assert _read(os.path.join(dev, "brightness")) == "0"
        assert _read(os.path.join(dev, "bl_power")) == "4"
        assert ctl.restore()
        assert _read(os.path.join(dev, "brightness")) == "200"
        assert _read(os.path.join(dev, "bl_power")) == "0"


def test_backlight_unavailable_without_sysfs():
    with tempfile.TemporaryDirectory() as tmp:
        ctl = BacklightController(
            os.path.join(tmp, "backlight"), os.path.join(tmp, "leds")
        )
        assert not ctl.available
        assert ctl.read() is None
        assert ctl.turn_off() is False
        assert ctl.restore() is False


# --- stan wygaszacza ---


def test_screensaver_enters_after_timeout_and_exits():
    now, clock = _clock()
    st = ScreensaverState(timeout=60, clock=clock, backlight=BacklightController("/nonexistent", "/nonexistent"))
    assert not st.should_enter()
    now[0] = 1059.0
    assert not st.should_enter()  # 59 s — jeszcze nie
    now[0] = 1060.0
    assert st.should_enter()
    assert st.enter()
    assert st.active
    assert not st.should_enter()  # aktywny nie wchodzi drugi raz
    assert st.exit()
    assert not st.active
    assert st.idle_seconds() == 0.0  # wyjście notuje aktywność


def test_screensaver_never_enters_when_off():
    now, clock = _clock()
    st = ScreensaverState(timeout=0, clock=clock)
    now[0] = 100000.0
    assert not st.should_enter()


def test_screensaver_activity_resets_idle():
    now, clock = _clock()
    st = ScreensaverState(timeout=60, clock=clock)
    now[0] = 1050.0
    st.note_activity()
    now[0] = 1100.0
    assert not st.should_enter()  # 50 s od aktywności


def test_screensaver_enter_turns_off_fake_backlight():
    with tempfile.TemporaryDirectory() as tmp:
        bl, leds = _fake_backlight(tmp, brightness="180")
        now, clock = _clock()
        st = ScreensaverState(timeout=30, clock=clock, backlight=BacklightController(bl, leds))
        now[0] = 1030.0
        assert st.should_enter()
        st.enter()
        assert st.backlight_off
        assert _read(os.path.join(bl, "panel", "brightness")) == "0"
        st.exit()
        assert _read(os.path.join(bl, "panel", "brightness")) == "180"


# --- podpięcie w UI (bez pygame) ---


def _app(**kw):
    now, clock = _clock()
    app = SimpleNamespace(
        protocol="MeshCore",
        preset_idx=0,
        lang="PL",
        screensaver_timeout=60,
        screensaver=ScreensaverState(timeout=60, clock=clock, backlight=BacklightController("/nonexistent", "/nonexistent")),
        logs=[],
        manual_add_contacts=False,
        xiao_status={"name": "BrickMesh"},
        _test_now=now,
    )
    app.log = lambda text: app.logs.append(text)
    for k, v in kw.items():
        setattr(app, k, v)
    return app


def test_settings_tiles_show_screensaver_choice():
    app = _app(screensaver_timeout=600)
    tiles = ui.settings_tiles(app)
    labels = [t["label"] for t in tiles]
    assert "Wygaszacz" in labels
    assert "Wygasz ekran" in labels
    assert tiles[labels.index("Wygaszacz")]["status"] == "10 min"
    assert tiles[-1]["label"] == "O aplikacji"  # nadal na dole
    app_mt = _app(protocol="Meshtastic", screensaver_timeout=0)
    tiles_mt = ui.settings_tiles(app_mt)
    assert tiles_mt[[t["label"] for t in tiles_mt].index("Wygaszacz")]["status"] == "Nigdy"


def test_cycle_timeout_saves_and_updates_state(monkeypatch=None):
    app = _app(screensaver_timeout=60)
    saved = {}
    real_save = ui.save_settings
    ui.save_settings = lambda *a, **k: saved.update(k)
    try:
        assert ui.screensaver_cycle_timeout(app) == 120
        assert app.screensaver_timeout == 120
        assert app.screensaver.timeout == 120
        assert saved.get("screensaver_timeout") == 120
        assert ui.screensaver_cycle_timeout(app) == 300
    finally:
        ui.save_settings = real_save


def test_enter_now_and_tick_and_wake():
    app = _app()
    assert ui.screensaver_enter_now(app)
    assert app.screensaver.active
    assert ui.screensaver_wake(app)
    assert not app.screensaver.active
    assert not ui.screensaver_wake(app)  # drugi raz: nie budził
    # Tick po 60 s bezczynności wygasza sam (ten sam zegar co stan).
    app._test_now[0] = 2000.0
    assert ui.screensaver_tick(app)
    assert app.screensaver.active
    assert any("Wygaszacz" in line for line in app.logs)


def test_beta_update_list_includes_screensaver():
    path = os.path.join(os.path.dirname(__file__), "..", "brickmesh.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    assert "brickmesh_screensaver.py" in src
    assert "screensaver_tick" in src
