#!/usr/bin/env python3
"""BlueZ D-Bus BLE NUS (Nordic UART Service) peripheral bridging Android MeshCore app <-> XIAO USB."""

import struct
import threading
import time

import dbus
import dbus.exceptions
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

BLUEZ_SERVICE = "org.bluez"
ADAPTER_IFACE = "org.bluez.Adapter1"
GATT_MANAGER_IFACE = "org.bluez.GattManager1"
LE_ADV_MANAGER_IFACE = "org.bluez.LEAdvertisingManager1"
DBUS_OM_IFACE = "org.freedesktop.DBus.ObjectManager"
DBUS_PROP_IFACE = "org.freedesktop.DBus.Properties"
GATT_SERVICE_IFACE = "org.bluez.GattService1"
GATT_CHRC_IFACE = "org.bluez.GattCharacteristic1"
LE_ADV_IFACE = "org.bluez.LEAdvertisement1"

NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"


class Advertisement(dbus.service.Object):
    """BlueZ LE Advertisement advertising MeshCore-Brick + NUS UUID."""

    def __init__(self, bus, index, local_name="MeshCore-Brick"):
        self.path = f"/org/brickmesh/advertisement{index}"
        self.bus = bus
        self.local_name = local_name
        dbus.service.Object.__init__(self, bus, self.path)

    def get_properties(self):
        return {
            LE_ADV_IFACE: {
                "Type": "peripheral",
                "LocalName": dbus.String(self.local_name),
                "ServiceUUIDs": dbus.Array([NUS_SERVICE_UUID], signature="s"),
                "Discoverable": dbus.Boolean(True),
            }
        }

    def get_path(self):
        return dbus.ObjectPath(self.path)

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != LE_ADV_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs", "Invalid interface")
        return self.get_properties()[LE_ADV_IFACE]

    @dbus.service.method(LE_ADV_IFACE, in_signature="", out_signature="")
    def Release(self):
        pass


