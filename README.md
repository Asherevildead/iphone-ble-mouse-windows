# Windows PC as a Bluetooth mouse for iPhone

Turn a Windows PC into a Bluetooth mouse for an iPhone, with no extra hardware: no
microcontroller, no USB dongle, no capture card, no jailbreak. Add free AirPlay mirroring and
a script on the PC can both **see** the phone's screen and **touch** it (move, tap, swipe).

```
iPhone --AirPlay (Wi-Fi)--> UxPlay window on the PC --screen grab--> your Python script
   ^                                                                      |
   +---- PC's own Bluetooth, acting as a Bluetooth LE mouse <-------------+
         (iOS AssistiveTouch turns the pointer into finger touches)
```

It works because Windows lets ordinary programs act as a Bluetooth LE *peripheral*
(`GattServiceProvider`). `ble_mouse_win.py` uses that to advertise a standard HID-over-GATT
mouse that reports **absolute** positions, so you say "pointer to 40% across, 70% down" and
it goes there. With AssistiveTouch on, iOS accepts it, and holding the button while moving
acts like a finger drag.

Tested end to end on one setup (below). It is a hobby project, not a polished product.

## What's in here

| File | What it does |
|---|---|
| `check_bluetooth.py` | Checks that your PC's Bluetooth chip can act as a device (peripheral role). Run this first. |
| `ble_mouse_win.py` | The Bluetooth mouse. Run it alone for an interactive test prompt, or import `BleMouse` from your own script. |
| `capture_test.py` | Measures how many new frames per second you actually get from the mirror window, and how long a grab takes. |
| `lag_test.py` | Measures the full loop: pointer move sent over Bluetooth until it shows up in the mirror. |
| `docs/MIRRORING-WINDOWS.md` | Setting up free AirPlay mirroring on Windows (UxPlay), with the fixes that were needed. |
| `docs/LIMITS.md` | What can't be done or can't go faster, with the reasoning and a check of each claim. |

## What you need

- A Windows PC whose Bluetooth adapter supports Bluetooth LE **and** the peripheral role
  (`check_bluetooth.py` tells you). Tested on Windows 11 (build 26300). Many recent built-in
  Intel and Realtek adapters have it.
- Python 3 from python.org (tested with 3.14; the commands below use the `py` launcher).
- An iPhone or iPad with AssistiveTouch. Tested on iPhone 13 Pro, iOS 27.2.1.
- For mirroring: the PC and phone on the same local network, and AirPlay not blocked by it
  (many campus and office networks block it).

## Quick start

1. **Install the Python packages** (PowerShell, in this folder):
   ```
   py -m pip install -r requirements.txt
   ```
2. **Check the Bluetooth chip:**
   ```
   py check_bluetooth.py
   ```
   Both lines must say `True`. If the peripheral role is `False`, this won't work on that
   adapter under any software (see `docs/LIMITS.md`).
3. **Turn on AssistiveTouch** on the phone: Settings > Accessibility > Touch > AssistiveTouch.
   Without it, iOS pairs with the mouse and then ignores it.
