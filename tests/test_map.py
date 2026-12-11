"""Testy jednostkowe dla brickmesh_map.py (krok 7 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci, bez radia.
Wartości oczekiwane liczone są w teście wprost ze wzorów VERBATIM
z brickmesh.py (Web Mercator), żeby wykryć każdą rozbieżność
z oryginalnym kodem.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_map.py
albo prostym runnerem wołającym funkcje test_*.
"""

import math
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_map import (
    GRID_HALF_PX,
    PYRAMID_ZOOMS,
    RELOAD_MARGIN_PX,
    TILE_PX,
    can_push_coords,
    center_tile,
    grid_tiles,
    latlon_to_px,
    latlon_to_tile_xy,
    map_needs_reload,
    map_origin_px,
    pan_step_degrees,
    parse_manual_location,
    pyramid_tiles,
    saved_pos_message,
)

# Gorzów Wielkopolski — domyślne centrum mapy w brickmesh.py.
LAT, LON = 52.731, 15.228


def _tile_xy_verbatim(lat, lon, zoom):
    """Oryginalny wzór z brickmesh.py — punkt odniesienia dla testów."""
    n = 2 ** zoom
    xf = (lon + 180.0) / 360.0 * n
    yf = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return xf, yf


# --- latlon_to_tile_xy / latlon_to_px / center_tile -------------------------

def test_latlon_to_tile_xy_matches_verbatim_formula():
    for zoom in (6, 11, 19):
        assert latlon_to_tile_xy(LAT, LON, zoom) == _tile_xy_verbatim(LAT, LON, zoom)


def test_latlon_to_tile_xy_known_values():
    # (0, 0) to środek świata: dokładnie połowa liczby kafelków.
    assert latlon_to_tile_xy(0.0, 0.0, 11) == (1024.0, 1024.0)
    assert latlon_to_tile_xy(0.0, -180.0, 8) == (0.0, 128.0)
    xf, yf = latlon_to_tile_xy(LAT, LON, 11)
    assert 1110 < xf < 1120
    assert 665 < yf < 675


def test_latlon_to_px_is_tile_xy_times_256():
    for zoom in (6, 11, 19):
        xf, yf = _tile_xy_verbatim(LAT, LON, zoom)
        assert latlon_to_px(LAT, LON, zoom) == (xf * TILE_PX, yf * TILE_PX)
    assert TILE_PX == 256


def test_center_tile_truncates_to_int():
    xf, yf = _tile_xy_verbatim(LAT, LON, 11)
    assert center_tile(LAT, LON, 11) == (int(xf), int(yf))
    assert center_tile(0.0, 0.0, 11) == (1024, 1024)


# --- grid_tiles / map_origin_px --------------------------------------------

def test_grid_tiles_nine_tiles_around_center():
    tiles = grid_tiles(LAT, LON, 11)
    assert len(tiles) == 9
    cx_t, cy_t = center_tile(LAT, LON, 11)
    assert tiles == [
        (11, cx_t + dx, cy_t + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
    ]
    # Środek siatki (dx=0, dy=0) to piąty element (dx zewnętrzne).
    assert tiles[4] == (11, cx_t, cy_t)


def test_map_origin_px():
    assert map_origin_px(1115, 675) == ((1115 - 1) * 256, (675 - 1) * 256)
    assert map_origin_px(0, 0) == (-256, -256)


def test_grid_tiles_origin_matches_first_tile():
    # Lewy górny róg siatki to (cx-1, cy-1) — pierwszy kafelek siatki.
    cx_t, cy_t = center_tile(LAT, LON, 11)
    assert map_origin_px(cx_t, cy_t) == ((cx_t - 1) * 256, (cy_t - 1) * 256)
    assert grid_tiles(LAT, LON, 11)[0] == (11, cx_t - 1, cy_t - 1)


# --- pyramid_tiles / PYRAMID_ZOOMS ------------------------------------------

def test_pyramid_zooms_spec():
    assert PYRAMID_ZOOMS == [
        (8, 2), (9, 2), (10, 2), (11, 2),
        (12, 2), (13, 2), (14, 2),
        (15, 1), (16, 1), (17, 1), (18, 1), (19, 1),
    ]


def test_pyramid_tiles_count_and_center():
    for zoom, radius in PYRAMID_ZOOMS:
        tiles = pyramid_tiles(LAT, LON, zoom, radius)
        assert len(tiles) == (2 * radius + 1) ** 2
        cx_t, cy_t = center_tile(LAT, LON, zoom)
        mid = len(tiles) // 2
        assert tiles[mid] == (cx_t, cy_t)
        assert tiles == [
            (cx_t + dx, cy_t + dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
        ]


def test_pyramid_tiles_radius_one_is_3x3():
    tiles = pyramid_tiles(LAT, LON, 15, 1)
    assert len(tiles) == 9
    cx_t, cy_t = center_tile(LAT, LON, 15)
    assert tiles[0] == (cx_t - 1, cy_t - 1)
    assert tiles[-1] == (cx_t + 1, cy_t + 1)


# --- pan_step_degrees / map_needs_reload ------------------------------------

def test_pan_step_degrees():
    assert pan_step_degrees(11) == 180.0 / (2 ** 11)
    assert pan_step_degrees(6) == 180.0 / 64
    assert pan_step_degrees(19) == 180.0 / (2 ** 19)


def test_map_needs_reload_at_grid_center_is_false():
    assert map_needs_reload(384, 384, (0, 0)) is False
    assert map_needs_reload(1000 + 384, 2000 + 384, (1000, 2000)) is False


def test_map_needs_reload_beyond_margin():
    # Dokładnie 200 px od środka siatki: jeszcze nie przeładowuj.
    assert map_needs_reload(384 + 200, 384, (0, 0)) is False
    assert map_needs_reload(384, 384 - 200, (0, 0)) is False
    # 201 px: przeładowanie (osobno w X i w Y).
    assert map_needs_reload(384 + 201, 384, (0, 0)) is True
    assert map_needs_reload(384, 384 - 201, (0, 0)) is True
    assert GRID_HALF_PX == 384
    assert RELOAD_MARGIN_PX == 200


# --- parse_manual_location / saved_pos_message / can_push_coords -----------

def test_parse_manual_location_floats():
    assert parse_manual_location("52.731", "15.228") == (52.731, 15.228)
    assert parse_manual_location(52, 15) == (52.0, 15.0)
    lat, lon = parse_manual_location(52.731, 15.228)
    assert isinstance(lat, float) and isinstance(lon, float)


def test_parse_manual_location_invalid_raises():
    try:
        parse_manual_location("nie-liczba", 15.228)
    except ValueError:
        pass
    else:
        raise AssertionError("oczekiwano ValueError")


def test_saved_pos_message_format():
    assert saved_pos_message(52.731, 15.228) == "Saved My Pos: 52.73100, 15.22800"
    assert saved_pos_message(52.73149, 15.22849) == "Saved My Pos: 52.73149, 15.22849"


def test_can_push_coords():
    assert can_push_coords(None) is False
    assert can_push_coords(SimpleNamespace(commands=SimpleNamespace())) is False
    assert can_push_coords(SimpleNamespace(commands=None)) is False
    assert can_push_coords(
        SimpleNamespace(commands=SimpleNamespace(set_coords=lambda a, b: None))
    ) is True