class GattApplication(dbus.service.Object):
    """D-Bus ObjectManager exposing the NUS GATT Service and Characteristics."""

    def __init__(self, bus):
        self.path = "/org/brickmesh/app"
        self.services = []
        dbus.service.Object.__init__(self, bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def add_service(self, service):
        self.services.append(service)

    @dbus.service.method(DBUS_OM_IFACE, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        resp = {}
        for svc in self.services:
            resp[svc.get_path()] = svc.get_properties()
            for ch in svc.characteristics:
                resp[ch.get_path()] = ch.get_properties()
        return resp


class GattService(dbus.service.Object):
    """NUS GATT Service."""

    def __init__(self, bus, index, uuid, primary=True):
        self.path = f"/org/brickmesh/app/service{index}"
        self.bus = bus
        self.uuid = uuid
        self.primary = primary
        self.characteristics = []
        dbus.service.Object.__init__(self, bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {
            GATT_SERVICE_IFACE: {
                "UUID": self.uuid,
                "Primary": dbus.Boolean(self.primary),
                "Characteristics": dbus.Array([c.get_path() for c in self.characteristics], signature="o"),
            }
        }

    def add_characteristic(self, ch):
        self.characteristics.append(ch)

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != GATT_SERVICE_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs", "Invalid interface")
        return self.get_properties()[GATT_SERVICE_IFACE]


class NusRxCharacteristic(dbus.service.Object):
    """Phone -> XIAO write characteristic."""

    def __init__(self, bus, index, service, on_rx_bytes):
        self.path = f"{service.path}/char{index}"
        self.bus = bus
        self.service = service
        self.on_rx_bytes = on_rx_bytes
        dbus.service.Object.__init__(self, bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {
            GATT_CHRC_IFACE: {
                "Service": self.service.get_path(),
                "UUID": NUS_RX_UUID,
                "Flags": dbus.Array(["write", "write-without-response"], signature="s"),
            }
        }

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != GATT_CHRC_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs", "Invalid interface")
        return self.get_properties()[GATT_CHRC_IFACE]

    @dbus.service.method(GATT_CHRC_IFACE, in_signature="aya{sv}", out_signature="")
    def WriteValue(self, value, _options):
        if self.on_rx_bytes:
            self.on_rx_bytes(bytes(value))


class NusTxCharacteristic(dbus.service.Object):
    """XIAO -> Phone notify characteristic."""

    def __init__(self, bus, index, service):
        self.path = f"{service.path}/char{index}"
        self.bus = bus
        self.service = service
        self.notifying = False
        dbus.service.Object.__init__(self, bus, self.path)

    def get_path(self):
        return dbus.ObjectPath(self.path)

    def get_properties(self):
        return {
            GATT_CHRC_IFACE: {
                "Service": self.service.get_path(),
                "UUID": NUS_TX_UUID,
                "Flags": dbus.Array(["notify", "read"], signature="s"),
            }
        }

    @dbus.service.method(DBUS_PROP_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        if interface != GATT_CHRC_IFACE:
            raise dbus.exceptions.DBusException("org.freedesktop.DBus.Error.InvalidArgs", "Invalid interface")
        return self.get_properties()[GATT_CHRC_IFACE]

    @dbus.service.method(GATT_CHRC_IFACE, in_signature="a{sv}", out_signature="ay")
    def ReadValue(self, _options):
        return dbus.Array([], signature="y")

    @dbus.service.method(GATT_CHRC_IFACE, in_signature="", out_signature="")
    def StartNotify(self):
        self.notifying = True

    @dbus.service.method(GATT_CHRC_IFACE, in_signature="", out_signature="")
    def StopNotify(self):
        self.notifying = False

    @dbus.service.signal(DBUS_PROP_IFACE, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass

    def notify_bytes(self, payload):
        if not self.notifying:
            return
        self.PropertiesChanged(
            GATT_CHRC_IFACE,
            {"Value": dbus.Array(payload, signature="y")},
            [],
        )


class BleNusBridge:
    """Background BLE NUS peripheral <-> XIAO USB MeshCore frame bridge."""

    def __init__(self, log_cb=None, local_name="MeshCore-Brick"):
        self.log_cb = log_cb or (lambda _m: None)
        self.local_name = local_name
        self.running = False
        self.connected_phone = False
        self._loop = None
        self._thread = None
        self._usb = None
        self._tx_ch = None
        self._tx_count = 0
        self._rx_count = 0

    def _on_phone_frame(self, payload):
        """Wrap raw BLE MeshCore frame into USB '<' + len + payload and send to XIAO."""
        if self._usb is None or not payload:
            return
        try:
            pkt = b"<" + struct.pack("<H", len(payload)) + payload
            self._usb.write(pkt)
            self._tx_count += 1
        except Exception as exc:
            self.log_cb(f"BLE->USB err: {exc}")

    def _usb_reader_loop(self):
        """Read USB '>' + len + payload frames from XIAO and push to BLE TX notify."""
        buf = bytearray()
        while self.running and self._usb is not None:
            try:
                chunk = self._usb.read(512)
                if not chunk:
                    time.sleep(0.01)
                    continue
                buf.extend(chunk)
                while len(buf) >= 3:
                    if buf[0] != 0x3E:  # '>'
                        idx = buf.find(b">")
                        if idx == -1:
                            buf.clear()
                            break
                        del buf[:idx]
                        if len(buf) < 3:
                            break
                    flen = struct.unpack_from("<H", buf, 1)[0]
                    if len(buf) < 3 + flen:
                        break
                    payload = bytes(buf[3 : 3 + flen])
                    del buf[: 3 + flen]
                    if self._tx_ch is not None and self._loop is not None and payload:
                        GLib.idle_add(self._tx_ch.notify_bytes, payload)
                        self._rx_count += 1
            except Exception as exc:
                if self.running:
                    self.log_cb(f"USB->BLE err: {exc}")
                time.sleep(0.1)

    def start(self, open_usb=True):
        """Start BLE GATT + Advertising + USB bridge in background thread."""
        if self.running:
            return True
        if open_usb:
            from usb_cdc_serial import UsbCdcSerial
            self._usb = UsbCdcSerial()
        self.running = True
        ready_ev = threading.Event()
        err_holder = [None]

        def _run():
            try:
                dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
                bus = dbus.SystemBus()
                om = dbus.Interface(bus.get_object(BLUEZ_SERVICE, "/"), DBUS_OM_IFACE)
                objs = om.GetManagedObjects()
                adapter_path = None
                for path, ifaces in objs.items():
                    if GATT_MANAGER_IFACE in ifaces and LE_ADV_MANAGER_IFACE in ifaces:
                        adapter_path = path
                        break
                if not adapter_path:
                    raise RuntimeError("No BlueZ GATT/LE adapter found")

                adapter_props = dbus.Interface(bus.get_object(BLUEZ_SERVICE, adapter_path), DBUS_PROP_IFACE)
                adapter_props.Set(ADAPTER_IFACE, "Powered", dbus.Boolean(True))
                adapter_props.Set(ADAPTER_IFACE, "Pairable", dbus.Boolean(True))
                adapter_props.Set(ADAPTER_IFACE, "Alias", dbus.String(self.local_name))
                adapter_props.Set(ADAPTER_IFACE, "DiscoverableTimeout", dbus.UInt32(0))
                adapter_props.Set(ADAPTER_IFACE, "Discoverable", dbus.Boolean(True))

                app = GattApplication(bus)
                svc = GattService(bus, 0, NUS_SERVICE_UUID, True)
                rx_ch = NusRxCharacteristic(bus, 0, svc, self._on_phone_frame)
                self._tx_ch = NusTxCharacteristic(bus, 1, svc)
                svc.add_characteristic(rx_ch)
                svc.add_characteristic(self._tx_ch)
                app.add_service(svc)

                adv = Advertisement(bus, 0, self.local_name)
                gatt_mgr = dbus.Interface(bus.get_object(BLUEZ_SERVICE, adapter_path), GATT_MANAGER_IFACE)
                adv_mgr = dbus.Interface(bus.get_object(BLUEZ_SERVICE, adapter_path), LE_ADV_MANAGER_IFACE)

                self._loop = GLib.MainLoop()
                gatt_mgr.RegisterApplication(
                    app.get_path(),
                    {},
                    reply_handler=lambda: self.log_cb("BLE GATT registered (NUS)"),
                    error_handler=lambda e: self.log_cb(f"GATT reg err: {e}"),
                )
                adv_mgr.RegisterAdvertisement(
                    adv.get_path(),
                    {},
                    reply_handler=lambda: self.log_cb(f"BLE Advertising: {self.local_name}"),
                    error_handler=lambda e: self.log_cb(f"Adv reg err: {e}"),
                )
                ready_ev.set()
                if self._usb is not None:
                    threading.Thread(target=self._usb_reader_loop, daemon=True).start()
                self._loop.run()
            except Exception as exc:
                err_holder[0] = exc
                ready_ev.set()
            finally:
                self.running = False

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        ready_ev.wait(timeout=4.0)
        if err_holder[0] is not None:
            self.log_cb(f"BLE Bridge error: {err_holder[0]}")
            self.stop()
            return False
        return True

    def stop(self):
        """Stop BLE bridge and close USB."""
        self.running = False
        if self._loop is not None:
            try:
                GLib.idle_add(self._loop.quit)
            except Exception:
                pass
            self._loop = None
        if self._usb is not None:
            try:
                self._usb.close()
            except Exception:
                pass
            self._usb = None
