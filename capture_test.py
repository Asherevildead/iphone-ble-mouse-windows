#!/usr/bin/env python3
"""
capture_test.py - how fast can a script SEE the mirrored iPhone screen?

It grabs frames over and over from one of these sources and reports:
  * grab FPS          - how many frames per second the grab loop runs
  * grab time         - milliseconds spent getting ONE frame (mean / median / 95th pct / max)
  * NEW-frame FPS     - how many of those frames actually changed. This is the real
                        rate the mirror gives you. Grabbing the same picture twice
                        tells you nothing new.
  * gap between new frames - mean and worst case, in ms

Sources (pick one with --source):
  window   find the mirror window (Windows: picks the biggest portrait window named
           like uxplay/airplay/direct3d; Linux: title containing "UxPlay"), or use --title
  region   grab a fixed rectangle:  --region LEFT TOP WIDTH HEIGHT
  screen   grab a whole monitor:    --monitor 1
  cam      read a video device (USB HDMI capture card, or a v4l2loopback device
           fed by UxPlay):          --device 0   (needs opencv-python)
  synthetic  fake frames, only for checking that the script itself works

Install:   python3 -m pip install mss numpy        (add opencv-python for --source cam)
Linux window lookup also needs xdotool:  sudo apt install xdotool
Run (Windows): py capture_test.py --source window --seconds 10
Run (Linux):   python3 capture_test.py --source window --seconds 10

Note for Linux: mss needs an X11 session. Under Wayland the grab fails or returns black frames.
(Only the Windows path was tested on a real phone.)
"""

import argparse
import platform
import shutil
import statistics
import subprocess
import sys
import time

try:
    import numpy as np
except ImportError:
    sys.exit("numpy is missing. Run:  python3 -m pip install numpy mss")


# ---------------------------------------------------------------- finding the window

def find_window_linux(title):
    """Return (left, top, width, height) of the first window whose title contains `title`."""
    title = title or "UxPlay"
    if not shutil.which("xdotool"):
        sys.exit("xdotool is missing. Run:  sudo apt install xdotool   (or use --source region)")
    out = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", title],
                         capture_output=True, text=True).stdout.split()
    if not out:
        sys.exit(f'No visible window with "{title}" in its title. Is UxPlay running and is the '
                 f'phone mirroring? Try --title with the exact window name, or --source region.')
    win_id = out[0]
    geo = subprocess.run(["xdotool", "getwindowgeometry", "--shell", win_id],
                         capture_output=True, text=True).stdout
    vals = dict(line.split("=", 1) for line in geo.splitlines() if "=" in line)
    return int(vals["X"]), int(vals["Y"]), int(vals["WIDTH"]), int(vals["HEIGHT"])


