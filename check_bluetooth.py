#!/usr/bin/env python3
"""
check_bluetooth.py - can this Windows PC's Bluetooth act as a mouse for an iPhone?

It asks Windows two things about the built-in Bluetooth adapter:
  * does it do Bluetooth LE (Low Energy)?
  * does it support the "peripheral role" (acting as a device, like a mouse, instead of only
    connecting to devices)?
Both must be True for ble_mouse_win.py to work.

Install once:   py -m pip install winrt-runtime winrt-Windows.Devices.Bluetooth
Run:            py check_bluetooth.py

(On Linux the same check is:  bluetoothctl show   and look for "peripheral" next to Roles.)
"""

import asyncio
import sys

try:
    from winrt.windows.devices.bluetooth import BluetoothAdapter
except ImportError:
    sys.exit("Missing package. Run:  py -m pip install winrt-runtime winrt-Windows.Devices.Bluetooth")


async def main():
    adapter = await BluetoothAdapter.get_default_async()
    if adapter is None:
        print("No Bluetooth adapter found (or Bluetooth is turned off in Settings).")
        return
    le = adapter.is_low_energy_supported
    peripheral = adapter.is_peripheral_role_supported
    print(f"Bluetooth LE supported      : {le}")
    print(f"Peripheral role supported   : {peripheral}")
    if le and peripheral:
        print("\nGood: this PC's Bluetooth can act as a Bluetooth LE mouse for the iPhone.")
    else:
        print("\nThis adapter can't act as a mouse, so ble_mouse_win.py won't work on this PC.")
        print("Booting Linux on the same PC won't help either: it's the same Bluetooth chip.")
        print("A USB Bluetooth adapter whose chip supports the peripheral role is the usual fix.")


asyncio.run(main())
