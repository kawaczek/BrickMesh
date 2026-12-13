#!/usr/bin/env python3
"""BrickMesh — offline map tile cache (krok 2 modularizacji).

Przeniesione VERBATIM z brickmesh.py (metody BrickMeshApp):
- _open_sqlite() -> TileCache.open_sqlite()
- _init_mbtiles() -> TileCache.init_mbtiles()
- _mbtiles_files() -> TileCache.mbtiles_files()
- _read_tile_bytes() -> TileCache.read_tile_bytes()
- _store_tile_bytes() -> TileCache.store_tile_bytes()
- _get_or_fetch_tile() -> TileCache.get_or_fetch_tile()

Klasa nie używa pygame ani stanu aplikacji — zna tylko katalog
kafelków i ścieżkę offline.mbtiles. Logowanie odbywa się przez
opcjonalny callable `log` (domyślnie nic nie robi). Pobieranie
z sieci (OSM) jest wstrzykiwane przez parametr `fetch`, żeby dało
się testować bez sieci; domyślny fetcher robi to samo co stary kod
(urllib, User-Agent BrickMesh/1.0, timeout 2.5 s).

Przeniesione w kroku 2:
- TileCache — cache kafelków .mbtiles (sqlite3/apsw), paczki .zip
  i pliki PNG, z pobieraniem brakujących kafelków z OSM.
- open_sqlite() — otwarcie SQLite przez stdlib sqlite3 albo apsw z lib/.
- tms_y() — konwersja wiersza XYZ na TMS (odwrócenie osi Y).

Nie ma tu importów pygame ani meshcore.
"""

import os
import urllib.request
import zipfile


def tms_y(z, yt):
    """Convert an XYZ tile row to TMS row (Y axis flipped)."""
    return (2 ** z - 1) - yt


def _default_fetch(url):
    """Download tile bytes from OSM (same request as the old code)."""
    req = urllib.request.Request(url, headers={"User-Agent": "BrickMesh/1.0"})
    with urllib.request.urlopen(req, timeout=2.5) as r:
        return r.read()


class TileCache:
    """Offline tile cache: .mbtiles (SQLite), .zip packs and PNG files."""

    def __init__(self, tiles_dir, mbtiles_path, log=None):
        self.tiles_dir = tiles_dir
        self.mbtiles_path = mbtiles_path
        self._log = log if log is not None else (lambda msg: None)
        self.mbtiles_ok = False

    @staticmethod
    def open_sqlite(path):
        """Open SQLite DB using stdlib sqlite3 or apsw from lib/.

        Import jest leniwy celowo: Python na cegle (Knulli) nie ma
        modułu sqlite3 w stdlib — import na poziomie modułu wywalał
        całą aplikację przy starcie (ModuleNotFoundError). Bez sqlite3
        i bez apsw wołający dostaje ImportError i wyłącza .mbtiles,
        a kafelki działają dalej z .zip/PNG.
        """
        try:
            import sqlite3
            return sqlite3.connect(path), True
        except ImportError:
            import apsw
            return apsw.Connection(path), False

    def init_mbtiles(self):
        """Initialize single-file offline.mbtiles SQLite cache if sqlite3 or apsw is available."""
        try:
            con, is_std = self.open_sqlite(self.mbtiles_path)
        except ImportError:
            self.mbtiles_ok = False
            return False
        try:
            con.execute(
                "CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT)"
            )
            con.execute(
                "CREATE TABLE IF NOT EXISTS tiles ("
                "zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB, "
                "PRIMARY KEY (zoom_level, tile_column, tile_row))"
            )
            if is_std:
                con.commit()
            con.close()
            self.mbtiles_ok = True
            return True
        except Exception as exc:
            self.mbtiles_ok = False
            self._log(f"MBTiles init error: {exc}")
            return False

    def mbtiles_files(self):
        """Return all .mbtiles files in tiles_dir (external packs first, then offline.mbtiles)."""
        files = []
        try:
            for fn in sorted(os.listdir(self.tiles_dir)):
                if fn.lower().endswith(".mbtiles"):
                    p = os.path.join(self.tiles_dir, fn)
                    if p != self.mbtiles_path:
                        files.append(p)
        except Exception:
            pass
        if os.path.exists(self.mbtiles_path):
            files.append(self.mbtiles_path)
        return files

    def read_tile_bytes(self, z, xt, yt):
        """Read tile bytes from .mbtiles (sqlite3/apsw), .zip packs, or PNG fallback."""
        if self.mbtiles_ok:
            ty = tms_y(z, yt)
            for db_path in self.mbtiles_files():
                try:
                    con, _ = self.open_sqlite(db_path)
                    row = con.execute(
                        "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                        (z, xt, ty),
                    ).fetchone()
                    if row is None:
                        row = con.execute(
                            "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                            (z, xt, yt),
                        ).fetchone()
                    con.close()
                    if row and row[0]:
                        return bytes(row[0])
                except Exception:
                    pass
        try:
            for fn in sorted(os.listdir(self.tiles_dir)):
                if fn.lower().endswith(".zip"):
                    zp = os.path.join(self.tiles_dir, fn)
                    with zipfile.ZipFile(zp, "r") as zf:
                        for key in (f"{z}/{xt}/{yt}.png", f"{z}_{xt}_{yt}.png"):
                            if key in zf.namelist():
                                return zf.read(key)
        except Exception:
            pass
        png_path = os.path.join(self.tiles_dir, f"{z}_{xt}_{yt}.png")
        if os.path.exists(png_path):
            try:
                with open(png_path, "rb") as f:
                    return f.read()
            except Exception:
                pass
        return None

    def store_tile_bytes(self, z, xt, yt, data):
        """Save tile bytes into offline.mbtiles if sqlite3/apsw exists, else PNG in tiles/."""
        if self.mbtiles_ok:
            ty = tms_y(z, yt)
            try:
                con, is_std = self.open_sqlite(self.mbtiles_path)
                con.execute(
                    "INSERT OR REPLACE INTO tiles (zoom_level, tile_column, tile_row, tile_data) VALUES (?, ?, ?, ?)",
                    (z, xt, ty, data),
                )
                if is_std:
                    con.commit()
                con.close()
                return
            except Exception:
                pass
        png_path = os.path.join(self.tiles_dir, f"{z}_{xt}_{yt}.png")
        try:
            with open(png_path, "wb") as f:
                f.write(data)
        except Exception:
            pass

    def get_or_fetch_tile(self, z, xt, yt, cache_only=False, fetch=None):
        """Return tile bytes from .mbtiles/PNG cache, or fetch from OSM and store."""
        data = self.read_tile_bytes(z, xt, yt)
        if data is not None:
            return data, False
        if cache_only:
            return None, False
        n = 2 ** z
        if xt < 0 or yt < 0 or xt >= n or yt >= n:
            return None, False
        url = f"https://tile.openstreetmap.org/{z}/{xt}/{yt}.png"
        data = (fetch or _default_fetch)(url)
        self.store_tile_bytes(z, xt, yt, data)
        return data, True
