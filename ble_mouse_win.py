"""
ble_mouse_win.py - make a Windows PC act as a Bluetooth LE mouse for an iPhone (or iPad).

The PC advertises itself as a Bluetooth LE mouse (HID over GATT) that reports EXACT
positions ("put the pointer at 40% across, 70% down"). With AssistiveTouch on, iOS moves
its pointer there, and holding the button while moving acts like a finger drag (a swipe).
No extra hardware and no driver: it uses Windows' own Bluetooth LE peripheral API
(GattServiceProvider) through the pywinrt packages.

Install once (PowerShell):
  py -m pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Devices.Bluetooth winrt-Windows.Devices.Bluetooth.GenericAttributeProfile winrt-Windows.Storage.Streams

Run:
  py ble_mouse_win.py

Then on the iPhone:
  1. Settings > Accessibility > Touch > AssistiveTouch: ON
  2. Settings > Bluetooth: tap this PC (it shows under its Windows device name in
     Other Devices), accept the pairing on the phone AND on the PC (Windows may show a pop-up)
  3. Type "test" here and watch the phone.

Use it from your own script:
  from ble_mouse_win import BleMouse
  mouse = BleMouse(); await mouse.start(); await mouse.wait_for_phone()
  await mouse.swipe(0.2, 0.6, 0.8, 0.5, ms=60)
  await mouse.tap(0.5, 0.5)
Positions are fractions of the phone screen: 0,0 = top-left, 1,1 = bottom-right (portrait).
"""

import asyncio
import platform
import sys
import time
import uuid

try:
    from winrt.windows.devices.bluetooth import BluetoothError, BluetoothLEDevice
    from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters
    from winrt.windows.devices.bluetooth.genericattributeprofile import (
        GattCharacteristicProperties as Props,
        GattLocalCharacteristicParameters,
        GattLocalDescriptorParameters,
        GattProtectionLevel as Prot,
        GattServiceProvider,
        GattServiceProviderAdvertisingParameters,
        GattWriteOption,
    )
except ImportError as e:
    sys.exit("Missing package (" + str(e) + "). Run:\n  py -m pip install winrt-runtime "
             "winrt-Windows.Foundation winrt-Windows.Devices.Bluetooth "
             "winrt-Windows.Devices.Bluetooth.GenericAttributeProfile winrt-Windows.Storage.Streams")


def ble_uuid(short):
    """Standard Bluetooth 16-bit id -> full UUID."""
    return uuid.UUID("0000%04x-0000-1000-8000-00805f9b34fb" % short)


HID_SERVICE = ble_uuid(0x1812)
HID_INFO = ble_uuid(0x2A4A)
REPORT_MAP = ble_uuid(0x2A4B)
CONTROL_POINT = ble_uuid(0x2A4C)
REPORT = ble_uuid(0x2A4D)
PROTOCOL_MODE = ble_uuid(0x2A4E)
REPORT_REFERENCE = ble_uuid(0x2908)

# HID report map: one absolute mouse, report id 1 = [buttons, x lo, x hi, y lo, y hi],
# x and y run 0..32767 across the whole phone screen.
MOUSE_REPORT_MAP = bytes([
    0x05, 0x01,        # Usage Page (Generic Desktop)
    0x09, 0x02,        # Usage (Mouse)
    0xA1, 0x01,        # Collection (Application)
    0x85, 0x01,        #   Report ID (1)
    0x09, 0x01,        #   Usage (Pointer)
    0xA1, 0x00,        #   Collection (Physical)
    0x05, 0x09,        #     Usage Page (Button)
    0x19, 0x01,        #     Usage Minimum (1)
    0x29, 0x03,        #     Usage Maximum (3)
    0x15, 0x00,        #     Logical Minimum (0)
    0x25, 0x01,        #     Logical Maximum (1)
    0x95, 0x03,        #     Report Count (3)
    0x75, 0x01,        #     Report Size (1)
    0x81, 0x02,        #     Input (Data,Var,Abs)   3 buttons
    0x95, 0x01,        #     Report Count (1)
    0x75, 0x05,        #     Report Size (5)
    0x81, 0x03,        #     Input (Const)          padding
    0x05, 0x01,        #     Usage Page (Generic Desktop)
    0x09, 0x30,        #     Usage (X)
    0x09, 0x31,        #     Usage (Y)
    0x15, 0x00,        #     Logical Minimum (0)
    0x26, 0xFF, 0x7F,  #     Logical Maximum (32767)
    0x75, 0x10,        #     Report Size (16)
    0x95, 0x02,        #     Report Count (2)
    0x81, 0x02,        #     Input (Data,Var,Abs)   absolute X, Y
    0xC0,              #   End Collection
    0xC0,              # End Collection
])
HID_INFORMATION = bytes([0x11, 0x01, 0x00, 0x02])  # HID 1.11, no country, normally connectable


