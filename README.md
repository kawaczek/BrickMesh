# BrickMesh — by kawak.pl

Off-grid **MeshCore** & **Meshtastic** communicator, node radar, offline map viewer, and firmware flasher for **Trimui Brick** running **Knulli**, paired with **Seeed XIAO ESP32-S3 + Wio-SX1262**.

> Designed for Knulli Linux `4.9.191` (AArch64) where kernel `cdc_acm` / `usbserial` drivers are absent — BrickMesh talks directly to USB-C LoRa hardware in userspace via **`pyusb` + `libusb-1.0`**.

---

## Features

- **mIRC-style Full-Width Chat (`Chat`):**
  - Switchable channel & DM windows (`Status`, `#Public`, `#Rooms`, DMs) with unread `*` highlights and persistent `chat_history.json`.
  - Right-side **Contacts / Nicklist** sorted cleanly: `Status` → `#Public` → `#Rooms` (`#`) → `Repeaters` (`-`) → `Users` → `@You`.
  - Dedicated **`Status`** window (just like mIRC) for USB/radio logs and device info.
  - Slash commands in the keyboard: `/advert`, `/ping`, `/trace`, `/login <password>`, `/clear`.
- **On-Screen Keyboard (OSK):**
  - Starts in lowercase with `SHIFT` toggle (`UPPERCASE` & symbols), large readable keycaps, `[X]` Shift, `[Y]` Space, `[B]` Backspace.
- **Contact Context Menu (`[Y]`):**
  - Open Chat / DM, **Traceroute (Path Discovery)**, **Show on Map**, **Login to Room**, **Reset Routing Path**.
- **Nodes & Compass Radar (`Nodes`):**
  - Displays last-seen time (`Xs/Xm/Xh ago`), hop count (`Xh`), and a **real geographic GPS bearing/distance radar** centered on your location.
  - One-click **Import** (`contacts_import.txt`) and **Export** (`my_contact.txt`) — no typing 64-char hex keys.
- **Offline OSM Maps (`Map`):**
  - Supports single-file **MBTiles** (`.mbtiles` via `sqlite3` or `apsw`), `.zip` tile packs, and cached `.png` tiles (`tiles/`).
  - Zoom levels **`z=6..19`**, zoom-pyramid pre-caching (`z=8..19`), auto-loading from cache when offline, distance labels (`km`), and **manual crosshair position picker (`[Start]`)** saved to `settings.json`.
- **Device, Radio & Flasher (`Device`, `Settings`, `Tools`):**
  - Auto-connect USB on startup + BLE scanning/pairing.
  - Regional LoRa presets (`EU/UK Narrow 869.618 MHz`, `EU/UK Wide`, `US/CA/AU`, `NZ`) + `22 dBm` TX power.
  - **Built-in `esptool` flasher** pulling `Xiao_S3_WIO` releases from GitHub with live progress bar.
  - Configurable **Language (`EN / PL`)** and **Font Size (`14pt–24pt`)**.

---

## Hardware & Requirements

- **Handheld:** Trimui Brick running **Knulli** (SSH / exFAT `/userdata`)
- **LoRa Radio:** Seeed Studio **XIAO ESP32-S3 + Wio-SX1262** (`303a:1001` / `2886:0059`) connected via USB-C (or BLE)
- **Dependencies (no system `pip` required):** stored locally inside `BrickMesh/lib/` via **Settings → `[Wi-Fi] Install Dependencies (lib/)`** (`pyserial`, `pyserial-asyncio`, `pyusb`, `esptool`, `bleak`, `meshcore`, `meshtastic`, `apsw`, etc.)

---

## Installation on Trimui Brick (Knulli)

1. Copy the `BrickMesh/` folder to:
   ```text
   /userdata/system/apps/BrickMesh/
   ```
2. Add a launcher script in Ports (`/userdata/roms/ports/BrickMesh.sh`):
   ```sh
   #!/bin/sh
   exec /userdata/system/apps/BrickMesh/launch.sh
   ```
3. Launch **BrickMesh** from **Ports** (or Apps).
4. On first run (with Wi-Fi enabled), open **`Menu` → `Settings` → `[Wi-Fi] Install Dependencies (lib/)`** to populate `lib/`.

---

## Controls Cheat-Sheet (Trimui Brick)

| Button | Action |
|---|---|
| **`Menu`** | Open / close main tab switcher (`Device`, `Chat`, `Nodes`, `Map`, `Settings`, `Tools`, `Console`, `About`) |
| **`D-Pad`** | Navigate lists / Pan map / Move between Chat & right-side Contacts (`Left` / `Right`) |
| **`A`** | Confirm / Open keyboard / Select contact / Pre-cache map |
| **`B`** | Back / Close popup / Backspace in keyboard |
| **`X`** | Cycle open Chat windows / Zoom In (`Map`) / Refresh (`Nodes`) / Shift (`OSK`) |
| **`Y`** | **Contact Context Menu** (on Contacts/Nodes) / Zoom Out (`Map`) / Space (`OSK`) |
| **`Select`** | Run **Traceroute** on highlighted node |
| **`Start`** (on `Map`) | Save crosshair center as **My Location (`YOU`)** |
| **`Select + Start`** | Exit BrickMesh cleanly |

---

## Importing Contacts & Room Servers

Create `/userdata/system/apps/BrickMesh/contacts_import.txt`:
```text
# Format: Name,64char_hex_public_key[,type]  (1=User, 2=Repeater, 3=Room)
Gorzow Room,d83f4f3b3fe9712e8039c6ef457d62d5984a5c44e8650a2719eb4743e52ac465,3
```
Then open **`Menu` → `Nodes` → `Import Contacts (contacts_import.txt)`**.

To log into a Room Server: highlight `#Gorzow Room` in Contacts → press **`Y`** → **`Login to Room (Password)...`** (or type `/login <password>` in Chat).

---

## Offline Maps (`tiles/`)

- Press **`A`** in the **Map** tab while on Wi-Fi to pre-cache a zoom pyramid (`z=8..19`) around your center coordinates.
- For large regions (e.g. a whole country), drop any `.mbtiles` or `.zip` (`{z}/{x}/{y}.png`) tile pack into `/userdata/system/apps/BrickMesh/tiles/` — BrickMesh loads cached tiles automatically at startup with zero network access.

---

## Files

- `brickmesh.py` — Main Pygame application, mIRC UI, MeshCore/Meshtastic integration, offline map renderer, and `esptool` flasher.
- `usb_cdc_serial.py` — Userspace `pyusb` + `libusb-1.0` CDC-ACM driver & dedicated RX thread for Knulli.
- `launch.sh` — Knulli launcher setting `LD_LIBRARY_PATH` and `PYTHONPATH` to `lib/`.
- `firmware_catalog.json` — Cached GitHub firmware list for XIAO ESP32-S3 + Wio-SX1262.
- `contacts_import.txt` — Optional contact/room import list.
- `settings.json` / `chat_history.json` — Persisted protocol, preset, language, font size, manual GPS position, and chat history.
