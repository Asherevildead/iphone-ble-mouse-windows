# Limits, with the reasoning behind each

Each limit below comes with why it should hold, and then a check of that reasoning: where
it's solid and where it could be wrong.

## 1. A Windows program can't be a classic (non-LE) Bluetooth mouse

**Why:** Windows gives ordinary programs two Bluetooth doors: RFCOMM sockets and Bluetooth LE
GATT. A classic Bluetooth mouse needs two reserved L2CAP channels (the HID control and
interrupt channels), and Windows has no app API to open L2CAP channels.

**Check:** holds for normal programs. A custom kernel driver could open L2CAP, but it needs
driver signing. It doesn't matter here, because the LE route (HID over GATT) is a separate door
that Windows does open.

## 2. The LE route depends on the Bluetooth chip

**Why:** Windows only lets an app advertise as a device when the adapter reports peripheral
role support. If the chip lacks it, no software can change that. `check_bluetooth.py` reads
exactly this flag.

**Check:** holds, and it covers Linux on the same PC too, since BlueZ needs the same chip
feature. A USB adapter whose chip supports the peripheral role is the way around it (not
tested here).

## 3. Input has to come in through AssistiveTouch

**Why:** iOS has no public way for one app or computer to inject touches into another app, so
input has to arrive as an accessory. iOS ignores a Bluetooth pointer unless AssistiveTouch is
on.

**Check:** the AssistiveTouch part is solid (tested here and by others). Whether iOS would
accept a Bluetooth *touchscreen* descriptor instead is not proven either way: the one public
test found used a stripped-down descriptor. The pointer route already works, so it only matters
if you need multi-touch.

## 4. Bluetooth reports can't go out more often than the connection interval

**Why:** Bluetooth LE devices only talk at set connection events. The spec's shortest interval
is 7.5 ms. On the tested setup Windows and iOS settled on 15 ms.

**Check:** partly holds. The spec allows more than one packet per connection event, so several
reports can share one event, and the phone may agree to a shorter interval on other setups.
Because each report carries the absolute position, a late or dropped report doesn't leave the
pointer in the wrong place: a 60 ms swipe at 15 ms per event still gets about 4 points, and
iOS joins them into one drag.

## 5. You can't get more new frames than the phone's screen draws

**Why:** an iPhone 13 Pro refreshes at most 120 times a second, so nothing downstream can show
more different frames than that. Over AirPlay, UxPlay offers up to 60, and the tested setup got
about 50.

**Check:** the 120 ceiling is solid. 60 over AirPlay is what UxPlay offers, not a proven hard
limit of the phone. And the app on the phone may draw fewer frames than the screen can.

## 6. Lag can't go below about 25 ms, even with perfect parts

**Why:** on a 120 Hz screen the app shows a new frame every 8.3 ms and reads touches once per
frame (up to another 8.3 ms), and Bluetooth adds at least 7.5 ms. That's about 25 ms before
any video compression.

**Check:** the arithmetic holds, but it's not the limit you'll hit. The video path (encode,
Wi-Fi, decode, display, grab) is far bigger.

## The measured ~240 ms is not proven to be a wall

The fastest full-loop trial was 237 ms and the median 295 ms. There's no proof that this is a
limit: the same run dropped from about 370 ms to about 250 ms partway through, which shows
buffering in the video path varies. Ways to cut it that were **not** tested:

- the phone on 5 GHz Wi-Fi close to the router, or on a PC hotspot;
- reading frames straight from UxPlay's decoder instead of grabbing the screen;
- a wired video feed instead of AirPlay.

If you need to act on fast-moving things, measure your own lag with `lag_test.py` and aim
ahead by that much.