4. **Start the mouse and pair:**
   ```
   py ble_mouse_win.py
   ```
   When it says `Advertising ... STARTED`, open Settings > Bluetooth on the phone and tap your
   PC (it shows under your PC's device name in Other Devices). Accept the pairing on the phone
   and on the PC if Windows shows a pop-up. The script prints `Phone connected and listening`
   and the connection interval.
5. **Try it:** type `test` at the `>` prompt. The pointer jumps to 9 spots, then (on the Home
   Screen) four swipes flip pages back and forth. Other commands:
   ```
   m X Y               move the pointer (X, Y are fractions 0..1 of the screen)
   t X Y               tap
   s X1 Y1 X2 Y2 MS    swipe from X1,Y1 to X2,Y2 over MS milliseconds
   info                Bluetooth connection interval and send timing
   q                   quit
   ```
6. **Mirroring (optional):** follow `docs/MIRRORING-WINDOWS.md`, then measure:
   ```
   py capture_test.py --source window --seconds 15
   py lag_test.py
   ```
   Keep the phone on a still screen (the Home Screen) during `lag_test.py`.

## Using it from your own script

```python
import asyncio
from ble_mouse_win import BleMouse

async def main():
    mouse = BleMouse()
    await mouse.start()            # starts advertising
    await mouse.wait_for_phone()   # waits until the paired phone subscribes
    await mouse.move(0.5, 0.5)
    await mouse.tap(0.5, 0.8)
    await mouse.swipe(0.1, 0.6, 0.9, 0.6, ms=60)   # finger down, drag, finger up
    mouse.stop()

asyncio.run(main())
```

Positions are fractions of the screen in portrait: `0, 0` is top-left, `1, 1` is
bottom-right. Each report carries the full position, so a dropped report costs nothing
lasting: the next one puts the pointer in the right place again.

## Measured results (one setup)

Windows 11 build 26300, Python 3.14, iPhone 13 Pro on iOS 27.2.1, PC on Ethernet and phone
on home Wi-Fi to the same router, 144 Hz monitor, uxplay-windows.

| What | Result |
|---|---|
| Bluetooth connection interval | 15 ms (after asking Windows for its throughput-optimized setting) |
| Time for one `notify` call on the PC | about 1 ms median, 2.4 ms worst over 120 reports |
| Pointer accuracy | lands on the requested spot (absolute positioning, no calibration) |
| Swipes | page swipes on the Home Screen and fast swipes in a game both registered as finger swipes |
| Mirror, UxPlay default settings | exactly 30 new frames per second (UxPlay's default is `-fps 30`) |
| Mirror, with `-fps 60 -vsync no` | about 50 new frames per second (42 to 54), mean gap 20 ms, one 250 ms stall in 15 s |
| Grabbing the mirror window (mss) | about 7 ms per grab |
| Full loop, move sent to seen in mirror (`lag_test.py`, 20 trials) | median 295 ms, fastest 237 ms, slowest 429 ms |

In that lag run the first 9 trials were 327 to 429 ms and the last 11 were 237 to 303 ms, so
the buffering in the video path changes over time. Most of the lag is AirPlay (encode, Wi-Fi,
decode), not Bluetooth. See `docs/LIMITS.md` for why about 25 ms is the floor with perfect
parts, and why the measured ~240 ms is **not** proven to be a limit.

## Troubleshooting

- **Advertising says `ABORTED`.** Run the script again; on the tested PC the first run once
  aborted and the rerun started fine. Make sure Bluetooth is on, and close any other program
  that uses Bluetooth LE advertising.
- **The phone connects, then the PC disappears from Other Devices.** Watch for a Windows
  pairing pop-up and accept it. The mouse needs an encrypted (paired) link.
- **It worked before and now won't pair.** Restart the PC and the phone. On the PC, remove the
  iPhone in Settings > Bluetooth & devices. On the phone, forget the PC if it's listed. Then run
  `py ble_mouse_win.py` and pair again from the phone.
- **The pointer appears but taps do nothing.** AssistiveTouch must be on. Set its Idle Opacity
  low and keep its floating button away from where you tap, because it catches taps on it.
- **On the Home Screen the pointer jumps onto app icons.** iOS pulls the pointer toward
  buttons and icons. Check positions on a plain screen instead.
- **Notes doesn't draw lines.** On the tested setup, drags in Notes' drawing mode drew nothing,
  while swipes on the Home Screen and in a game worked. Use `page` to test swipes.
- Mirroring problems (Bad Image error, phone can't see the PC, no video window) are in
  `docs/MIRRORING-WINDOWS.md`.

## Use it responsibly

Many games and apps forbid automated input in their terms, and some run real-money contests.
Don't use this where it isn't allowed. Accessibility, testing your own apps, and controlling
your own phone from your desk are good uses.

## Related projects

These showed the pieces were possible; no code is copied from them.

- [ux-glass](https://github.com/ry-ops/ux-glass): a Linux PC as a Bluetooth LE mouse and
  keyboard for an iPhone, with AirPlay mirroring.
- [KeyBridge](https://github.com/work-ishaanpandit/KeyBridge): a Windows 11 PC as a Bluetooth
  LE keyboard for iPadOS through `GattServiceProvider`.
- [uxplay-windows](https://github.com/leapbtw/uxplay-windows) and
  [UxPlay](https://github.com/FDH2/UxPlay): the free AirPlay receiver used for mirroring.

## License

See `LICENSE`.