def mouse_report(x, y, buttons):
    """x, y are fractions 0..1 of the screen; buttons bit 0 = held down."""
    xi = max(0, min(32767, int(round(x * 32767))))
    yi = max(0, min(32767, int(round(y * 32767))))
    return bytes([buttons & 0x07, xi & 0xFF, xi >> 8, yi & 0xFF, yi >> 8])


def line_points(x1, y1, x2, y2, ms, step_ms):
    """Evenly spaced points from (x1,y1) to (x2,y2) taking `ms` milliseconds."""
    steps = max(1, int(round(ms / step_ms)))
    return [(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps) for i in range(steps + 1)]


async def wait_until(t):
    """Wait until perf_counter() >= t. asyncio.sleep on Windows is only ~15 ms accurate,
    so the last stretch is a short spin that still lets Bluetooth events run."""
    while True:
        left = t - time.perf_counter()
        if left <= 0:
            return
        if left > 0.020:
            await asyncio.sleep(left - 0.016)
        else:
            await asyncio.sleep(0)


class BleMouse:
    def __init__(self):
        self.provider = None
        self.report = None
        self.loop = None
        self.x, self.y, self.buttons = 0.5, 0.5, 0
        self.send_times_ms = []
        self._keep = []  # keep handlers alive
        self.adv_error = None

    # ---------------------------------------------------------------- setup
    async def _char(self, service, cid, props, value=None, read_prot=Prot.PLAIN, write_prot=Prot.PLAIN):
        p = GattLocalCharacteristicParameters()
        p.characteristic_properties = props
        p.read_protection_level = read_prot
        p.write_protection_level = write_prot
        if value is not None:
            p.static_value = value
        res = await service.create_characteristic_async(cid, p)
        if res.error != BluetoothError.SUCCESS:
            raise RuntimeError("Could not create characteristic %s: %s" % (cid, res.error.name))
        return res.characteristic

    def _accept_writes(self, characteristic):
        def handler(sender, args):
            deferral = args.get_deferral()

            async def finish():
                try:
                    req = await args.get_request_async()
                    if req is not None and req.option == GattWriteOption.WRITE_WITH_RESPONSE:
                        req.respond()
                finally:
                    deferral.complete()
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(finish()))
        self._keep.append(handler)
        characteristic.add_write_requested(handler)

    def _answer_reads(self, characteristic, value):
        def handler(sender, args):
            deferral = args.get_deferral()

            async def finish():
                try:
                    req = await args.get_request_async()
                    if req is not None:
                        req.respond_with_value(value)
                finally:
                    deferral.complete()
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(finish()))
        self._keep.append(handler)
        characteristic.add_read_requested(handler)

    async def start(self):
        self.loop = asyncio.get_running_loop()
        res = await GattServiceProvider.create_async(HID_SERVICE)
        if res.error != BluetoothError.SUCCESS:
            raise RuntimeError("Windows refused to create the HID service: %s" % res.error.name)
        self.provider = res.service_provider
        svc = self.provider.service

        await self._char(svc, REPORT_MAP, Props.READ, MOUSE_REPORT_MAP, read_prot=Prot.ENCRYPTION_REQUIRED)
        await self._char(svc, HID_INFO, Props.READ, HID_INFORMATION)
        cp = await self._char(svc, CONTROL_POINT, Props.WRITE_WITHOUT_RESPONSE)
        self._accept_writes(cp)
        pm = await self._char(svc, PROTOCOL_MODE, Props.READ | Props.WRITE_WITHOUT_RESPONSE)
        self._answer_reads(pm, bytes([0x01]))  # 1 = report protocol
        self._accept_writes(pm)

        self.report = await self._char(svc, REPORT, Props.READ | Props.NOTIFY, mouse_report(0.5, 0.5, 0),
                                       read_prot=Prot.ENCRYPTION_REQUIRED,
                                       write_prot=Prot.ENCRYPTION_REQUIRED)
        d = GattLocalDescriptorParameters()
        d.static_value = bytes([0x01, 0x01])  # report id 1, input report
        d.read_protection_level = Prot.PLAIN
        dres = await self.report.create_descriptor_async(REPORT_REFERENCE, d)
        if dres.error != BluetoothError.SUCCESS:
            raise RuntimeError("Could not create the report reference: %s" % dres.error.name)

        self.provider.add_advertisement_status_changed(self._on_adv_status)
        self._keep.append(self._on_adv_status)
        # Try discoverable first (needed for the phone's Bluetooth list), retry once,
        # then connectable-only. Each attempt prints what Windows says and why.
        for attempt, discoverable in enumerate((True, True, False), start=1):
            status = await self._advertise(discoverable)
            print("Advertising attempt %d (discoverable=%s): %s%s"
                  % (attempt, discoverable, status,
                     "" if self.adv_error in (None, "SUCCESS") else "  (Windows error: %s)" % self.adv_error))
            if status.startswith("STARTED"):
                return
            try:
                self.provider.stop_advertising()
            except Exception:
                pass
            await asyncio.sleep(1.0)
        raise RuntimeError("Windows would not advertise the mouse (last error: %s). See Troubleshooting in README.md."
                           % self.adv_error)

    def _on_adv_status(self, sender, args):
        try:
            self.adv_error = args.error.name
        except Exception:  # older Windows builds have no error field
            self.adv_error = "unknown"

    async def _advertise(self, discoverable):
        adv = GattServiceProviderAdvertisingParameters()
        adv.is_connectable = True
        adv.is_discoverable = discoverable
        self.adv_error = None
        self.provider.start_advertising(adv)
        for _ in range(30):
            status = self.provider.advertisement_status.name
            if status.startswith("STARTED") or status == "ABORTED":
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.3)  # give Windows time to report the reason
        return self.provider.advertisement_status.name

    async def wait_for_phone(self, timeout=600):
        """Wait until the iPhone has paired and subscribed to mouse reports."""
        end = time.time() + timeout
        while not self.report.subscribed_clients:
            if time.time() > end:
                raise TimeoutError("No phone subscribed. Is AssistiveTouch on and the PC paired?")
            await asyncio.sleep(0.25)
        print("Phone connected and listening.")
        await self.connection_info(request_fast=True)

    async def connection_info(self, request_fast=False):
        """Print the Bluetooth connection interval (how often reports can go out)."""
        try:
            client = self.report.subscribed_clients[0]
            dev = await BluetoothLEDevice.from_id_async(client.session.device_id.id)
            if request_fast:
                dev.request_preferred_connection_parameters(
                    BluetoothLEPreferredConnectionParameters.throughput_optimized)
                await asyncio.sleep(1.0)
            params = dev.get_connection_parameters()
            print("Connection interval: %.2f ms  (slave latency %d)"
                  % (params.connection_interval * 1.25, params.connection_latency))
        except Exception as e:  # older Windows builds lack these calls
            print("Could not read connection interval on this Windows build:", e)

    # ---------------------------------------------------------------- sending
    async def send(self, x, y, buttons):
        self.x, self.y, self.buttons = x, y, buttons
        t0 = time.perf_counter()
        await self.report.notify_value_async(mouse_report(x, y, buttons))
        self.send_times_ms.append((time.perf_counter() - t0) * 1000)

    async def move(self, x, y):
        await self.send(x, y, self.buttons)

    async def down(self):
        await self.send(self.x, self.y, 1)

    async def up(self):
        await self.send(self.x, self.y, 0)

    async def swipe(self, x1, y1, x2, y2, ms=60, step_ms=10):
        """Finger-down at (x1,y1), drag to (x2,y2) over `ms`, finger-up."""
        await self.send(x1, y1, 0)
        await asyncio.sleep(0.03)
        await self.send(x1, y1, 1)
        start = time.perf_counter()
        for i, (x, y) in enumerate(line_points(x1, y1, x2, y2, ms, step_ms)):
            await wait_until(start + i * step_ms / 1000)
            await self.send(x, y, 1)
        await self.send(x2, y2, 0)

    async def tap(self, x, y, hold_ms=40):
        """Move to (x,y), press for `hold_ms`, release."""
        await self.send(x, y, 0)
        await asyncio.sleep(0.03)
        await self.send(x, y, 1)
        await wait_until(time.perf_counter() + hold_ms / 1000)
        await self.send(x, y, 0)

    def stop(self):
        """Stop advertising (the phone disconnects)."""
        if self.provider is not None:
            try:
                self.provider.stop_advertising()
            except Exception:
                pass

    def stats(self):
        if not self.send_times_ms:
            return "no reports sent yet"
        s = sorted(self.send_times_ms)
        return "%d reports, send call median %.1f ms, worst %.1f ms" % (len(s), s[len(s) // 2], s[-1])


# -------------------------------------------------------------------- tests
async def grid_test(mouse):
    print("Pointer test: watch the grey AssistiveTouch dot jump to 9 spots (no clicks).")
    for y in (0.2, 0.5, 0.8):
        for x in (0.2, 0.5, 0.8):
            print("  pointer to %.0f%% across, %.0f%% down" % (x * 100, y * 100))
            await mouse.move(x, y)
            await asyncio.sleep(0.8)
    await mouse.move(0.5, 0.5)


async def draw_test(mouse):
    print("Drag test. On the phone: open Notes, make a new note, tap the pen icon so")
    print("your finger draws. Press Enter here when ready.")
    await asyncio.to_thread(input)
    tests = [
        ("slow line, 600 ms", (0.15, 0.30, 0.85, 0.30), 600),
        ("medium line, 150 ms", (0.15, 0.40, 0.85, 0.40), 150),
        ("fast line, 60 ms", (0.15, 0.50, 0.85, 0.50), 60),
        ("very fast line, 30 ms", (0.15, 0.60, 0.85, 0.60), 30),
        ("fast diagonal, 60 ms", (0.20, 0.70, 0.80, 0.85), 60),
    ]
    for name, (x1, y1, x2, y2), ms in tests:
        print("  drawing:", name)
        await mouse.swipe(x1, y1, x2, y2, ms=ms)
        await asyncio.sleep(0.7)
    print("Done. Which of the 5 lines (top to bottom) showed up on the phone, and were they straight?")
    print(mouse.stats())


async def page_test(mouse):
    print("Swipe test. On the phone: go to the Home Screen (with 2+ pages). Press Enter here when ready.")
    await asyncio.to_thread(input)
    for direction in ("left", "left", "right", "right"):
        print("  swiping", direction)
        if direction == "left":
            await mouse.swipe(0.85, 0.5, 0.15, 0.5, ms=150)
        else:
            await mouse.swipe(0.15, 0.5, 0.85, 0.5, ms=150)
        await asyncio.sleep(1.0)
    print("Done. Did the Home Screen flip pages? If yes, drags act as finger swipes.")
    print(mouse.stats())


HELP = """Commands:
  test                 pointer grid, then Home Screen page swipes
  page                 Home Screen page swipes only
  grid                 pointer grid only
  draw                 line-drawing test in Notes (did not draw on the tested setup)
  m X Y                move pointer to X, Y (fractions 0..1)
  s X1 Y1 X2 Y2 MS     swipe from X1,Y1 to X2,Y2 taking MS milliseconds
  t X Y                tap at X, Y
  info                 connection interval and send timing
  q                    quit"""


async def main():
    print("Windows version:", platform.version())
    mouse = BleMouse()
    await mouse.start()
    print("Now pair from the iPhone: Settings > Bluetooth > this PC (under Other Devices).")
    print("AssistiveTouch must be ON. Waiting for the phone...")
    await mouse.wait_for_phone()
    print(HELP)
    while True:
        line = (await asyncio.to_thread(input, "> ")).strip().split()
        if not line:
            continue
        cmd, args = line[0].lower(), line[1:]
        try:
            if cmd == "q":
                break
            elif cmd == "test":
                await grid_test(mouse)
                await page_test(mouse)
            elif cmd == "page":
                await page_test(mouse)
            elif cmd == "grid":
                await grid_test(mouse)
            elif cmd == "draw":
                await draw_test(mouse)
            elif cmd == "m" and len(args) == 2:
                await mouse.move(float(args[0]), float(args[1]))
            elif cmd == "s" and len(args) == 5:
                a = [float(v) for v in args]
                await mouse.swipe(a[0], a[1], a[2], a[3], ms=a[4])
            elif cmd == "t" and len(args) == 2:
                await mouse.tap(float(args[0]), float(args[1]))
            elif cmd == "info":
                await mouse.connection_info()
                print(mouse.stats())
            else:
                print(HELP)
        except Exception as e:
            print("Error:", e)
    mouse.stop()


if __name__ == "__main__":
    asyncio.run(main())
