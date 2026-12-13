"""Testy jednostkowe dla brickmesh_flash.py (przepisany modul flasha).

Tylko czyste asserty + przeplyw run_flash ze stubem procesu esptool
(bez sprzetu, bez USB, bez sieci). Uruchomienie prostym runnerem
wolajacym funkcje test_*.
"""

import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from brickmesh_flash import (
    build_esptool_args,
    classify_flash_failure,
    detect_xiao_port,
    extract_meshtastic_bin,
    parse_esptool_progress,
    run_flash,
    wait_for_reenumeration,
    wait_for_xiao,
)


# --- parse_esptool_progress -------------------------------------------------

def test_parse_esptool_progress():
    assert parse_esptool_progress(
        "Writing at 0x00012f79  1.5% 16.00kB/1.02MB [0s] ") == 1.5
    assert parse_esptool_progress(
        "Writing at 0x001a2340 100.0% 1.02MB/1.02MB [26s] ") == 100.0
    assert parse_esptool_progress("Connecting...") is None
    assert parse_esptool_progress("Erasing flash (takes ~15s)...") is None
    assert parse_esptool_progress("") is None


# --- classify_flash_failure -------------------------------------------------

def test_classify_flash_failure():
    assert classify_flash_failure(100.0, 1, "FatalError: Serial data stream stopped")[0] == "verify_failed"
    assert classify_flash_failure(6.1, 1, "FatalError: No more data to read from the serial port")[0] == "stopped_mid_write"
    assert classify_flash_failure(0.0, 1, "[Errno 110] Operation timed out")[0] == "sync_timeout"
    assert classify_flash_failure(0.0, 1, "No XIAO ESP32-S3 USB device found")[0] == "no_device"
    assert classify_flash_failure(50.0, 1, "USBError: [Errno 16] Resource busy")[0] == "stopped_mid_write"
    assert classify_flash_failure(50.0, 1, "something else")[0] == "failed"
    assert classify_flash_failure(100.0, 0, "")[0] == "ok"


# --- build_esptool_args -----------------------------------------------------

def test_build_esptool_args():
    args = build_esptool_args("usb:303a:1001", "0x0", "/tmp/x.bin")
    assert args == [
        "--chip", "esp32s3", "--port", "usb:303a:1001",
        "--baud", "115200", "--before", "usb-reset",
        "write-flash", "0x0", "/tmp/x.bin",
    ]
    args = build_esptool_args("usb:303a:1001", "0x0", "/tmp/x.bin",
                              erase_all=True, before="no-reset")
    assert "--erase-all" in args and "--before" in args
    assert args[args.index("--before") + 1] == "no-reset"
    args = build_esptool_args("usb:303a:1001", "0x0", "/tmp/x.bin",
                              command="verify-flash")
    assert "verify-flash" in args and "write-flash" not in args


# --- extract_meshtastic_bin -------------------------------------------------

