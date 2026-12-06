# BrickMesh — by kawak.pl

Off-grid **MeshCore** & **Meshtastic** communicator, mIRC-style chat, GPS bearing radar, offline map viewer, and USB firmware flasher for **Trimui Brick** running **Knulli**, paired with **Seeed XIAO ESP32-S3 + Wio-SX1262**.

---

## 1. How It Works & What It Runs On

- **Handheld:** Trimui Brick running **Knulli** (Linux `4.9.191`, AArch64, `/userdata` on exFAT).
- **Radio:** Seeed Studio **XIAO ESP32-S3 + Wio-SX1262** (`USB VID:PID 303a:1001` or `2886:0059`).
- **Why BrickMesh is special on Knulli:**
  - Knulli's stripped kernel does **not** include `cdc_acm.ko` or `usbserial.ko`, so `/dev/ttyACM0` never appears. BrickMesh solves this completely in userspace using **`pyusb` + `libusb-1.0.so`** (`usb_cdc_serial.py`) with a dedicated USB I/O reader thread.
  - Knulli does **not** include `pip` or Python's built-in `sqlite3` module. All dependencies are installed directly into the local `BrickMesh/lib/` folder (using `apsw` for `.mbtiles` SQLite maps) without modifying the OS.

---

## 2. What You Need

### Hardware
1. **Trimui Brick** with **Knulli** firmware.
2. **USB-C data cable** (or USB-C OTG adapter/hub) — *must support data, not charge-only*.
3. **Seeed XIAO ESP32-S3 + Wio-SX1262** LoRa module (with 868/915 MHz antenna attached before powering on!).
4. *(Optional)* MicroSD / Wi-Fi connection on Trimui Brick for the one-time dependency & map download.

### Software Dependencies (stored in `BrickMesh/lib/`)
Installed automatically by BrickMesh (`Settings → [Wi-Fi] Install Dependencies (lib/)`):
- `pyserial`, `pyserial-asyncio`, `pyusb` — USB serial & userspace CDC-ACM transport
- `meshcore` — MeshCore companion protocol
- `meshtastic`, `pypubsub`, `protobuf`, `tabulate`, `packaging` — Meshtastic protocol
- `esptool` — Built-in ESP32-S3 firmware flasher
- `bleak` — Bluetooth Low Energy support
- `apsw` (`cp312-manylinux_2_28_aarch64`) — SQLite engine for single-file `.mbtiles` offline maps

---

## 3. Step-by-Step Installation & Setup

### Step 1: Copy App Files to Trimui Brick
1. Copy the `BrickMesh/` folder to:
   ```text
   /userdata/system/apps/BrickMesh/
   ```
2. Create the Ports launcher `/userdata/roms/ports/BrickMesh.sh`:
   ```sh
   #!/bin/sh
   exec /userdata/system/apps/BrickMesh/launch.sh
   ```
   *(If you already have a pre-populated `lib/` folder, copy it to `/userdata/system/apps/BrickMesh/lib/` and skip Step 2.)*

### Step 2: Install Dependencies (One-Time, Wi-Fi)
1. Enable Wi-Fi on Trimui Brick in Knulli settings.
2. Launch **BrickMesh** from **Ports**.
3. Press **`Menu`** → select **`Settings`** → press **`A`**.
4. Select **`[Wi-Fi] Install Dependencies (lib/)`** and press **`A`**.
5. Wait ~30–60 seconds while BrickMesh downloads the pure-Python & `aarch64` wheels from PyPI into `BrickMesh/lib/`.
6. Check `Menu → Console` (or `Status` window) for `Dependencies installed in lib/!`.

### Step 3: Flash XIAO Firmware (Optional)
If your XIAO does not have MeshCore/Meshtastic firmware yet:
1. Plug the XIAO into Trimui Brick via USB-C.
2. Open **`Menu` → `Tools` → `[Wi-Fi] Refresh GitHub Firmware List`**.
3. Pick **`MeshCore Companion Radio USB`** (or `Repeater`, `Room Server`, `Meshtastic`) and press **`A`** to flash.
   *(If flashing fails to enter bootloader automatically, hold **BOOT**, tap **RESET** on the XIAO, release **BOOT**, and press `A` again.)*

### Step 4: Configure Radio & Connect
1. Open **`Menu` → `Settings` → `Radio Preset`** → choose your region (e.g. `EU/UK Narrow 869.618 MHz`) and press **`A`**.
2. BrickMesh auto-connects to XIAO via USB on startup (or use **`Menu` → `Device` → `Connect USB (Auto)`**).

---

## 4. Controls Cheat-Sheet (Trimui Brick)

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

## 5. Features Overview

- **mIRC-style Chat (`Chat`):**
  - Switchable windows (`Status`, `#Public`, `#Rooms`, DMs) with unread `*` highlights and persistent `chat_history.json`.
  - Right-side **Contacts / Nicklist** sorted: `Status` → `#Public` → `#Rooms` (`#`) → `Repeaters` (`-`) → `Users` → `@You`.
  - Slash commands in keyboard: `/advert`, `/ping`, `/trace`, `/login <password>`, `/clear`.
- **On-Screen Keyboard (OSK):**
  - Lowercase by default, `SHIFT` toggle (`UPPERCASE` & symbols), `[X]` Shift, `[Y]` Space, `[B]` Backspace.
- **Contact Context Menu (`[Y]`):**
  - Open Chat / DM, **Traceroute (Path Discovery)**, **Show on Map**, **Login to Room**, **Reset Routing Path**.
- **Nodes & Compass Radar (`Nodes`):**
  - Shows last-seen time, hop count (`Xh`), and a **real geographic GPS bearing/distance radar** centered on your location.
- **Offline OSM Maps (`Map`):**
  - Supports **MBTiles** (`.mbtiles`), `.zip` tile packs, and `.png` tiles (`tiles/`), zoom `z=6..19`, auto-loading from cache when offline, and manual crosshair location picker (`[Start]`).
- **Customization (`Settings`):**
  - Switch protocol (`MeshCore` / `Meshtastic`), language (`EN / PL`), and font size (`14pt–24pt`).

---

## 6. Importing Contacts & Room Servers

Create `/userdata/system/apps/BrickMesh/contacts_import.txt`:
```text
# Format: Name,64char_hex_public_key[,type]  (1=User, 2=Repeater, 3=Room)
Gorzow Room,d83f4f3b3fe9712e8039c6ef457d62d5984a5c44e8650a2719eb4743e52ac465,3
```
Then open **`Menu` → `Nodes` → `Import Contacts (contacts_import.txt)`**.

To log into a Room Server: highlight `#Gorzow Room` in Contacts → press **`Y`** → **`Login to Room (Password)...`** (or type `/login <password>` in Chat).

---

## 7. Troubleshooting

- **USB not detected (`USB Ports: None`):** Try flipping/replacing the USB-C cable or OTG adapter (must carry data lines). Check `Menu → Device → Connect USB (Auto)`.
- **Map looks blank offline:** Press **`A`** once while on Wi-Fi in the `Map` tab to pre-cache `z=8..19` into `tiles/`, or drop a `.mbtiles` / `.zip` pack into `tiles/`.
- **Logs:** Check `/userdata/system/apps/BrickMesh/brickmesh.log` or the **`Status`** window in Chat.
