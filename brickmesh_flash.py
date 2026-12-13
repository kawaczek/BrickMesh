#!/usr/bin/env python3
"""BrickMesh — flashowanie firmware XIAO ESP32-S3 od nowa (2026-12-11).

Dlaczego przepisane: stary download_and_flash() w brickmesh.py wolal
esptool.main() W PROCESIE aplikacji, z monkeypatchem serial.Serial na
UsbCdcSerial i przechwytywaniem sys.stdout. To padalo na trzy sposoby:

1. UsbCdcSerial umieral po re-enumeracji USB (uklad resetuje sie przy
   flashu, dostaje nowy numer urzadzenia, stary uchwyt jest martwy),
   a _poll_rx po cichu zwracal puste dane — esptool widzial EOF w srodku
   zapisu ("No more data to read from the serial port", padalo na 6-12%).
2. Wejscie w bootloader bylo reczne (BOOT + RESET w 6-sekundowym oknie,
   --before no-reset). Spudlowany moment = timeout syncu.
3. FatalError z esptool nie byl w ogole lapany (tylko SystemExit),
   wiec wywalal sie jako traceback i wieszal popup.

Nowa architektura:

- Kazda proba flasha to OSOBNY PROCES (brickmesh_esptool_run.py):
  swiezy uchwyt USB na probe, zadnego monkeypatcha ani przechwytywania
  stdout w aplikacji. Rodzic czyta wyjscie procesu linia po linii
  (postep) i moze go ubic po timeoutcie.
- Proba 1 wchodzi w bootloader sama (--before usb-reset, reset przez
  natywne USB ESP32-S3, bez przyciskow). Dopiero jak to nie zadziala,
  proby 2-3 prosza o reczne BOOT + RESET (--before no-reset) i czekaja
  na pojawienie sie urzadzenia, zamiast sztywnych 6 s.
- Zapis do 100% + padla weryfikacja MD5 to NIE jest porazka flasha:
  firmware jest na ukladzie, tylko USB zaszumialo przy odczycie.
  Wtedy osobny przebieg `verify-flash` (swiezy proces) potwierdza
  zapis; jak i on nie moze sie zsyncowac, zglaszamy "verify_failed"
  (sprawdz, czy radio wstaje), a nie "failed".
- Do 3 prob calego zapisu; flash jest idempotentny (ponowny zapis
  tego samego obrazu jest bezpieczny).

Tylko stdlib + esptool/pyusb z lib/ (importowane leniwie, wewnatrz
funkcji — jak w pozostalych modulach). Funkcje czyste (parsowanie,
klasyfikacja, budowanie argumentow) maja testy w tests/test_flash.py;
uruchomienie procesu mozna podmienic parametrem _run_esptool.
"""

import glob
import os
import re
import subprocess
import sys
import threading
import time
import zipfile

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RUNNER_PATH = os.path.join(APP_DIR, "brickmesh_esptool_run.py")

FLASH_BAUD = 115200
MAX_ATTEMPTS = 3
ATTEMPT_TIMEOUT_S = 300
PROGRESS_RE = re.compile(r"(\d+\.\d+)%")
WRITE_RE = re.compile(r"Writing at 0x[0-9a-fA-F]+\s+(\d+\.\d+)%")

# --- Funkcje czyste -------------------------------------------------------


def parse_esptool_progress(line):
    """Procent zapisu z linii esptool ("Writing at 0x... 12.3%") albo None."""
    m = WRITE_RE.search(line)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def classify_flash_failure(pct, returncode, tail_text):
    """Klasyfikuj nieudana probe flasha.

    Zwraca (rodzaj, komunikat). Rodzaje:
    ok, no_device, sync_timeout, stopped_mid_write, verify_failed, failed.
    """
    tail = tail_text or ""
    if returncode == 0:
        return "ok", "Flash OK!"
    if pct >= 99.9:
        # esptool weryfikuje (MD5) PO zapisie — zapis jest na ukladzie.
        return "verify_failed", (
            "Written 100%! Verify failed (USB noise). "
            "Check if radio boots."
        )
    if "No XIAO" in tail or "not found" in tail.lower() and "device" in tail.lower():
        return "no_device", "XIAO not found! Hold BOOT + RESET and retry."
    if "timed out" in tail.lower() or "timeout" in tail.lower():
        return "sync_timeout", "Sync timeout! Hold BOOT + RESET and retry."
    if "No more data" in tail or "Serial data stream stopped" in tail:
        return "stopped_mid_write", (
            f"Flash stopped at {pct:.1f}% (USB link dropped). Retrying..."
        )
    if "Resource busy" in tail:
        return "stopped_mid_write", (
            f"Flash stopped at {pct:.1f}% (USB busy). Retrying..."
        )
    return "failed", f"Flash failed at {pct:.1f}%! Hold BOOT + RESET and retry."


