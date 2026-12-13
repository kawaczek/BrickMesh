"""Userspace USB CDC-ACM serial wrapper over pyusb (libusb-1.0) for Knulli."""

import threading
import time
import usb.core
import usb.util

KNOWN_USB_IDS = [
    (0x2886, 0x0059),  # Seeed XIAO ESP32-S3 (TinyUSB CDC)
    (0x303A, 0x1001),  # Espressif USB JTAG/serial debug unit
]


def find_xiao_usb():
    """Return (vid, pid) of the first connected XIAO/ESP32-S3 USB device, or None."""
    for vid, pid in KNOWN_USB_IDS:
        if usb.core.find(idVendor=vid, idProduct=pid) is not None:
            return (vid, pid)
    return None


class UsbCdcSerial:
    """Minimal pyserial-compatible wrapper over pyusb for esptool and MeshCore."""

    def __init__(self, vid=None, pid=None, baudrate=115200, timeout=1.0):
        if vid is None or pid is None:
            found = find_xiao_usb()
            if not found:
                raise RuntimeError("No XIAO ESP32-S3 USB device found")
            vid, pid = found

        self.vid = vid
        self.pid = pid
        self.baudrate = baudrate
        self.timeout = timeout
        self.port = f"usb:{vid:04x}:{pid:04x}"
        self.name = self.port
        self._rx_buf = bytearray()
        self._dtr = False
        self._rts = False
        self._usb_lock = threading.Lock()
        self.dev = None
        self.ep_out = None
        self.ep_in = None
        self.comm_intf = 0
        self._open_device()

    def _open_device(self):
        """Otworz urzadzenie USB i znajdz endpointy CDC (uzywane tez
        przez _reconnect() po re-enumeracji ukladu w trakcie flasha)."""
        self.dev = usb.core.find(idVendor=self.vid, idProduct=self.pid)
        if self.dev is None:
            raise RuntimeError(f"USB device {self.vid:04x}:{self.pid:04x} not found")

        for cfg in self.dev:
            for intf in cfg:
                if self.dev.is_kernel_driver_active(intf.bInterfaceNumber):
                    try:
                        self.dev.detach_kernel_driver(intf.bInterfaceNumber)
                    except usb.core.USBError:
                        pass

        try:
            self.dev.set_configuration()
        except usb.core.USBError:
            pass
        cfg = self.dev.get_active_configuration()

        self.ep_out = None
        self.ep_in = None
        self.comm_intf = 0
        for intf in cfg:
            if intf.bInterfaceClass == 0x02:
                self.comm_intf = intf.bInterfaceNumber
            if intf.bInterfaceClass == 0x0A:
                for ep in intf:
                    if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_OUT:
                        self.ep_out = ep
                    elif usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_IN:
                        self.ep_in = ep

        if self.ep_out is None or self.ep_in is None:
            raise RuntimeError("CDC Data Bulk endpoints not found")
        try:
            import struct
            self.dev.ctrl_transfer(0x21, 0x20, 0, self.comm_intf, struct.pack("<IBBB", self.baudrate, 0, 0, 8), timeout=500)
        except usb.core.USBError:
            pass
        self.setDTR(False)
        time.sleep(0.05)
        self.setDTR(True)
        self.reset_input_buffer()

    def _reconnect(self):
        """Urzadzenie zniknelo z magistrali (reset/re-enumeracja w trakcie
        flasha) — znajdz je jeszcze raz i otworz od nowa. Zwraca True,
        gdy sie udalo. Bez tego stary uchwyt jest martwy, a odczyty
        zwracaja puste dane, co esptool bierze za koniec strumienia."""
        try:
            if self.dev is not None:
                usb.util.dispose_resources(self.dev)
        except Exception:
            pass
        self.dev = None
        deadline = time.time() + 3.0
        while time.time() < deadline:
            try:
                self._open_device()
                self._send_control_line_state()
                return True
            except Exception:
                time.sleep(0.2)
        return False

    def _send_control_line_state(self):
        val = (1 if self._dtr else 0) | (2 if self._rts else 0)
        try:
            self.dev.ctrl_transfer(0x21, 0x22, val, self.comm_intf, None, timeout=500)
        except usb.core.USBError:
            pass

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, value):
        self._dtr = bool(value)
        self._send_control_line_state()

    @property
    def rts(self):
        return self._rts

    @rts.setter
    def rts(self, value):
        self._rts = bool(value)
        self._send_control_line_state()

    def setDTR(self, value=True):
        self.dtr = value

    def setRTS(self, value=True):
        self.rts = value

    @property
    def in_waiting(self):
        self._poll_rx(timeout_ms=5)
        return len(self._rx_buf)

    def inWaiting(self):
        return self.in_waiting

    def _poll_rx(self, timeout_ms=15):
        # Wczesniej kazdy USBError (nie tylko timeout) byl po cichu
        # lykany i zwracano puste dane — po re-enumeracji urzadzenia
        # esptool widzial EOF w srodku zapisu ("No more data to read").
        # Teraz: sprobuj wyczyscic stall i polaczyc sie od nowa; jak sie
        # nie da, RZUC blad, zeby wywolujacy mogl ponowic probe swiezo.
        for _attempt in range(2):
            error = False
            with self._usb_lock:
                while True:
                    try:
                        data = self.ep_in.read(64, timeout=timeout_ms)
                        if data:
                            self._rx_buf.extend(data)
                            timeout_ms = 5
                        else:
                            break
                    except usb.core.USBTimeoutError:
                        break
                    except usb.core.USBError:
                        error = True
                        break
            if not error:
                return
            try:
                self.dev.clear_halt(self.ep_in)
            except Exception:
                pass
            if self._reconnect():
                continue
            raise usb.core.USBError("USB device lost (XIAO re-enumerated?)")

    def read(self, size=1):
        # Semantyka pyserial: read(size) czeka na `size` bajtow albo do
        # uplywu self.timeout (ustawianego przez esptool / MeshCore).
        # Wczesniej czekal tylko 25 ms — w trakcie zapisu flasha stub
        # potrafi milczec dluzej (kasowanie sektora trwa dziesiatki ms),
        # a esptool bral pusta odpowiedz za koniec strumienia
        # ("No more data to read") i przerywal zapis na 1-6%.
        timeout = self.timeout
        if timeout is None:
            timeout = 10.0  # bezpiecznik zamiast czekania w nieskonczonosc
        deadline = time.time() + max(0.0, float(timeout))
        while len(self._rx_buf) < size:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            self._poll_rx(timeout_ms=min(100, max(5, int(remaining * 1000))))
        out = bytes(self._rx_buf[:size])
        del self._rx_buf[:size]
        return out

    def write(self, data):
        if isinstance(data, str):
            data = data.encode("latin1")
        for _attempt in range(2):
            try:
                with self._usb_lock:
                    return self.ep_out.write(data, timeout=1000)
            except usb.core.USBError:
                try:
                    self.dev.clear_halt(self.ep_out)
                except Exception:
                    pass
                if self._reconnect():
                    continue
                raise

    def flush(self):
        pass

    @property
    def is_open(self):
        return self.dev is not None

    def open(self):
        pass

    def isOpen(self):
        return self.is_open

    def get_settings(self):
        return {"baudrate": self.baudrate, "timeout": self.timeout}

    def apply_settings(self, d):
        if "baudrate" in d:
            self.baudrate = d["baudrate"]
        if "timeout" in d:
            self.timeout = d["timeout"]

    def reset_input_buffer(self):
        self._rx_buf.clear()

    def flushInput(self):
        self.reset_input_buffer()

    def reset_output_buffer(self):
        pass

    def flushOutput(self):
        self.reset_output_buffer()

    def close(self):
        try:
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass


