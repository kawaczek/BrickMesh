"""Testy jednostkowe dla brickmesh_tiles.py (krok 2 modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Cache kafelków jest testowany na katalogach tymczasowych (tempfile),
nigdy na prawdziwych plikach aplikacji.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_tiles.py
albo prostym runnerem wołającym funkcje test_*.
"""

import os
import sqlite3
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_tiles import TileCache, tms_y


def _cache(tmp):
    tiles_dir = os.path.join(tmp, "tiles")
    os.makedirs(tiles_dir, exist_ok=True)
    return TileCache(tiles_dir, os.path.join(tiles_dir, "offline.mbtiles"))


def test_tms_y_flips_row():
    assert tms_y(0, 0) == 0
    assert tms_y(1, 0) == 1
    assert tms_y(1, 1) == 0
    assert tms_y(2, 0) == 3
    assert tms_y(2, 3) == 0


def test_open_sqlite_returns_connection():
    with tempfile.TemporaryDirectory() as tmp:
        con, is_std = TileCache.open_sqlite(os.path.join(tmp, "t.db"))
        assert is_std is True
        con.execute("CREATE TABLE t (x INT)")
        con.close()


def test_init_mbtiles_creates_tiles_table():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        assert c.init_mbtiles() is True
        assert c.mbtiles_ok is True
        con = sqlite3.connect(c.mbtiles_path)
        row = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='tiles'"
        ).fetchone()
        con.close()
        assert row is not None


def test_store_then_read_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        c.init_mbtiles()
        c.store_tile_bytes(3, 5, 2, b"PNGDATA")
        assert c.read_tile_bytes(3, 5, 2) == b"PNGDATA"
        assert c.read_tile_bytes(3, 5, 3) is None


def test_store_uses_tms_row_in_db():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        c.init_mbtiles()
        c.store_tile_bytes(1, 0, 0, b"TOP")
        con = sqlite3.connect(c.mbtiles_path)
        rows = con.execute("SELECT tile_column, tile_row FROM tiles").fetchall()
        con.close()
        assert rows == [(0, 1)]  # XYZ y=0 -> TMS y=1 przy zoom 1


def test_mbtiles_files_external_first():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        c.init_mbtiles()
        extra = os.path.join(c.tiles_dir, "pack.mbtiles")
        open(extra, "wb").close()
        files = c.mbtiles_files()
        assert files[0] == extra
        assert files[-1] == c.mbtiles_path


def test_read_png_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        png = os.path.join(c.tiles_dir, "2_1_1.png")
        with open(png, "wb") as f:
            f.write(b"PNGFALLBACK")
        assert c.read_tile_bytes(2, 1, 1) == b"PNGFALLBACK"


def test_read_zip_pack():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        zp = os.path.join(c.tiles_dir, "pack.zip")
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("2/1/1.png", b"ZIPDATA")
        assert c.read_tile_bytes(2, 1, 1) == b"ZIPDATA"


def test_get_or_fetch_cache_hit_no_fetch():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        c.init_mbtiles()
        c.store_tile_bytes(2, 1, 1, b"CACHED")
        calls = []
        data, fetched = c.get_or_fetch_tile(2, 1, 1, fetch=lambda url: calls.append(url) or b"X")
        assert (data, fetched) == (b"CACHED", False)
        assert calls == []


def test_get_or_fetch_miss_fetches_and_stores():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        c.init_mbtiles()
        calls = []

        def fake_fetch(url):
            calls.append(url)
            return b"FETCHED"

        data, fetched = c.get_or_fetch_tile(2, 1, 1, fetch=fake_fetch)
        assert (data, fetched) == (b"FETCHED", True)
        assert calls == ["https://tile.openstreetmap.org/2/1/1.png"]
        data2, fetched2 = c.get_or_fetch_tile(2, 1, 1, fetch=fake_fetch)
        assert (data2, fetched2) == (b"FETCHED", False)
        assert len(calls) == 1


def test_get_or_fetch_cache_only_miss():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        calls = []
        data, fetched = c.get_or_fetch_tile(
            2, 1, 1, cache_only=True, fetch=lambda url: calls.append(url) or b"X"
        )
        assert (data, fetched) == (None, False)
        assert calls == []


def test_get_or_fetch_out_of_bounds_no_fetch():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        calls = []
        assert c.get_or_fetch_tile(2, 4, 1, fetch=lambda url: calls.append(url) or b"X") == (None, False)
        assert c.get_or_fetch_tile(2, 1, -1, fetch=lambda url: calls.append(url) or b"X") == (None, False)
        assert calls == []


def test_store_without_mbtiles_falls_back_to_png():
    with tempfile.TemporaryDirectory() as tmp:
        c = _cache(tmp)
        c.mbtiles_ok = False
        c.store_tile_bytes(2, 1, 1, b"PNGSTORE")
        with open(os.path.join(c.tiles_dir, "2_1_1.png"), "rb") as f:
            assert f.read() == b"PNGSTORE"


def test_import_without_sqlite3_module():
    """Regresja: Python na cegle nie ma sqlite3 w stdlib.

    Sam import modułu NIE może się wywalić (wcześniej top-level
    `import sqlite3` kładł całą aplikację przy starcie). Bez sqlite3
    ani apsw open_sqlite() zgłasza ImportError, a init_mbtiles()
    grzecznie wyłącza .mbtiles.
    """
    import subprocess
    import sys
    import textwrap

    probe = textwrap.dedent("""
        import sys, os, tempfile
        sys.path.insert(0, os.getcwd())
        sys.modules["sqlite3"] = None  # udaje brak modułu w stdlib
        sys.modules["apsw"] = None
        from brickmesh_tiles import TileCache
        tmp = tempfile.mkdtemp()
        c = TileCache(tmp, tmp + "/offline.mbtiles")
        assert c.init_mbtiles() is False
        assert c.mbtiles_ok is False
        print("OK-no-sqlite3")
    """)
    r = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "OK-no-sqlite3" in r.stdout
