"""Testy naprawy _clock_resolution (kernel Knulli: ~548 s)."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brickmesh_asyncio_fix import (
    FIXED_CLOCK_RESOLUTION,
    MAX_SANE_CLOCK_RESOLUTION,
    fix_loop_clock_resolution,
)


class _FakeLoop:
    def __init__(self, resolution):
        self._clock_resolution = resolution


def test_fixes_absurd_resolution_from_knulli():
    loop = _FakeLoop(548.244198944)
    assert fix_loop_clock_resolution(loop) is True
    assert loop._clock_resolution == FIXED_CLOCK_RESOLUTION


def test_leaves_sane_resolution_alone():
    for value in (1e-9, 1e-6, 0.001, MAX_SANE_CLOCK_RESOLUTION):
        loop = _FakeLoop(value)
        assert fix_loop_clock_resolution(loop) is False
        assert loop._clock_resolution == value


def test_missing_or_weird_resolution_is_noop():
    assert fix_loop_clock_resolution(object()) is False
    assert fix_loop_clock_resolution(_FakeLoop(None)) is False
    assert fix_loop_clock_resolution(_FakeLoop("duzo")) is False


def test_outside_loop_is_noop():
    assert fix_loop_clock_resolution() is False


def test_wait_for_works_after_fix_on_real_loop():
    async def _main():
        loop = asyncio.get_running_loop()
        # Symulacja cegly: zepsuta rozdzielczosc, potem naprawa.
        loop._clock_resolution = 548.0
        assert fix_loop_clock_resolution() is True
        await asyncio.wait_for(asyncio.sleep(0.01), timeout=6)

    asyncio.run(_main())
