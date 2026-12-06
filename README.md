# BrickMesh — by kawak.pl

Off-grid **MeshCore** & **Meshtastic** communicator, mIRC-style chat, GPS bearing radar, offline map viewer, and USB firmware flasher for **Trimui Brick** running **Knulli / PortMaster**, paired with **Seeed XIAO ESP32-S3 + Wio-SX1262**.

> **Vibecoded with Gemini 4 Hydrogen** | Tested on **Knulli** & **PortMaster** (`/userdata/roms/ports/BrickMesh.sh`).

---

## Screenshots

| mIRC Chat & Contacts | Nodes & GPS Compass Radar |
|---|---|
| ![BrickMesh Chat](screenshots/chat.png) | ![BrickMesh Nodes](screenshots/nodes.png) |

| Offline OSM Map (`z=6..19`) | About & Controls |
|---|---|
| ![BrickMesh Map](screenshots/map.png) | ![BrickMesh About](screenshots/about.png) |

---

## 1. How It Works & What It Runs On

- **Handheld:** Trimui Brick running **Knulli** (Linux `4.9.191`, AArch64, `/userdata` on exFAT) — runs directly from **PortMaster / Ports**.
- **Radio:** Seeed Studio **XIAO ESP32-S3 + Wio-SX1262** (`USB VID:PID 303a:1001` or `2886:0059`).
- **Why BrickMesh is special on Knulli:**
  - Knulli's stripped kernel does **not** include `cdc_acm.ko` or `usbserial.ko`, so `/dev/ttyACM0` never appears. BrickMesh solves this completely in userspace using **`pyusb` + `libusb-1.0.so`** (`usb_cdc_serial.py`) with a dedicated USB I/O reader thread.
  - Knulli does **not** include `pip` or Python's built-in `sqlite3` module. All dependencies are installed directly into the local `BrickMesh/lib/` folder (using `apsw` for `.mbtiles` SQLite maps) without modifying the OS.

---

## 2. What You Need

### Hardware
1. **Trimui Brick** with **Knulli** (or **PortMaster**).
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

### Step 1: Copy App Files to Trimui Brick (Knulli / PortMaster)
1. Copy the `BrickMesh/` folder to:
   ```text
   /userdata/system/apps/BrickMesh/
   ```
2. Create the Ports / PortMaster launcher `/userdata/roms/ports/BrickMesh.sh`:
   ```sh
   #!/bin/sh
   exec /userdata/system/apps/BrickMesh/launch.sh
   ```
   *(If you already have a pre-populated `lib/` folder, copy it to `/userdata/system/apps/BrickMesh/lib/` and skip Step 2.)*

### Step 2: Install Dependencies (One-Time, Wi-Fi)
1. Enable Wi-Fi on Trimui Brick in Knulli settings.
2. Launch **BrickMesh** from **Ports / PortMaster**.
3. Press **`Menu`** → select **`Settings`** → press **`A`**.
4. Select **`[Wi-Fi] Install Dependencies (lib/)`** and press **`A`**.
5. Wait ~30–60 seconds while BrickMesh downloads the pure-Python & `aarch64` wheels from PyPI into `BrickMesh/lib/`.
6. Check `Menu → Console` (or `Status` window) for `Dependencies installed in lib/!`.

### Step 3: Flash XIAO Firmware (Optional)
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

## 5. Importing Contacts & Room Servers

Create `/userdata/system/apps/BrickMesh/contacts_import.txt`:
```text
# Format: Name,64char_hex_public_key[,type]  (1=User, 2=Repeater, 3=Room)
Gorzow Room,d83f4f3b3fe9712e8039c6ef457d62d5984a5c44e8650a2719eb4743e52ac465,3
```
Then open **`Menu` → `Nodes` → `Import Contacts (contacts_import.txt)`**.

To log into a Room Server: highlight `#Gorzow Room` in Contacts → press **`Y`** → **`Login to Room (Password)...`** (or type `/login <password>` in Chat).

---

## 6. Polski Tutorial (Knulli / PortMaster)

> **BrickMesh by kawak.pl** — aplikacja **vibecoded z Gemini 4 Hydrogen**. Działa na konsoli **Trimui Brick** z systemem **Knulli** i uruchamia się bez problemu z poziomu **PortMaster / Ports**.

### Co jest potrzebne?
1. **Trimui Brick** z systemem **Knulli** (lub **PortMaster**).
2. **Moduł LoRa Seeed XIAO ESP32-S3 + Wio-SX1262** z przykręconą anteną 868/915 MHz.
3. **Kabel USB-C z transmisją danych** (albo adapter/hub OTG — nie sam kabel do ładowania).
4. **Wi-Fi w konsoli** (tylko raz, do pobrania zależności Pythona do folderu `lib/` oraz kafelków mapy).

### Instalacja krok po kroku
1. Skopiuj folder `BrickMesh/` na kartę SD do:
   ```text
   /userdata/system/apps/BrickMesh/
   ```
2. Wrzuć skrypt startowy `/userdata/roms/ports/BrickMesh.sh` (widoczny w **Ports / PortMaster**):
   ```sh
   #!/bin/sh
   exec /userdata/system/apps/BrickMesh/launch.sh
   ```
3. Uruchom **BrickMesh** z menu **Ports / PortMaster**.
4. Przy pierwszym uruchomieniu (z włączonym Wi-Fi):
   - Naciśnij **`Menu`** → wejdź w **`Settings`** (`Ustawienia`) → wybierz **`[Wi-Fi] Install Dependencies (lib/)`** i naciśnij **`A`**.
   - Aplikacja sama pobierze bez `pip` wszystkie paczki (`pyserial`, `pyusb`, `esptool`, `bleak`, `meshcore`, `meshtastic`, `apsw` do map `.mbtiles`) prosto do `BrickMesh/lib/`.
5. Jeśli XIAO nie ma jeszcze firmware'u: wejdź w **`Menu` → `Tools` → `[Wi-Fi] Refresh GitHub Firmware List`** i wgraj np. `MeshCore Companion Radio USB` przyciskiem **`A`**.
6. W **`Settings`** ustaw swój region (`EU/UK Narrow 869.618 MHz`), język (`PL / EN`) oraz rozmiar czcionki (`14pt–24pt`).

### Obsługa w skrócie
- **Czat w stylu mIRC:** po prawej stronie masz listę kontaktów (`Status`, `#Public`, `#Pokoje`, `-Repeatery`, `Użytkownicy`, `@Ty`).
  - **`D-Pad Prawo / Lewo`** — przejście między oknem czatu a listą kontaktów.
  - **`Y` na kontakcie** — menu kontekstowe (`Open Chat`, `Traceroute`, `Show on Map`, `Login to Room`, `Reset Path`).
  - **`X` / `Y` w oknie czatu** — szybkie przełączanie otwartych okien (`Status`, `#Public`, `#Gorzow Room`, DM).
  - **Komendy z klawiatury:** `/advert`, `/ping`, `/trace`, `/login <hasło>`, `/clear`.
- **Mapa offline (`Map`):** naciśnij **`A`** na Wi-Fi, aby zapisać kafelki `z=8..19` do cache (`tiles/`). Możesz też wrzucić duży plik `.mbtiles` lub `.zip` do `tiles/`. Przycisk **`Start`** na mapie zapisuje środek celownika jako Twoją pozycję (`YOU`).
- **Wyjście z aplikacji:** kombinacja **`Select + Start`**.
