"""Userspace USB CDC-ACM serial wrapper over pyusb (libusb-1.0) for Knulli."""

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

        self.dev = usb.core.find(idVendor=vid, idProduct=pid)
        if self.dev is None:
            raise RuntimeError(f"USB device {vid:04x}:{pid:04x} not found")

        self.baudrate = baudrate
        self.timeout = timeout
        self.port = f"usb:{vid:04x}:{pid:04x}"
        self.name = self.port
        self._rx_buf = bytearray()
        self._dtr = False
        self._rts = False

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

    def _poll_rx(self, timeout_ms=50):
        try:
            data = self.ep_in.read(64, timeout=timeout_ms)
            if data:
                self._rx_buf.extend(data)
        except usb.core.USBTimeoutError:
            pass
        except usb.core.USBError:
            pass

    def read(self, size=1):
        deadline = time.monotonic() + (self.timeout or 0.1)
        while len(self._rx_buf) < size:
            rem_ms = max(5, int((deadline - time.monotonic()) * 1000))
            self._poll_rx(timeout_ms=min(rem_ms, 50))
            if time.monotonic() >= deadline:
                break
        out = bytes(self._rx_buf[:size])
        del self._rx_buf[:size]
        return out

    def write(self, data):
        if isinstance(data, str):
            data = data.encode("latin1")
        return self.ep_out.write(data, timeout=1000)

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
    """Direct asyncio connection for MeshCore using UsbCdcSerial (no PTY)."""

    def __init__(self, raw_cb=None):
        self.ser = UsbCdcSerial()
        self.ser.setDTR(True)
        self.ser.setRTS(False)
        self.rx_cb = None
        self.raw_cb = raw_cb
        self._task = None

    def set_reader(self, cb):
        self.rx_cb = cb

    def set_disconnect_callback(self, cb):
        pass

    async def connect(self):
        import asyncio

        self._task = asyncio.create_task(self._read_loop())
        return True

    async def _read_loop(self):
        import asyncio
        import struct

        buf = bytearray()
        while True:
            d = await asyncio.to_thread(self.ser.read, 64)
            if d:
                buf.extend(d)
                while len(buf) >= 3 and buf[0] == 0x3E:
                    ln = struct.unpack_from("<H", buf, 1)[0]
                    if len(buf) < 3 + ln:
                        break
                    frame = bytes(buf[3 : 3 + ln])
                    del buf[: 3 + ln]
                    if self.raw_cb:
                        self.raw_cb("RX", frame)
                    if self.rx_cb:
                        await self.rx_cb(frame)
            await asyncio.sleep(0.01)

    async def send(self, data):
        import asyncio
        import struct

        if self.raw_cb:
            self.raw_cb("TX", data)
        hdr = b"<" + struct.pack("<H", len(data))
        await asyncio.to_thread(self.ser.write, hdr + data)

    async def disconnect(self):
        if self._task:
            self._task.cancel()
        self.ser.close()