class UsbMeshCoreConnection:
    """Direct asyncio connection for MeshCore using a single dedicated USB I/O thread."""

    def __init__(self, raw_cb=None):
        import queue

        self.ser = UsbCdcSerial()
        self.ser.setDTR(True)
        self.ser.setRTS(False)
        self.rx_cb = None
        self.raw_cb = raw_cb
        self._tx_q = queue.Queue()
        self._stop = False
        self._thread = None
        self._loop = None

    def set_reader(self, cb):
        self.rx_cb = cb

    def set_disconnect_callback(self, cb):
        pass

    async def connect(self):
        import asyncio

        self._loop = asyncio.get_running_loop()
        self._stop = False
        self._thread = threading.Thread(target=self._io_thread, daemon=True)
        self._thread.start()
        return True

    def _io_thread(self):
        import asyncio
        import queue
        import struct

        buf = bytearray()
        while not self._stop:
            # 1. Drain TX queue
            while not self._tx_q.empty():
                try:
                    pkt = self._tx_q.get_nowait()
                    self.ser.ep_out.write(pkt, timeout=1000)
                except queue.Empty:
                    break
                except Exception:
                    pass
            # 2. Drain all 64-byte USB packets
            tout = 15
            while not self._stop:
                try:
                    data = self.ser.ep_in.read(64, timeout=tout)
                    if data:
                        buf.extend(data)
                        tout = 3
                    else:
                        break
                except usb.core.USBTimeoutError:
                    break
                except Exception:
                    break
            # 3. Parse MeshCore '>' frames
            while buf:
                if buf[0] != 0x3E:
                    del buf[0]
                    continue
                if len(buf) < 3:
                    break
                ln = struct.unpack_from("<H", buf, 1)[0]
                if ln > 512:
                    del buf[0]
                    continue
                if len(buf) < 3 + ln:
                    break
                frame = bytes(buf[3 : 3 + ln])
                del buf[: 3 + ln]
                if self.raw_cb:
                    self.raw_cb("RX", frame)
                if self.rx_cb and self._loop:
                    cb = self.rx_cb.handle_rx if hasattr(self.rx_cb, "handle_rx") else self.rx_cb
                    asyncio.run_coroutine_threadsafe(cb(bytearray(frame)), self._loop)
            time.sleep(0.005)

    async def send(self, data):
        import struct

        if self.raw_cb:
            self.raw_cb("TX", data)
        hdr = b"<" + struct.pack("<H", len(data))
        self._tx_q.put(hdr + data)

    async def disconnect(self):
        self._stop = True
        if self._thread:
            self._thread.join(timeout=1.0)
        self.ser.close()
