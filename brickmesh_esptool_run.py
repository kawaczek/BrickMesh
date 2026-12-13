#!/usr/bin/env python3
"""Runner esptool dla BrickMesh (uruchamiany jako osobny proces).

Podpina UsbCdcSerial jako pyserial (na cegle nie ma /dev/ttyACM*,
kernel Knulli nie ma sterownika cdc_acm) i wola esptool.main() z
argumentami z linii polecen. Kazda proba flasha dostaje swiezy proces,
a wiec swiezy uchwyt USB — po re-enumeracji urzadzenia stary uchwyt
umiera i proba w tym samym procesie nie ma jak sie podniesc.
"""

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (APP_DIR, os.path.join(APP_DIR, "lib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import serial  # noqa: E402
from usb_cdc_serial import UsbCdcSerial  # noqa: E402

serial.Serial = lambda *a, **kw: UsbCdcSerial()
serial.serial_for_url = lambda *a, **kw: UsbCdcSerial()

import esptool  # noqa: E402

if __name__ == "__main__":
    esptool.main(sys.argv[1:])