def test_extract_meshtastic_bin():
    with tempfile.TemporaryDirectory() as d:
        zpath = os.path.join(d, "fw.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("firmware-seeed-xiao-s3-2.7.26.factory.bin", b"BIN!")
            zf.writestr("firmware-seeed-xiao-s3-2.7.26.update.bin", b"UPD")
            zf.writestr("littlefs-seeed-xiao-s3.bin", b"FS")
        out = extract_meshtastic_bin(zpath, d)
        assert out is not None and out.endswith(".factory.bin")
        assert open(out, "rb").read() == b"BIN!"


# --- wait_for_xiao ----------------------------------------------------------

def test_wait_for_xiao_polls_until_found():
    calls = {"n": 0}

    def poll():
        calls["n"] += 1
        return "usb:303a:1001" if calls["n"] >= 3 else None

    assert wait_for_xiao(timeout_s=5.0, poll_fn=poll, sleep_fn=lambda s: None) == "usb:303a:1001"
    assert calls["n"] == 3
    assert wait_for_xiao(timeout_s=0.0, poll_fn=lambda: None, sleep_fn=lambda s: None) is None


# --- run_flash ze stubem procesu --------------------------------------------

def _item(name="Xiao_S3_WIO_companion_radio_ble-v1.19.0-merged.bin"):
    return {"name": name, "filename": name, "url": "", "offset": "0x0"}


def _logs():
    out = []
    return out, lambda m: out.append(m)


def _patched_detect(monkeypatch_holder):
    """Podmien wykrywanie portu XIAO (na VM go nie ma) na czas testu."""
    import brickmesh_flash
    orig = brickmesh_flash.detect_xiao_port
    brickmesh_flash.detect_xiao_port = lambda: "usb:303a:1001"
    monkeypatch_holder.append(orig)


def _restore_detect(monkeypatch_holder):
    import brickmesh_flash
    brickmesh_flash.detect_xiao_port = monkeypatch_holder.pop()


def _fake_run_factory(script):
    """Stub _run_esptool: odtwarza sekwencje (rc, linie) z listy."""
    calls = {"n": 0}

    def fake(args, on_line):
        rc, lines = script[calls["n"]]
        calls["n"] += 1
        for ln in lines:
            on_line(ln)
        tail = "\n".join(lines[-5:])
        return rc, tail

    fake.calls = calls
    return fake


def test_run_flash_success_first_try():
    holder = []
    _patched_detect(holder)
    try:
        with tempfile.TemporaryDirectory() as d:
            bin_path = os.path.join(d, _item()["filename"])
            open(bin_path, "wb").write(b"\x00" * 64)
            logs, log = _logs()
            prog = []
            fake = _fake_run_factory([(0, [
                "Connecting...", "Writing at 0x00000000  50.0% 512kB/1.02MB [1s] ",
                "Writing at 0x001a2340  100.0% 1.02MB/1.02MB [2s] ",
            ])])
            out = run_flash(_item(), d, log=log,
                            progress=lambda p, s: prog.append((p, s)),
                            disconnect=lambda: None, _run_esptool=fake)
            assert out["status"] == "ok" and out["pct"] == 100.0
            assert fake.calls["n"] == 1  # bez retry
            assert (100.0, "Writing flash... 100.0%") in prog
    finally:
        _restore_detect(holder)


def test_run_flash_retries_after_mid_write_failure_then_ok():
    holder = []
    _patched_detect(holder)
    try:
        with tempfile.TemporaryDirectory() as d:
            bin_path = os.path.join(d, _item()["filename"])
            open(bin_path, "wb").write(b"\x00" * 64)
            logs, log = _logs()
            fake = _fake_run_factory([
                (1, ["Connecting...", "Writing at 0x00000000  6.1% 64kB/1.02MB [1s] ",
                     "FatalError: No more data to read from the serial port"]),
                (0, ["Connecting...", "Writing at 0x001a2340  100.0% 1.02MB/1.02MB [2s] "]),
            ])
            out = run_flash(_item(), d, log=log, progress=lambda p, s: None,
                            disconnect=lambda: None, _run_esptool=fake,
                            _wait_for_button=lambda timeout_s=30.0: "usb:303a:1001")
            assert out["status"] == "ok"
            assert fake.calls["n"] == 2
    finally:
        _restore_detect(holder)


def test_run_flash_verify_failed_then_verify_ok():
    holder = []
    _patched_detect(holder)
    try:
        with tempfile.TemporaryDirectory() as d:
            bin_path = os.path.join(d, _item()["filename"])
            open(bin_path, "wb").write(b"\x00" * 64)
            logs, log = _logs()
            fake = _fake_run_factory([
                (1, ["Writing at 0x001a2340  100.0% 1.02MB/1.02MB [26s] ",
                     "FatalError: Serial data stream stopped"]),
                (0, ["Verifying..."]),  # verify-flash
            ])
            out = run_flash(_item(), d, log=log, progress=lambda p, s: None,
                            disconnect=lambda: None, _run_esptool=fake,
                            _wait_for_button=lambda timeout_s=30.0: "usb:303a:1001")
            assert out["status"] == "ok"
            assert fake.calls["n"] == 2
    finally:
        _restore_detect(holder)


def test_run_flash_verify_failed_and_unconfirmed():
    holder = []
    _patched_detect(holder)
    try:
        with tempfile.TemporaryDirectory() as d:
            bin_path = os.path.join(d, _item()["filename"])
            open(bin_path, "wb").write(b"\x00" * 64)
            logs, log = _logs()
            fake = _fake_run_factory([
                (1, ["Writing at 0x001a2340  100.0% 1.02MB/1.02MB [26s] ",
                     "FatalError: Serial data stream stopped"]),
                (1, ["Connecting...", "FatalError: No more data"]),
            ])
            out = run_flash(_item(), d, log=log, progress=lambda p, s: None,
                            disconnect=lambda: None, _run_esptool=fake,
                            _wait_for_button=lambda timeout_s=30.0: "usb:303a:1001")
            assert out["status"] == "verify_failed"
            assert out["pct"] == 100.0
    finally:
        _restore_detect(holder)


def test_run_flash_gives_up_after_three_attempts():
    holder = []
    _patched_detect(holder)
    try:
        with tempfile.TemporaryDirectory() as d:
            bin_path = os.path.join(d, _item()["filename"])
            open(bin_path, "wb").write(b"\x00" * 64)
            logs, log = _logs()
            fake = _fake_run_factory([
                (1, ["Connecting...", "FatalError: [Errno 110] Operation timed out"]),
                (1, ["Connecting...", "FatalError: [Errno 110] Operation timed out"]),
                (1, ["Connecting...", "FatalError: [Errno 110] Operation timed out"]),
            ])
            out = run_flash(_item(), d, log=log, progress=lambda p, s: None,
                            disconnect=lambda: None, _run_esptool=fake,
                            _wait_for_button=lambda timeout_s=30.0: "usb:303a:1001")
            assert out["status"] == "sync_timeout"
            assert fake.calls["n"] == 3
    finally:
        _restore_detect(holder)


def test_run_flash_missing_file_no_url():
    with tempfile.TemporaryDirectory() as d:
        logs, log = _logs()
        out = run_flash(_item(), d, log=log, progress=lambda p, s: None,
                        disconnect=lambda: None)
        assert out["status"] == "failed"


# --- wait_for_reenumeration -------------------------------------------------

def test_wait_for_reenumeration_disappear_then_reappear():
    # Urzadzenie jest, znika (RESET), pojawia sie znowu.
    seq = ["usb:303a:1001", "usb:303a:1001", None, None, "usb:303a:1001"]
    it = iter(seq)
    assert wait_for_reenumeration(timeout_s=5.0, poll_fn=lambda: next(it, "usb:303a:1001"),
                                  sleep_fn=lambda s: None) == "usb:303a:1001"


def test_wait_for_reenumeration_absent_then_appears():
    seq = [None, None, "usb:303a:1001"]
    it = iter(seq)
    assert wait_for_reenumeration(timeout_s=5.0, poll_fn=lambda: next(it, None),
                                  sleep_fn=lambda s: None) == "usb:303a:1001"


def test_wait_for_reenumeration_never_pressed_timeout():
    # Urzadzenie jest caly czas — uzytkownik nie nacisnal przyciskow.
    assert wait_for_reenumeration(timeout_s=0.0, poll_fn=lambda: "usb:303a:1001",
                                  sleep_fn=lambda s: None) is None
    assert wait_for_reenumeration(timeout_s=0.0, poll_fn=lambda: None,
                                  sleep_fn=lambda s: None) is None
