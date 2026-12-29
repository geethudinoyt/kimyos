Kimyos 2.6.1 - control your Windows PC from your Android phone (same Wi-Fi or phone hotspot)

CONTENTS
  KimyosServer.exe   Windows app (server + desktop window; embeds the Android APK, serves it at /app.apk)
  Kimyos.apk         Android app (Android 7+; Bluetooth keyboard wake needs Android 9+), signed APK
  install.bat / install.ps1       installer (self-elevates once via UAC)
  uninstall.bat / uninstall.ps1   removes the app, shortcuts, firewall rules and settings
  README.txt         this file

INSTALL
1. Run install.bat and approve the UAC prompt. It copies Kimyos PC to %LOCALAPPDATA%\Kimyos, adds
   "Kimyos PC" shortcuts (Desktop, Start Menu, Startup --minimized), a "Kimyos" SendTo shortcut, and firewall
   rules for TCP 47800 + UDP 47801 (LocalSubnet). Settings are stored in %APPDATA%\BedControl.
2. Install Kimyos.apk on the phone (allow "Install unknown apps" for the browser/file manager if asked).
   Same Wi-Fi: open http://<pc-ip>:47800 in the phone browser to download it from the PC.
3. Open Kimyos on the phone, pick your PC (or tap "QR code" in Kimyos PC and use "Scan QR code from Kimyos PC"),
   enter the 6-digit pairing code from the PC window. Phone and PC must be on the same network (including the
   phone's hotspot, with the laptop connected to it).
Closing the Kimyos PC window hides it to the system tray; remote control keeps running. Use the tray menu to
open it again or Quit.

FEATURES
- Screen: live view with highlighted pointer, real fps/latency, Tap / Double-tap / Hold(right-click) / Drag /
  Two-finger scroll, Fast/Balanced/Sharp, full-screen landscape with pinch-zoom (1-3x), screenshot to phone.
- Pad: trackpad with Slow/Normal/Fast pointer speed, two-finger right-click/scroll, drag lock.
- Keys: type text + Enter, sticky Ctrl/Shift/Alt/Win, shortcuts, navigation keys, F1-F12.
- Media: play/pause, prev/next, stop, volume, brightness.
- Apps: browser, YouTube, Explorer, Notepad, Calculator, Terminal, Settings, Task Manager, URL, window actions,
  My buttons (up to 12 custom actions).
- Files inbox: Ctrl+C files in Explorer (or "Send files to phone" / right-click Send to > Kimyos), then Copy on
  the phone; APK install; open other files; private inbox; no broad storage permission.
- Power: battery/CPU/RAM/IP/uptime, Keep PC awake (rest mode), sleep timer, Bluetooth keyboard card, clipboard +
  history, App Lock (PIN + fingerprint where available), Lock / Screen on / Sleep / Restart / Shut down.
- Extras: QR pairing, in-app QR scanner, system tray, single-instance window restore, background file
  notifications (while the app process is alive), multi-monitor selector, recent clipboard history.

REST MODE ("Keep PC awake")
ON by default. While Kimyos PC runs (tray is fine) with this ON, Windows does not idle-sleep; the display turns off
by normal idle and wakes from the app ("Screen on", or a double-tap on the floating keyboard button). Uses the
standard SetThreadExecutionState request, re-applied every 0.55 s; restored after any sleep/resume and after a
25 s fail-safe. Not covered by any app: closing the lid, pressing the power/Sleep key, quitting Kimyos PC from
the tray, critical battery/power loss, Windows Update restarts. Keep the charger connected.

SLEEP + BLUETOOTH KEYBOARD WAKE
- "Sleep" puts the PC into Modern Standby with one display-off request. The phone stays in the session and shows
  a "PC is sleeping" panel (Wake PC / Disconnect); the same panel appears if the PC stops answering. When the PC
  answers, the same session resumes - no reconnect.
- Wake PC sends Wake-on-LAN magic packets to the saved Ethernet/Wi-Fi MACs (repeated for up to 55 s) and, if the
  phone is paired as a Bluetooth keyboard, presses the SPACEBAR TWICE over Bluetooth. Phones on Android 9+ can
  register as a standard Bluetooth HID keyboard ("Kimyos Wake Key"); Windows Modern Standby is designed to wake
  on input from a paired Bluetooth keyboard and turn the display on.
- Pair once inside the app: Power tab > Bluetooth keyboard card > "Connect as Bluetooth keyboard" > allow
  Nearby devices / Bluetooth if asked > tap your PC in the list > confirm pairing on phone and PC. If the PC is
  not listed, tap "PC not listed? Pair from Windows instead" and pick the phone in Windows Settings > Bluetooth
  & devices > Add device. "Remove pairing" is in the same card.
- A foreground service (with an ongoing "Kimyos Bluetooth keyboard" notification whose "Wake PC" action sends
  Space x 2 without opening the app) keeps the keyboard registered while the phone is locked/asleep or Kimyos is
  in the background. Android 13+ asks for notification permission for the notification; the service still runs
  if denied.
- Floating keyboard button (amber circle with keyboard icon and x2 badge, bottom-right of the connected screen):
  single tap shows a hint; double-tap within 450 ms sends Space x 2 over Bluetooth + Wake-on-LAN + wake-display.
- Limits: Bluetooth on for phone and PC; PC lid open (Windows 11 24H2+ suppresses input wake with the lid closed
  and no external display); the phone's HID Host role is paused while Kimyos is in front (audio is unaffected).
  Wi-Fi Wake-on-LAN and Bluetooth wake from Modern Standby are hardware/firmware dependent; if the laptop does
  not wake, use rest mode (Keep PC awake). A shut-down or locked PC cannot be woken.
- Classic wake timers are ignored by Modern Standby, so the sleep timer sleeps the PC but does not wake it.

SAFETY
- Normal user-mode app: no kernel, driver, registry, BIOS/UEFI or firmware changes. The installer copies files,
  creates shortcuts and adds two local-subnet firewall rules. Bluetooth keyboard wake adds no PC-side software.
- LAN only: plain HTTP + 6-digit code with rate limiting (not TLS). Use trusted Wi-Fi. App Lock is a convenience
  lock, not encryption. Protected/DRM content, the lock screen and UAC prompts cannot be controlled.

Full documentation, build instructions and API reference: see the repository README.md.
