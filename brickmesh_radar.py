#!/usr/bin/env python3
"""BrickMesh — radar geograficzny (kompas) węzłów.

Czyste funkcje wyliczania namiaru, odległości i kierunku do węzłów
z GPS — logika przeniesiona z draw_tab_nodes() w brickmesh_ui.py
(radar kompasowy w zakładce Nodes), bez pygame i bez stanu aplikacji.

- bearing_deg() — namiar 0-360 (0=N), wzór VERBATIM z draw_tab_nodes
- compass_point() — 16 wiatrów kompasu (N, NNE, ..., NNW)
- type_label() — etykieta typu węzła (1=user, 2=repeater, 3=room, 4=sensor)
- radar_entries() — wpisy radaru posortowane po odległości rosnąco
- radar_summary() — podsumowanie wpisów (liczba, najbliższy, zasięg)

Odległość liczy haversine_km() z brickmesh_utils.py. Domyślna
pozycja Gorzowa (52.731, 15.228) NIE jest tu zahardkodowana —
pozycję własną (self_lat, self_lon) podaje wywołujący.

Nie ma tu importów pygame, meshcore, meshtastic, usb ani plików.
"""

import math

from brickmesh_utils import haversine_km

# 16 wiatrów kompasu, granice co 22.5 deg; N dla 348.75-11.25.
COMPASS_POINTS = (
    "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
)

TYPE_LABELS = {
    1: "user",       # użytkownik
    2: "repeater",   # repeater
    3: "room",       # pokój (room server)
    4: "sensor",     # czujnik
}


def bearing_deg(lat1, lon1, lat2, lon2):
    """Namiar z (lat1, lon1) na (lat2, lon2) w stopniach 0-360 (0=N).

    Wzór VERBATIM z draw_tab_nodes() w brickmesh_ui.py:
        yb = sin(dlon) * cos(la2)
        xb = cos(la1) * sin(la2) - sin(la1) * cos(la2) * cos(dlon)
        brg = atan2(yb, xb)
    Dla tego samego punktu zwraca 0.0.
    """
    dlon = math.radians(lon2 - lon1)
    la1, la2 = math.radians(lat1), math.radians(lat2)
    yb = math.sin(dlon) * math.cos(la2)
    xb = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dlon)
    return math.degrees(math.atan2(yb, xb)) % 360.0


def compass_point(deg):
    """Kierunek kompasu (16 wiatrów) dla namiaru w stopniach.

    Granice co 22.5 deg; N dla 348.75-11.25. Kąt spoza 0-360
    jest normalizowany (np. -10 -> NNW, 360 -> N).
    """
    idx = int((float(deg) % 360.0 + 11.25) // 22.5) % 16
    return COMPASS_POINTS[idx]


def type_label(ctype):
    """Etykieta typu węzła: 1=user, 2=repeater, 3=room, 4=sensor.

    Nieznany typ (w tym None / napis niebędący liczbą) -> "unknown".
    """
    try:
        return TYPE_LABELS[int(ctype)]
    except (TypeError, ValueError, KeyError):
        return "unknown"


def _resolve_type(name, contact_types):
    """Typ węzła (int) dla nazwy z node_coords.

    Kolejność: contact_types pod kluczem pełnej nazwy (małe litery),
    potem pod kluczem nazwy bez prefiksu # / - (małe litery) — klucze
    contact_types to klucze publiczne (małe litery) z
    build_meshcore_node_rows(), a nazwa węzła to dname z
    _format_node_name() (prefiks # dla pokoju, - dla repeatera).
    Jeśli contact_types nie poda typu, typ odgadnięty z prefiksu
    nazwy (# -> 3, - -> 2), w przeciwnym razie 1 (użytkownik).
    """
    ct = contact_types or {}
    stripped = name[1:] if name[:1] in ("#", "-") else name
    for key in (name.lower(), stripped.lower()):
        if key in ct:
            try:
                return int(ct[key])
            except (TypeError, ValueError):
                return 1
    if name.startswith("#"):
        return 3
    if name.startswith("-"):
        return 2
    return 1


def radar_entries(self_lat, self_lon, node_coords, contact_types=None):
    """Wpisy radaru dla węzłów z GPS, posortowane po odległości rosnąco.

    self_lat, self_lon — własna pozycja (podaje wywołujący).
    node_coords — dict nazwa węzła -> (lat, lon); węzły bez coords
        (None, nie-krotka, nie-liczby) są pomijane.
    contact_types — dict klucz publiczny (małe litery) -> typ (int);
        typ węzła odgadywany też z prefiksu nazwy (#=3, -=2),
        gdy contact_types nie poda typu dla tej nazwy.

    Zwraca listę dictów:
        {name, type, type_label, dist_km, bearing_deg, compass}
    """
    entries = []
    for name, coords in (node_coords or {}).items():
        try:
            nlat, nlon = coords
            nlat, nlon = float(nlat), float(nlon)
        except (TypeError, ValueError):
            continue
        ctype = _resolve_type(name, contact_types)
        brg = bearing_deg(self_lat, self_lon, nlat, nlon)
        entries.append({
            "name": name,
            "type": ctype,
            "type_label": type_label(ctype),
            "dist_km": haversine_km(self_lat, self_lon, nlat, nlon),
            "bearing_deg": brg,
            "compass": compass_point(brg),
        })
    entries.sort(key=lambda e: e["dist_km"])
    return entries


def radar_summary(entries):
    """Podsumowanie wpisów radaru.

    Zwraca dict {count, nearest, max_km}: nearest to pierwszy wpis
    (najbliższy — radar_entries sortuje po odległości) lub None,
    max_km to największa odległość lub 0.0 dla pustej listy.
    """
    entries = list(entries or [])
    return {
        "count": len(entries),
        "nearest": entries[0] if entries else None,
        "max_km": max((e["dist_km"] for e in entries), default=0.0),
    }
