"""Testy jednostkowe dla brickmesh_firmware.py (krok 3b modularizacji).

Tylko czyste asserty — bez pygame, bez sprzętu, bez sieci.
Parsowanie release'ów GitHub API jest testowane na gotowym JSON,
katalog na plikach tymczasowych (tempfile), nigdy na prawdziwych
plikach aplikacji.
Uruchomienie (ręcznie, jak pozostałe testy):
    python3 -m pytest tests/test_firmware.py
albo prostym runnerem wołającym funkcje test_*.
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_firmware import (
    CATALOG_PATH,
    FIRMWARE_DIR,
    load_catalog,
    parse_meshcore_releases,
    parse_meshtastic_release,
    save_catalog,
)


def _tmp(tmp, name):
    return os.path.join(tmp, name)


def test_module_paths_point_into_app_dir():
    assert FIRMWARE_DIR.endswith(os.path.join("BrickMesh", "firmware")) or FIRMWARE_DIR.endswith("firmware")
    assert CATALOG_PATH.endswith("firmware_catalog.json")
    assert os.path.dirname(CATALOG_PATH) == os.path.dirname(FIRMWARE_DIR)


def test_load_catalog_empty_when_missing():
    with tempfile.TemporaryDirectory() as tmp:
        assert load_catalog(_tmp(tmp, "firmware_catalog.json")) == []


def test_save_and_load_catalog_roundtrip():
    items = [
        {"name": "MeshCore companion (v1.18)", "filename": "Xiao_S3_WIO_companion-v1.18-merged.bin", "offset": "0x0", "url": "https://example.invalid/a.bin"},
        {"name": "Meshtastic XIAO S3 (v2.7)", "filename": "firmware-esp32s3-2.7.zip", "offset": "0x0", "url": "https://example.invalid/b.zip"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = _tmp(tmp, "firmware_catalog.json")
        save_catalog(items, path)
        with open(path, "r", encoding="utf-8") as f:
            assert json.load(f) == items
        assert load_catalog(path) == items


def test_save_catalog_empty_list():
    with tempfile.TemporaryDirectory() as tmp:
        path = _tmp(tmp, "firmware_catalog.json")
        save_catalog([], path)
        assert load_catalog(path) == []


def test_parse_meshcore_releases_picks_first_per_role():
    releases = [
        {
            "tag_name": "v1.18",
            "assets": [
                {"name": "Xiao_S3_WIO_companion-v1.18-merged.bin", "browser_download_url": "https://example.invalid/companion-1.18.bin"},
                {"name": "Xiao_S3_WIO_repeater-v1.18-merged.bin", "browser_download_url": "https://example.invalid/repeater-1.18.bin"},
                {"name": "Xiao_S3_WIO_companion-v1.18-merged.bin", "browser_download_url": "https://example.invalid/companion-DUP.bin"},
                {"name": "Xiao_S3_WIO_room_server-v1.18-merged.bin", "browser_download_url": "https://example.invalid/room-1.18.bin"},
                {"name": "something-else.zip", "browser_download_url": "https://example.invalid/skip.zip"},
            ],
        },
        {
            "tag_name": "v1.17",
            "assets": [
                {"name": "Xiao_S3_WIO_companion-v1.17-merged.bin", "browser_download_url": "https://example.invalid/companion-1.17.bin"},
                {"name": "Xiao_S3_WIO_repeater-v1.17-merged.bin", "browser_download_url": "https://example.invalid/repeater-1.17.bin"},
            ],
        },
    ]
    got = parse_meshcore_releases(releases)
    # Pierwszy asset na rolę wygrywa (nowszy release), starszy ignorowany.
    assert list(got.keys()) == ["companion", "repeater", "room_server"]
    assert got["companion"] == {
        "name": "MeshCore companion (v1.18)",
        "filename": "Xiao_S3_WIO_companion-v1.18-merged.bin",
        "offset": "0x0",
        "url": "https://example.invalid/companion-1.18.bin",
    }
    assert got["repeater"]["name"] == "MeshCore repeater (v1.18)"
    assert got["room_server"]["url"] == "https://example.invalid/room-1.18.bin"


def test_parse_meshcore_releases_skips_non_merged():
    releases = [
        {
            "tag_name": "v1.18",
            "assets": [
                {"name": "Xiao_S3_WIO_companion-v1.18.bin", "browser_download_url": "https://example.invalid/no-merged.bin"},
                {"name": "Xiao_S3_WIO_companion-v1.18-merged.zip", "browser_download_url": "https://example.invalid/no-bin.zip"},
                {"name": "other-board-v1.18-merged.bin", "browser_download_url": "https://example.invalid/other.bin"},
            ],
        }
    ]
    assert parse_meshcore_releases(releases) == {}


def test_parse_meshcore_releases_empty_and_missing_fields():
    assert parse_meshcore_releases([]) == {}
    assert parse_meshcore_releases([{"tag_name": "v1.18"}]) == {}
    assert parse_meshcore_releases([{}]) == {}


def test_parse_meshtastic_release_picks_first_zip():
    release = {
        "tag_name": "v2.7.11",
        "assets": [
            {"name": "firmware-nrf52840-2.7.11.zip", "browser_download_url": "https://example.invalid/nrf.zip"},
            {"name": "firmware-esp32s3-2.7.11.zip", "browser_download_url": "https://example.invalid/s3.zip"},
            {"name": "firmware-esp32s3-2.7.11-update.zip", "browser_download_url": "https://example.invalid/s3-update.zip"},
        ],
    }
    key, item = parse_meshtastic_release(release)
    assert key == "meshtastic_xiao_s3"
    assert item == {
        "name": "Meshtastic XIAO S3 (v2.7.11)",
        "filename": "firmware-esp32s3-2.7.11.zip",
        "offset": "0x0",
        "url": "https://example.invalid/s3.zip",
    }


def test_parse_meshtastic_release_none_when_no_match():
    assert parse_meshtastic_release({"tag_name": "v2.7.11", "assets": [{"name": "firmware-nrf52840-2.7.11.zip", "browser_download_url": "https://example.invalid/x.zip"}]}) is None
    assert parse_meshtastic_release({"tag_name": "v2.7.11", "assets": []}) is None
    assert parse_meshtastic_release({}) is None


def test_catalog_assembly_like_refresh():
    """Składanie listy katalogu tak, jak robi to refresh_github_catalog."""
    found_by_role = {}
    found_by_role.update(parse_meshcore_releases([
        {"tag_name": "v1.18", "assets": [{"name": "Xiao_S3_WIO_companion-v1.18-merged.bin", "browser_download_url": "https://example.invalid/c.bin"}]},
    ]))
    mt_entry = parse_meshtastic_release(
        {"tag_name": "v2.7.11", "assets": [{"name": "firmware-esp32s3-2.7.11.zip", "browser_download_url": "https://example.invalid/m.zip"}]}
    )
    if mt_entry is not None:
        found_by_role[mt_entry[0]] = mt_entry[1]
    catalog = list(found_by_role.values())
    assert [c["name"] for c in catalog] == ["MeshCore companion (v1.18)", "Meshtastic XIAO S3 (v2.7.11)"]
