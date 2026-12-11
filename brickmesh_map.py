#!/usr/bin/env python3
"""BrickMesh — mapa i GPS (krok 7 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- _download_map_tile_impl() — zagnieżdżona _render_current():
  przeliczenie lat/lon na współrzędne kafelka (Web Mercator) ->
  latlon_to_tile_xy() (+ latlon_to_px() i center_tile()); siatka
  3x3 kafelków wokół centrum -> grid_tiles(); początek siatki
  w pikselach -> map_origin_px().
- _download_map_tile_impl() — pętla pre-cache piramidy zoomów
  (lista (z, promień) + przeliczenie centrum dla każdego zoomu) ->
  stała PYRAMID_ZOOMS i pyramid_tiles().
- handle_nav() (zakładka Offline Map) — krok przesunięcia mapy
  -> pan_step_degrees(); warunek przeładowania kafelków po
  przesunięciu poza środek siatki -> map_needs_reload().
- draw() (zakładka Offline Map) — przeliczenie lat/lon środka
  mapy, własnej pozycji i węzłów na piksele -> latlon_to_px().
- set_manual_location() — konwersja współrzędnych na floaty ->
  parse_manual_location(); komunikat logu -> saved_pos_message();
  strażnik wysyłania pozycji do XIAO -> can_push_coords().

W brickmesh.py zostają cienkie delegaty (stan aplikacji, pygame,
TileCache, async / radio, logowanie, UI) — dokładnie jak w krokach
4–6. W szczególności w brickmesh.py zostaje cała reszta
_download_map_tile_impl(): renderowanie siatki na pygame.Surface,
pobieranie kafelków przez TileCache, logi postępu i time.sleep —
teraz na czystych pomocnikach z tego modułu.

Pominięte jako niewydzielalne bez zmiany zachowania:
- download_map_tile() / _download_map_tile_impl() — orkiestracja:
  flaga _map_loading, pygame.Surface / pygame.image.load,
  pobieranie przez self._get_or_fetch_tile (TileCache), logi
  postępu pre-cache i time.sleep między pobraniami; w brickmesh.py
  zostaje cała metoda (skrócona o czystą matematykę).
- draw() — renderowanie mapy (blit siatki, markery własnej pozycji
  i węzłów, crosshair) i radaru GPS (namiar / odległość do węzłów);
  w brickmesh.py zostaje całe, z nowego modułu korzysta tylko
  z przeliczenia lat/lon na piksele.
- handle_nav() / handle_events() / handle_action() — nawigacja
  i akcje UI (przesunięcie mapy, zoom, wybór węzła, [Start] Set
  Pos); w brickmesh.py zostają całe, z nowego modułu korzystają
  tylko z kroku przesunięcia i warunku przeładowania.
- _on_adv() — aktualizacja node_coords i centrowanie mapy na
  pierwszym węźle z GPS (async handler, stan aplikacji);
  w brickmesh.py zostaje całe.
- set_manual_location() — zapis ustawień (save_settings),
  logowanie i wysłanie pozycji do XIAO przez pętlę asyncio
  (run_coroutine_threadsafe); w brickmesh.py zostaje cienki
  delegat, z nowego modułu korzysta tylko z konwersji, komunikatu
  i strażnika.

Tylko stdlib obecny na cegle (Python 3.12.8 na Knulli): `math`
to moduł rdzenia stdlib, import top-level jest bezpieczny.
Żadnych importów pygame, meshcore, bleak ani meshtastic.
"""

import math

# --- Stałe siatki mapy -----------------------------------------------------

# Piramida pre-cache z _download_map_tile_impl(): (zoom, promień)
# — dla każdego zoomu pobierane są kafelki (2*promień+1)^2 wokół centrum.
PYRAMID_ZOOMS = [
    (8, 2), (9, 2), (10, 2), (11, 2),
    (12, 2), (13, 2), (14, 2),
    (15, 1), (16, 1), (17, 1), (18, 1), (19, 1),
]

# Bok siatki 3x3 kafelków to 768 px; 384 to jej połowa (środek).
# Przeładowanie po przesunięciu mapy o ponad 200 px od środka siatki.
GRID_HALF_PX = 384
RELOAD_MARGIN_PX = 200

# Rozmiar kafelka OSM w pikselach.
TILE_PX = 256