def build_esptool_args(port, offset, bin_path, erase_all=False,
                       baud=FLASH_BAUD, before="usb-reset", command="write-flash"):
    """Lista argumentow dla esptool (bez nazwy programu)."""
    args = [
        "--chip", "esp32s3",
        "--port", port,
        "--baud", str(baud),
        "--before", before,
        command,
    ]
    if command == "write-flash" and erase_all:
        args.append("--erase-all")
    args.extend([offset, bin_path])
    return args


def extract_meshtastic_bin(zip_path, firmware_dir):
    """Wypakuj .bin seeed-xiao-s3 z zipa Meshtastic. Zwraca sciezke albo None."""
    extracted_bin = None
    with zipfile.ZipFile(zip_path, "r") as zf:
        candidates = [
            n for n in zf.namelist()
            if os.path.basename(n).startswith("firmware-")
            and "seeed-xiao-s3" in n.lower()
            and n.endswith(".bin")
        ]
        factory = [n for n in candidates if "update" not in n.lower()]
        pick = (factory or candidates or [None])[0]
        if pick:
            out_name = os.path.basename(pick)
            extracted_bin = os.path.join(firmware_dir, out_name)
            with zf.open(pick) as src, open(extracted_bin, "wb") as dst:
                dst.write(src.read())
    return extracted_bin


def resolve_firmware_file(item, firmware_dir, log):
    """Znajdz/pobierz/wypakuj plik .bin do flasha. Zwraca (sciezka, nazwa)."""
    filename = item["filename"]
    local_path = os.path.join(firmware_dir, filename)
    url = item.get("url", "")
    if not os.path.exists(local_path):
        if not url:
            raise FileNotFoundError(f"Missing local file and no URL: {filename}")
        log(f"Downloading {filename}...")
        import urllib.request
        urllib.request.urlretrieve(url, local_path)
        log(f"Downloaded {filename}")
    if local_path.endswith(".zip"):
        log("Extracting XIAO S3 .bin from zip...")
        extracted_bin = extract_meshtastic_bin(local_path, firmware_dir)
        if not extracted_bin:
            raise FileNotFoundError("No seeed-xiao-s3 .bin found in zip!")
        local_path = extracted_bin
        filename = os.path.basename(extracted_bin)
    return local_path, filename


def detect_xiao_port():
    """Port XIAO: /dev/ttyACM*|ttyUSB* albo usb:VID:PID. None, gdy brak."""
    ports = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    if ports:
        return ports[0]
    try:
        from usb_cdc_serial import find_xiao_usb
        found = find_xiao_usb()
        if found:
            return f"usb:{found[0]:04x}:{found[1]:04x}"
    except Exception:
        pass
    return None


def wait_for_xiao(timeout_s=15.0, poll_fn=None, sleep_fn=None):
    """Czekaj na pojawienie sie XIAO na USB. Zwraca port albo None."""
    poll_fn = poll_fn or detect_xiao_port
    sleep_fn = sleep_fn or time.sleep
    deadline = time.time() + timeout_s
    while True:
        port = poll_fn()
        if port:
            return port
        if time.time() >= deadline:
            return None
        sleep_fn(0.5)


def wait_for_reenumeration(timeout_s=30.0, poll_fn=None, sleep_fn=None):
    """Czekaj na reczne BOOT + RESET: urzadzenie ma ZNIKAC (reset) i
    POJAWIC sie znowu (tryb bootloadera). Zwraca port albo None.

    Samo czekanie na pojawienie sie nie wystarczy — urzadzenie jest
    na USB caly czas, wiec bez tego flash startowalby od razu, zanim
    uzytkownik zdazylby nacisnac przyciski.
    """
    poll_fn = poll_fn or detect_xiao_port
    sleep_fn = sleep_fn or time.sleep
    deadline = time.time() + timeout_s
    if poll_fn():
        # Urzadzenie jest — czekaj, az zniknie (uzytkownik nacisnal RESET).
        disappeared = False
        while time.time() < deadline:
            if not poll_fn():
                disappeared = True
                break
            sleep_fn(0.2)
        if not disappeared:
            return None
    while time.time() < deadline:
        port = poll_fn()
        if port:
            sleep_fn(0.5)  # daj USB chwile na ustabilizowanie sie
            return port
        sleep_fn(0.5)
    return None


# --- Uruchomienie esptool w osobnym procesie -------------------------------


def _iter_process_lines(proc, on_line):
    """Czytaj wyjscie procesu porcjami, dziel na linie po \\r i \\n."""
    buf = ""
    try:
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            buf += chunk
            while True:
                m = re.search(r"[\r\n]", buf)
                if not m:
                    break
                line, buf = buf[:m.start()], buf[m.end():]
                on_line(line)
    except Exception:
        pass
    if buf.strip():
        on_line(buf)


def run_esptool_process(args, on_line, timeout_s=ATTEMPT_TIMEOUT_S):
    """Uruchom esptool w swiezym procesie; strumien linii do on_line.

    Zwraca (returncode, ogon_wyjscia). returncode None = ubity po timeoutcie.
    """
    cmd = [sys.executable, "-u", RUNNER_PATH] + args
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    tail = []

    def _collect(line):
        tail.append(line)
        on_line(line)

    reader = threading.Thread(target=_iter_process_lines, args=(proc, _collect), daemon=True)
    reader.start()
    try:
        rc = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        rc = None
    reader.join(timeout=5)
    return rc, "\n".join(tail[-30:])


