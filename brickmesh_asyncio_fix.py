#!/usr/bin/env python3
"""BrickMesh — naprawa rozdzielczosci zegara asyncio na Knulli.

Diagnoza 2026-12-12 na cegle (Trimui Brick, kernel 4.9.191):
``time.get_clock_info('monotonic').resolution`` zwraca tam ok.
547-548 s (rosnie z uptime), zamiast ~1e-9 s. asyncio bierze te
wartosc jako ``loop._clock_resolution`` i w ``_run_once()`` liczy
``end_time = loop.time() + loop._clock_resolution`` — czyli kazdy
timer krotszy niz ~548 s jest "zalegly" przy pierwszym przebudzeniu
petli. Skutek: kazde ``asyncio.wait_for`` / ``asyncio.timeout``
ponizej ~9 minut konczy sie przedwczesnym TimeoutError, m.in.:

- agent parowania meshcore (``wait_for(_connect_bus(), 5)``) —
  parowanie BLE nigdy nie dochodzilo do skutku,
- bleak / dbus_fast (auth, connect, pair),
- wiec ``MeshCore.create_ble()`` zawsze padalo
  "Failed to connect to device", mimo ze radio bylo widoczne
  w skanie (RSSI -33 dBm) i laczylo sie z telefonu.

Po ustawieniu ``loop._clock_resolution = 0.001`` polaczenie BLE
z konsoli cegly zadzialalo: parowanie z PIN-em, bonded,
``create_ble`` OK w 8,5 s.

Tylko stdlib. Bezpieczne na kazdej platformie: poprawiamy tylko
wartosci absurdalnie duze (> 10 ms); normalne petle zostaja bez
zmian.
"""

import asyncio

# Gorna granica sensownej rozdzielczosci zegara petli. Prawdziwe
# systemy raportuja 1e-9..1e-6 s; 10 ms to i tak bardzo grubo.
MAX_SANE_CLOCK_RESOLUTION = 0.01
# Wartosc wstawiana w miejsce zepsutej (1 ms wystarcza timerom
# BLE/D-Bus, a nie budzi petli bez potrzeby).
FIXED_CLOCK_RESOLUTION = 0.001


def fix_loop_clock_resolution(loop=None):
    """Napraw ``loop._clock_resolution``, jesli jest absurdalnie duze.

    Zwraca True, gdy cos zmieniono. ``loop=None`` oznacza biezaca
    petle (``asyncio.get_running_loop()``); poza petla zwraca False.
    Nigdy nie rzuca — brak atrybutu / dziwna wartosc = brak zmiany.
    """
    try:
        if loop is None:
            loop = asyncio.get_running_loop()
        current = getattr(loop, "_clock_resolution", None)
        if isinstance(current, (int, float)) and current > MAX_SANE_CLOCK_RESOLUTION:
            loop._clock_resolution = FIXED_CLOCK_RESOLUTION
            return True
    except Exception:
        pass
    return False
