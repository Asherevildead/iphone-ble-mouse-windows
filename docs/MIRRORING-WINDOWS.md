# Mirroring an iPhone to a Windows PC (free, with UxPlay)

This gets the phone's screen into a window on the PC so a script can grab it. It uses
[uxplay-windows](https://github.com/leapbtw/uxplay-windows), a free Windows build of the
[UxPlay](https://github.com/FDH2/UxPlay) AirPlay receiver.

## 1. Install

```
winget install -e --id leapbtw.uxplay
```

or download the installer from the project's releases page. On the tested PC, winget also
installed Apple's Bonjour service, which AirPlay discovery needs.

## 2. Settings for low lag and 60 fps

uxplay-windows reads UxPlay options from a text file:

```
%APPDATA%\leapbtw\uxplay-windows\arguments.txt
```

(a machine-wide `%ProgramData%\uxplay-windows\arguments.txt` wins if it exists). Put this on
one line:

```
-n uxplay-windows -nh -fps 60 -vsync no
```

- `-n uxplay-windows -nh` is the default receiver name (what the phone shows) and hides the
  host name. Change the name if you like.
- `-fps 60` asks for up to 60 frames per second. Without it you get exactly 30.
- `-vsync no` shows each frame as soon as it's decoded, which suits live use. UxPlay's README
  describes it for "live streaming" uses where no frames should be dropped.

Restart uxplay-windows after changing the file (right-click its tray icon).

## 3. Connect

On the iPhone: Control Center > **Screen Mirroring** (not Screen Recording) > pick the
receiver. A window named like "AirPlay Video Stream" opens on the PC.

## Fixes that were needed on the tested PC

**"uxplay-windows.exe - Bad Image" pop-up when launching** (it named `libgnutls-30.dll`,
status `0xc0e90002`). On that PC this came from **Smart App Control**, which blocks unsigned
programs. Turning Smart App Control off (Windows Security > App & browser control) fixed it.
That lowers a Windows protection, so it's your call. Older Windows builds didn't let you turn
it back on without reinstalling, so check what yours allows before you switch it off.

**The phone doesn't list the PC under Screen Mirroring.**
- Check that the network the PC uses is set to **Private**, not Public (Settings > Network &
  internet > your Wi-Fi or Ethernet > Network profile type). On the tested PC the Ethernet
  connection was Public, and AirPlay discovery only worked after switching it to Private.
- When Windows Firewall asks, allow uxplay-windows on private networks. If you missed the
  prompt, allow `uxplay.exe` and the Bonjour Service in Windows Defender Firewall's app list.
- The PC and phone must reach each other on the same local network. A PC on Ethernet and a
  phone on Wi-Fi from the same home router works.
- Restart uxplay-windows from its tray icon, and toggle the phone's Wi-Fi off and on.
- Campus, office and hotel networks often block traffic between devices, which stops AirPlay.
  One way around that is Windows' Mobile hotspot (Settings > Network & internet), with the
  phone joined to it (not tested with this toolkit).

**The phone says it's connected but no video window shows.** Look for it with Alt+Tab, check
the firewall allowance above, and restart uxplay-windows.

**capture_test.py says the area is not fully on screen.** The mirror window is partly off the
monitor. Make it smaller or move it so all of it is visible, then run the test again.

## Check what you got

```
py capture_test.py --source window --seconds 15
```

It finds the biggest portrait window named like uxplay, AirPlay, Direct3D or renderer, or
use `--title "part of the title"`. Keep something moving on the phone (scroll, play a video).
The number that matters is **NEW-frame FPS**, the count of frames per second that are actually
different. It samples every 8th pixel to compare frames, so a very small change can be missed
and the count can read slightly low.