# --- Przeliczenia Web Mercator (VERBATIM z brickmesh.py) -------------------


def latlon_to_tile_xy(lat, lon, zoom):
    """Przelicz lat/lon na współrzędne kafelka (float, Web Mercator).

    VERBATIM z _render_current(), pętli piramidy, handle_nav()
    i draw(): xf = (lon+180)/360 * n, yf = (1-asinh(tan(rad(lat)))/pi)/2 * n,
    gdzie n = 2**zoom.
    """
    n = 2 ** zoom
    xf = (lon + 180.0) / 360.0 * n
    yf = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return xf, yf


def latlon_to_px(lat, lon, zoom):
    """Przelicz lat/lon na współrzędne w pikselach (kafelek * 256).

    VERBATIM z handle_nav() i draw(): te same wzory co
    latlon_to_tile_xy(), pomnożone przez TILE_PX.
    """
    xf, yf = latlon_to_tile_xy(lat, lon, zoom)
    return xf * TILE_PX, yf * TILE_PX


def center_tile(lat, lon, zoom):
    """Kafelek, w którym leży środek mapy (int(xf), int(yf)).

    VERBATIM z _render_current() i pętli piramidy.
    """
    xf, yf = latlon_to_tile_xy(lat, lon, zoom)
    return int(xf), int(yf)


def grid_tiles(lat, lon, zoom):
    """Siatka 3x3 kafelków wokół centrum mapy.

    Zwraca listę 9 krotek (z, xt, yt) w kolejności dx, dy = -1..1 —
    dokładnie kolejność pętli w _render_current().
    """
    cx_t, cy_t = center_tile(lat, lon, zoom)
    return [
        (zoom, cx_t + dx, cy_t + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
    ]


def map_origin_px(cx_t, cy_t):
    """Lewy górny róg siatki 3x3 w pikselach (początek map_surf).

    VERBATIM z _render_current(): ((cx_t-1)*256, (cy_t-1)*256).
    """
    return ((cx_t - 1) * TILE_PX, (cy_t - 1) * TILE_PX)


def pyramid_tiles(lat, lon, zoom, radius):
    """Kafelki piramidy pre-cache dla jednego zoomu i promienia.

    Zwraca listę krotek (xt, yt) w kolejności dx, dy = -radius..radius
    — dokładnie kolejność pętli w _download_map_tile_impl().
    """
    cx_t, cy_t = center_tile(lat, lon, zoom)
    return [
        (cx_t + dx, cy_t + dy)
        for dx in range(-radius, radius + 1)
        for dy in range(-radius, radius + 1)
    ]


# --- Nawigacja mapą --------------------------------------------------------


def pan_step_degrees(zoom):
    """Krok przesunięcia mapy (w stopniach) dla danego zoomu.

    VERBATIM z handle_nav(): 180.0 / 2**zoom.
    """
    return 180.0 / (2 ** zoom)


def map_needs_reload(cpx, cpy, origin_px):
    """Czy po przesunięciu mapy trzeba przeładować kafelki.

    VERBATIM z handle_nav(): środek widoku (cpx, cpy) oddalony
    od środka siatki (origin + GRID_HALF_PX) o ponad
    RELOAD_MARGIN_PX w osi X lub Y.
    """
    ox, oy = origin_px
    return (
        abs(cpx - ox - GRID_HALF_PX) > RELOAD_MARGIN_PX
        or abs(cpy - oy - GRID_HALF_PX) > RELOAD_MARGIN_PX
    )


# --- Ręczna pozycja GPS (set_manual_location) ------------------------------


def parse_manual_location(lat, lon):
    """Sparsuj ręcznie wskazaną pozycję na floaty.

    VERBATIM z set_manual_location(): float(lat), float(lon).
    """
    return float(lat), float(lon)


def saved_pos_message(lat, lon):
    """Komunikat logu po zapisaniu własnej pozycji.

    VERBATIM z set_manual_location(): "Saved My Pos: {lat:.5f}, {lon:.5f}".
    """
    return f"Saved My Pos: {lat:.5f}, {lon:.5f}"


def can_push_coords(mc):
    """Strażnik wysyłania pozycji do XIAO.

    VERBATIM z set_manual_location(): radio podłączone i ma
    komendę set_coords.
    """
    return mc is not None and hasattr(mc.commands, "set_coords")
