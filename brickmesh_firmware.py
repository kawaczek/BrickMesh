#!/usr/bin/env python3
"""BrickMesh — katalog firmware (krok 3b modularizacji).

Przeniesione VERBATIM z brickmesh.py:
- load_catalog() / save_catalog() — firmware_catalog.json
  (lista dostępnych firmware do wgrania na XIAO)
- parse_meshcore_releases() — wybór pierwszego *-merged.bin na rolę
  z listy release'ów GitHub API (meshcore-dev/MeshCore)
- parse_meshtastic_release() — wybór firmware-esp32s3-*.zip
  z latest release meshtastic/firmware
- stałe FIRMWARE_DIR / CATALOG_PATH

Funkcje są czyste względem UI i sieci: parsują tylko gotowy JSON
z GitHub API — pobieranie przez urllib zostaje w metodzie
BrickMeshApp.refresh_github_catalog(), która woła te funkcje.
Wgrywanie (download_and_flash, esptool, port szeregowy) zostaje
w brickmesh.py — to flashowanie, nie katalog.

Tylko stdlib (json, os) — nic, czego mogłoby nie być w Pythonie
3.12.8 na cegle (Knulli). Lekcja z kroku 2: ryzykowne importy
tylko leniwe, wewnątrz funkcji — tu nie ma żadnych.
"""

import json
import os

APP_DIR = os.path.dirname(os.path.abspath(__file__))
FIRMWARE_DIR = os.path.join(APP_DIR, "firmware")
CATALOG_PATH = os.path.join(APP_DIR, "firmware_catalog.json")


def load_catalog(path=None):
    """Load firmware catalog from firmware_catalog.json."""
    path = CATALOG_PATH if path is None else path
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_catalog(items, path=None):
    """Persist firmware catalog to firmware_catalog.json."""
    path = CATALOG_PATH if path is None else path
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


def parse_meshcore_releases(releases):
    """Pick the first Xiao_S3_WIO *-merged.bin per role.

    Takes the already-fetched list of releases from the MeshCore
    GitHub API (meshcore-dev/MeshCore) and returns an ordered dict
    role -> catalog item, first asset per role wins. A catalog item
    is {"name", "filename", "offset", "url"}.
    """
    found_by_role = {}
    for rel in releases:
        tag = rel.get("tag_name", "")
        for asset in rel.get("assets", []):
            name = asset.get("name", "")
            if name.startswith("Xiao_S3_WIO_") and name.endswith("-merged.bin"):
                role = name.split("-v")[0].replace("Xiao_S3_WIO_", "")
                if role not in found_by_role:
                    found_by_role[role] = {
                        "name": f"MeshCore {role} ({tag})",
                        "filename": name,
                        "offset": "0x0",
                        "url": asset.get("browser_download_url", ""),
                    }
    return found_by_role


def parse_meshtastic_release(release):
    """Pick the firmware-esp32s3-*.zip from the latest Meshtastic release.

    Takes the already-fetched release dict from the meshtastic/firmware
    latest-release API and returns ("meshtastic_xiao_s3", item) for the
    first matching asset, or None when there is no matching asset.
    """
    tag = release.get("tag_name", "")
    for asset in release.get("assets", []):
        name = asset.get("name", "")
        if name.startswith("firmware-esp32s3-") and name.endswith(".zip"):
            return (
                "meshtastic_xiao_s3",
                {
                    "name": f"Meshtastic XIAO S3 ({tag})",
                    "filename": name,
                    "offset": "0x0",
                    "url": asset.get("browser_download_url", ""),
                },
            )
    return None