# --- Glowny przeplyw ------------------------------------------------------


def run_flash(item, firmware_dir, log, progress, disconnect,
              python_exe=None, _run_esptool=None, _wait_for_button=None):
    """Przeprowadz flash od poczatku do konca.

    log(msg) — linia do logu; progress(pct, status) — stan popupa;
    disconnect() — odlacz radio przed flashem (MeshCore trzyma USB).
    Zwraca {"status": ..., "pct": ..., "message": ..., "log": ...}.
    """
    _run_esptool = _run_esptool or run_esptool_process
    _wait_for_button = _wait_for_button or wait_for_reenumeration
    name = item["name"]
    offset = item.get("offset", "0x0")
    erase_all = "meshtastic" in name.lower()

    try:
        local_path, filename = resolve_firmware_file(item, firmware_dir, log)
    except Exception as exc:
        msg = f"Flash failed: {exc}"
        log(msg)
        return {"status": "failed", "pct": 0.0, "message": msg, "log": msg}

    progress(0.0, "Preparing...")
    disconnect()

    def _track(pct_holder):
        def _on_line(line):
            pct = parse_esptool_progress(line)
            if pct is not None:
                pct_holder["pct"] = pct
                progress(pct, f"Writing flash... {pct:.1f}%")
            elif "Connecting..." in line:
                progress(pct_holder["pct"], "Connecting... Hold BOOT + RESET on XIAO!")
            elif "Erasing" in line:
                progress(pct_holder["pct"], "Erasing flash (takes ~15s)...")
        return _on_line

    last_kind, last_msg, last_pct = "failed", "Flash failed!", 0.0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if attempt == 1:
            # Proba 1: automatyczny reset w bootloader przez natywne USB.
            before = "usb-reset"
            progress(0.0, "Connecting (auto reset)...")
            port = detect_xiao_port()
            if not port:
                log("XIAO not found! Hold BOOT + RESET and retry.")
                last_kind, last_msg = "no_device", "XIAO not found! Hold BOOT + RESET and retry."
                continue
        else:
            # Proby 2-3: reczne BOOT + RESET; czekamy na ZNIKNIECIE
            # i ponowne pojawienie sie urzadzenia (to znaczy, ze
            # uzytkownik naprawde nacisnal przyciski) — zamiast
            # startowac od razu, bo urzadzenie i tak jest na USB.
            before = "no-reset"
            progress(0.0, "Hold BOOT + RESET on XIAO...")
            log("Hold BOOT + RESET on XIAO, waiting for device...")
            port = _wait_for_button(timeout_s=30.0)
            if not port:
                log("XIAO not found! Hold BOOT + RESET and retry.")
                last_kind, last_msg = "no_device", "XIAO not found! Hold BOOT + RESET and retry."
                continue

        log(f"Flashing {filename} to {port} @ {offset} (attempt {attempt}/{MAX_ATTEMPTS})...")
        pct_holder = {"pct": 0.0}
        args = build_esptool_args(port, offset, local_path,
                                  erase_all=erase_all, before=before)
        rc, tail = _run_esptool(args, _track(pct_holder))
        pct = pct_holder["pct"]
        if rc == 0:
            msg = f"Flash OK: {name} (100%)"
            log(msg)
            return {"status": "ok", "pct": 100.0, "message": "Flash OK! Press [A] to close.", "log": msg}
        kind, msg = classify_flash_failure(pct, rc, tail)
        last_kind, last_msg, last_pct = kind, msg, pct
        log(f"Attempt {attempt}/{MAX_ATTEMPTS}: {msg}")
        if kind == "verify_failed":
            # Zapis jest na ukladzie — potwierdz osobnym verify-flash.
            progress(100.0, "Written 100%! Verifying...")
            log("Written 100%, verify failed — confirming with verify-flash...")
            v_args = build_esptool_args(port, offset, local_path,
                                        before="usb-reset", command="verify-flash")
            v_rc, _v_tail = _run_esptool(v_args, lambda line: None)
            if v_rc == 0:
                msg = f"Flash OK (verified on 2nd pass): {name}"
                log(msg)
                return {"status": "ok", "pct": 100.0, "message": "Flash OK! Press [A] to close.", "log": msg}
            msg = ("Written 100%! Verify failed (USB noise). "
                   "Check if radio boots.")
            log(msg)
            return {"status": "verify_failed", "pct": 100.0, "message": msg, "log": msg}
        if attempt < MAX_ATTEMPTS:
            progress(pct, f"Attempt {attempt} failed — retrying...")
            time.sleep(1.0)

    log(last_msg)
    return {"status": last_kind, "pct": last_pct, "message": last_msg, "log": last_msg}