def find_window_windows(title):
    """Windows version, using only the built-in ctypes module (no pywin32 needed).
    With no --title, it looks for likely mirror windows (uxplay, airplay, direct3d,
    renderer) and picks the biggest one that is taller than it is wide (portrait phone)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    try:  # make coordinates real pixels on high-DPI screens
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    windows = []  # (title, hwnd, left, top, width, height)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                rect = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rect))  # the video, no title bar
                pt = wintypes.POINT(0, 0)
                user32.ClientToScreen(hwnd, ctypes.byref(pt))
                windows.append((buf.value, hwnd, pt.x, pt.y, rect.right, rect.bottom))
        return True

    user32.EnumWindows(callback, 0)
    keys = [title.lower()] if title else ["uxplay", "airplay", "direct3d", "renderer"]
    matches = [w for w in windows if any(k in w[0].lower() for k in keys) and w[4] > 0 and w[5] > 0]
    if not title:
        portrait = [w for w in matches if w[5] > w[4]]
        matches = portrait or matches
    if not matches:
        print("No mirror window found. Open windows are:")
        for w in windows:
            print("    %-50s %dx%d" % (w[0][:50], w[4], w[5]))
        sys.exit('Run again with --title "part of the mirror window\'s title".')
    best = max(matches, key=lambda w: w[4] * w[5])
    print('Using window "%s" (%dx%d)' % (best[0], best[4], best[5]))
    return best[2], best[3], best[4], best[5]


def find_window(title):
    if platform.system() == "Windows":
        return find_window_windows(title)
    return find_window_linux(title)


# ---------------------------------------------------------------- frame sources

class ScreenSource:
    """Grabs a rectangle of the screen with mss (fast on X11 and Windows)."""

    def __init__(self, box):
        try:
            import mss
        except ImportError:
            sys.exit("mss is missing. Run:  python3 -m pip install mss")
        self.sct = (getattr(mss, "MSS", None) or mss.mss)()  # newer mss renamed the class
        left, top, width, height = box
        allm = self.sct.monitors[0]  # the whole desktop
        right, bottom = allm["left"] + allm["width"], allm["top"] + allm["height"]
        if width <= 0 or height <= 0 or left < allm["left"] or top < allm["top"] \
                or left + width > right or top + height > bottom:
            sys.exit(f"The area {width}x{height} at ({left},{top}) is not fully on screen "
                     f"(desktop is {allm['width']}x{allm['height']}). Move the mirror window fully "
                     f"onto the screen, or fix --region.")
        self.box = {"left": left, "top": top, "width": width, "height": height}
        self.label = f"screen area {width}x{height} at ({left},{top})"

    def grab(self):
        shot = self.sct.grab(self.box)
        return np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)

    def close(self):
        self.sct.close()


class CamSource:
    """Reads a video device: an HDMI capture card, or /dev/videoN fed by UxPlay via v4l2loopback."""

    def __init__(self, device, width, height, fps):
        try:
            import cv2
        except ImportError:
            sys.exit("opencv is missing. Run:  python3 -m pip install opencv-python")
        self.cv2 = cv2
        dev = int(device) if str(device).isdigit() else device
        backend = cv2.CAP_DSHOW if platform.system() == "Windows" else cv2.CAP_ANY
        self.cap = cv2.VideoCapture(dev, backend)
        if not self.cap.isOpened():
            sys.exit(f"Could not open video device {device}.")
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)        # keep only the newest frame
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_FPS, fps)
        w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        f = self.cap.get(cv2.CAP_PROP_FPS)
        self.label = f"video device {device} ({w}x{h}, driver says {f:.0f} fps)"

    def grab(self):
        ok, frame = self.cap.read()
        if not ok:
            raise RuntimeError("video device stopped sending frames")
        return frame

    def close(self):
        self.cap.release()


class SyntheticSource:
    """Fake 60 fps 'mirror' so the script can be tested with no phone attached."""

    def __init__(self, width=590, height=1280, mirror_fps=60):
        self.w, self.h, self.mirror_fps = width, height, mirror_fps
        self.t0 = time.perf_counter()
        self.label = f"synthetic {width}x{height}, changes {mirror_fps} times a second"

    def grab(self):
        time.sleep(0.002)  # pretend grabbing costs 2 ms
        tick = int((time.perf_counter() - self.t0) * self.mirror_fps)
        frame = np.zeros((self.h, self.w, 3), dtype=np.uint8)
        row = (tick * 16) % (self.h - 16)
        frame[row:row + 16, :, :] = 255  # a moving bar
        return frame

    def close(self):
        pass


# ---------------------------------------------------------------- measuring

def frame_signature(frame):
    """Cheap fingerprint: every 8th pixel in each direction. Two equal fingerprints
    almost surely mean the mirror did not update between the grabs."""
    return frame[::8, ::8].tobytes()


def pct(values, p):
    values = sorted(values)
    k = max(0, min(len(values) - 1, round(p / 100 * (len(values) - 1))))
    return values[k]


def run(source, seconds, report_every):
    grab_ms = []          # time to fetch each frame
    new_gaps_ms = []      # time between frames that actually changed
    total = new = 0
    last_sig = None
    last_new_t = None
    start = time.perf_counter()
    window_start, window_total, window_new = start, 0, 0

    print(f"Capturing from {source.label} for {seconds} s ... (Ctrl+C to stop early)\n")
    try:
        while True:
            t_before = time.perf_counter()
            frame = source.grab()
            t_after = time.perf_counter()
            grab_ms.append((t_after - t_before) * 1000)
            total += 1
            window_total += 1

            sig = frame_signature(frame)
            if sig != last_sig:
                new += 1
                window_new += 1
                if last_new_t is not None:
                    new_gaps_ms.append((t_after - last_new_t) * 1000)
                last_new_t = t_after
                last_sig = sig

            if t_after - window_start >= report_every:
                span = t_after - window_start
                print(f"  grab {window_total / span:6.1f} fps | new frames {window_new / span:5.1f} fps"
                      f" | last grab {grab_ms[-1]:5.2f} ms")
                window_start, window_total, window_new = t_after, 0, 0

            if t_after - start >= seconds:
                break
    except KeyboardInterrupt:
        pass
    finally:
        source.close()

    elapsed = time.perf_counter() - start
    if total == 0:
        print("No frames captured.")
        return
    h, w = frame.shape[:2]
    print("\n================ RESULTS ================")
    print(f"source              : {source.label}")
    print(f"frame size          : {w} x {h}")
    print(f"run time            : {elapsed:.1f} s, {total} grabs, {new} new frames")
    print(f"grab FPS            : {total / elapsed:.1f}")
    print(f"grab time (ms)      : mean {statistics.mean(grab_ms):.2f} | median {statistics.median(grab_ms):.2f}"
          f" | 95% {pct(grab_ms, 95):.2f} | max {max(grab_ms):.2f}")
    print(f"NEW-frame FPS       : {new / elapsed:.1f}   <- the real update rate of the mirror")
    if new_gaps_ms:
        print(f"gap between new (ms): mean {statistics.mean(new_gaps_ms):.1f} | 95% {pct(new_gaps_ms, 95):.1f}"
              f" | worst {max(new_gaps_ms):.1f}")
    print("=========================================")
    if new / elapsed < 5:
        print("Hint: almost no new frames. The phone screen may be still (play a video or scroll so it moves),")
        print("      or you are grabbing the wrong area / a black window (Wayland?).")


def main():
    ap = argparse.ArgumentParser(description="Measure how fast the mirrored iPhone screen can be captured.")
    ap.add_argument("--source", choices=["window", "region", "screen", "cam", "synthetic"], default="window")
    ap.add_argument("--title", default=None, help="part of the mirror window's title (any case)")
    ap.add_argument("--region", nargs=4, type=int, metavar=("LEFT", "TOP", "WIDTH", "HEIGHT"))
    ap.add_argument("--monitor", type=int, default=1, help="monitor number for --source screen (1 = first)")
    ap.add_argument("--device", default="0", help="video device for --source cam (0, 1, or /dev/video10)")
    ap.add_argument("--cam-size", nargs=2, type=int, default=[1920, 1080], metavar=("W", "H"))
    ap.add_argument("--cam-fps", type=int, default=60)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--report-every", type=float, default=1.0, help="seconds between live lines")
    args = ap.parse_args()

    if args.source == "window":
        box = find_window(args.title)
        source = ScreenSource(box)
    elif args.source == "region":
        if not args.region:
            sys.exit("--source region needs --region LEFT TOP WIDTH HEIGHT")
        source = ScreenSource(args.region)
    elif args.source == "screen":
        import mss
        with (getattr(mss, "MSS", None) or mss.mss)() as s:
            if args.monitor >= len(s.monitors):
                sys.exit(f"Monitor {args.monitor} not found; you have {len(s.monitors) - 1}.")
            m = s.monitors[args.monitor]
        source = ScreenSource((m["left"], m["top"], m["width"], m["height"]))
    elif args.source == "cam":
        source = CamSource(args.device, *args.cam_size, args.cam_fps)
    else:
        source = SyntheticSource()

    run(source, args.seconds, args.report_every)


if __name__ == "__main__":
    main()
