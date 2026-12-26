"""lag_test.py - measures the full loop: PC sends a pointer move over Bluetooth -> phone draws
the AssistiveTouch pointer there -> AirPlay mirror shows it -> PC screen grab sees it.
Needs ble_mouse_win.py and capture_test.py in the same folder, the phone paired and mirroring.
Run it on a STILL screen (the Home Screen), not during a game or video.

Run:  py lag_test.py                 (finds the mirror window by itself)
      py lag_test.py --title "AirPlay" --trials 30
"""

import argparse
import asyncio
import statistics
import time

import numpy as np
import mss

from ble_mouse_win import BleMouse
from capture_test import find_window



def grab(sct, box):
    shot = sct.grab(box)
    return np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)[:, :, :3]


def changed(a, b):
    """True when enough pixels differ: the pointer dot moved."""
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)
    return int((diff > 40).sum()) >= 15


async def main():
    ap = argparse.ArgumentParser(description="Bluetooth move -> seen in mirror, round-trip lag.")
    ap.add_argument("--title", default=None, help="part of the mirror window's title")
    ap.add_argument("--trials", type=int, default=20)
    args = ap.parse_args()
    mouse = BleMouse()
    await mouse.start()
    print("Waiting for the phone (it should reconnect by itself)...")
    await mouse.wait_for_phone()
    left, top, width, height = find_window(args.title)
    box = {"left": left, "top": top, "width": width, "height": height}
    sct = (getattr(mss, "MSS", None) or mss.mss)()
    print("Go to the iPhone Home Screen and leave it still. Starting in 5 seconds...")
    await asyncio.sleep(5)

    results = []
    spots = [(0.3, 0.45), (0.7, 0.55)]
    for i in range(args.trials):
        x, y = spots[i % 2]
        await mouse.move(x, y)
        await asyncio.sleep(0.8)           # let the mirror settle on the old spot
        before = grab(sct, box)
        nx, ny = spots[(i + 1) % 2]
        t0 = time.perf_counter()
        await mouse.move(nx, ny)           # the jump we time
        seen = None
        while time.perf_counter() - t0 < 1.5:
            frame = grab(sct, box)
            if changed(before, frame):
                seen = time.perf_counter()
                break
        if seen is None:
            print("  trial %2d: no change seen in 1.5 s (is the pointer visible in the mirror?)" % (i + 1))
        else:
            ms = (seen - t0) * 1000
            results.append(ms)
            print("  trial %2d: %.0f ms" % (i + 1, ms))
        await asyncio.sleep(0.3)

    if results:
        s = sorted(results)
        print("\n======== FULL LOOP LAG (move sent -> seen in mirror) ========")
        print("trials %d | median %.0f ms | fastest %.0f ms | slowest %.0f ms | spread (stdev) %.0f ms"
              % (len(s), statistics.median(s), s[0], s[-1], statistics.pstdev(s)))
        print("==============================================================")
    mouse.stop()


if __name__ == "__main__":
    asyncio.run(main())
