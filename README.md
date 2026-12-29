# Kimyos

**Control your Windows PC from your Android phone over the same Wi-Fi.** Kimyos gives you the PC's screen on your phone with touch controls, a trackpad, keyboard, media keys, app launchers, clipboard sync, a private PC → phone file inbox (including APK installs), power controls, and a clean way to rest the laptop and wake it again from the phone.

No cloud account, no telemetry, no admin privileges needed to run, and **no kernel, driver, registry, BIOS/UEFI or firmware changes** — everything is normal user-mode app code.

| Part | What it is | File |
|---|---|---|
| **Kimyos PC** | Windows server + desktop window (live screen, input, media, power, file sharing) | `windows-client/bedcontrol_server.py` → PyInstaller → `KimyosServer.exe` |
| **Kimyos** | Android app (WebView UI + Java shell, discovery, Wake-on-LAN, Files inbox, Bluetooth keyboard wake) | `android-client/` → `Kimyos.apk` |

## Download

Get the latest build from **[GitHub Releases](../../releases/latest)**:

| Asset | What it is |
|---|---|
| `Kimyos-Windows.zip` | Windows PC app + Android APK + install/uninstall scripts + README (recommended) |
| `Kimyos.apk` | Android app (Android 7+; Bluetooth keyboard wake needs Android 9+) |
| `KimyosServer.exe` | Windows app; embeds the APK and serves it at `/app.apk` |

The APK is signed with the self-signed key in `android-client/keystore/` so releases install as updates over older versions (the internal package name is `com.bedcontrol.remote` and the config folder is `%APPDATA%\BedControl`, kept from the app's earlier name so updates keep your pairing code, saved PCs and inbox).

## Quick start

1. **Windows:** unzip `Kimyos-Windows.zip` and run `install.bat` (Windows asks for elevation once). It installs to `%LOCALAPPDATA%\Kimyos`, adds **Kimyos PC** shortcuts (Desktop, Start Menu, Startup `--minimized`), a **Kimyos** entry in the Explorer right-click **Send to** menu, and firewall rules for TCP 47800 + UDP 47801 on the local subnet.
2. **Android:** install `Kimyos.apk`. Easiest: while on the same Wi-Fi open `http://<pc-ip>:47800` in the phone browser and tap **Download Kimyos for Android**.
3. Open **Kimyos** on the phone. Pick your PC under **Your PCs / Nearby PCs** or type the address and 6-digit pairing code shown in the Kimyos PC window. Or tap **QR code** in Kimyos PC and use **Scan QR code from Kimyos PC** in the app.
4. Phone and PC must be on the same network — home Wi-Fi, or the laptop joined to the phone's hotspot (the PC window shows the new address).

Closing the Kimyos PC window hides it to the **system tray**; remote control keeps running. Use the tray menu to open it again or **Quit Kimyos PC**.

## Features

- **Screen tab** — live JPEG stream with a highlighted pointer (white arrow + black outline + amber ring at the real cursor position), real fps + latency, screenshot-to-phone camera button and a full-screen landscape view with pinch-zoom (1–3×) and two-finger pan. **Tap** = click, **double-tap** = double-click, **drag** = press/move/release, **hold ~0.5 s** = right-click, **two-finger drag** = scroll. Quality presets Fast / Balanced / Sharp.
- **Pad tab** — laptop-style trackpad with three pointer speeds, tap/drag, two-finger right-click, two-finger scroll and drag lock.
- **Keys tab** — type any text + Enter, sticky Ctrl / Shift / Alt / Win, shortcut combos, navigation keys and F1–F12.
- **Media tab** — play/pause, previous, next, stop, volume, mute, screen brightness.
- **Apps tab** — open browser, YouTube, Explorer, Notepad, Calculator, Terminal, Settings, Task Manager, any URL; show desktop, switch window, close window; **My buttons** (up to 12 custom actions: open a website, type saved text, or send a keyboard shortcut).
- **Files inbox** — copy files on the PC with **Ctrl+C** in Explorer (or use **Send files to phone** in Kimyos PC, or right-click → **Send to → Kimyos**). Files appear on the phone's **Files** tab; tap **Copy** / **Copy all to phone** to save them in the app's private inbox. **APK** files can be installed directly (**Install** opens Android's own installer); other files open in a suitable app. No broad storage permission; the PC originals are never modified.
- **Power tab** — battery / power / CPU / memory / IP / uptime, **Keep PC awake (rest mode)**, sleep timer, **Bluetooth keyboard** card, clipboard + recent clipboard history (last 10), App Lock (local PIN + Android fingerprint where available), Lock / Screen on / Sleep / Restart / Shut down / Disconnect / Forget this PC.
- **Connect screen** — 3-step guide, **Scan QR code from Kimyos PC** (built-in camera scanner, offline ZXing, CAMERA permission asked only when used), saved PCs (one-tap reconnect), auto-discovered nearby PCs, manual address + port + code, and **Wake sleeping PC** (Bluetooth Spacebar key + Wake-on-LAN, retried for up to 55 s, then auto-connect).
- **Extras** — QR pairing page served by the PC, system tray, single-instance window restore, background file notifications (while the process is alive), multi-monitor selector on 2+ displays, App Lock, clipboard history, custom buttons.

## Resting the PC and waking it from the phone

Kimyos offers two ways to rest the laptop:

### 1. Rest mode (default, works on any Windows 10/11 PC)

**Keep PC awake (rest mode)** is ON by default in Kimyos PC and the Power tab. While Kimyos PC is running (tray is fine) with this ON, the app holds Windows' standard `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` request and re-applies it every ~0.55 s, so Windows does not enter sleep on its own. The display is allowed to turn off after the normal idle timeout; it wakes when you use the app, tap **Screen on** in the Power tab, or double-tap the floating keyboard button (see below).

- `ES_DISPLAY_REQUIRED` is held for 8 s after phone view/input and for 15 s after an explicit wake request, while the server also nudges the pointer a few times over ~4 s so a display that has been off comes back reliably.
- After any real resume from sleep the keep-awake request is restored immediately, and a 25 s fail-safe restores it if a Sleep attempt never actually suspends the PC.
- Not covered by any app: closing the lid, pressing the power button or Start → Sleep, quitting Kimyos PC from the tray, critical-battery action or power loss, and Windows Update restarts. Keep the charger connected and leave the lid open for "always reachable" use.

### 2. Real Sleep + wake from the phone

- **Sleep** in the Power tab (or the sleep timer) puts the PC into **Modern Standby** with one display-off request. The phone session stays open and shows a full-screen **"PC is sleeping"** panel with **Wake PC** and **Disconnect**. The same panel appears if the PC stops answering for three state polls. When the PC answers again, the *same* session resumes — no reconnect, no re-entering the pairing code.
- **Wake PC** sends Wake-on-LAN magic packets to the saved Ethernet/Wi-Fi MACs (UDP 9 and 7, repeated every ~6 s for up to 55 s) **and**, if you paired the phone as a Bluetooth keyboard, a **Spacebar press twice** over Bluetooth. The poll then reconnects automatically.
- **Wake-on-LAN** works only if the network adapter/firmware listens for magic packets while sleeping (most reliable over wired Ethernet, with Wake-on-LAN enabled in BIOS/UEFI and in the adapter settings). Wi-Fi Wake-on-LAN is hardware dependent and often unsupported. Modern Standby also ignores classic `SetWaitableTimer` wake timers, so Kimyos has no timed wake.
- **Bluetooth keyboard wake** (Android 9+): the phone registers itself as a standard Bluetooth HID keyboard (`BluetoothHidDevice`, report descriptor for a boot keyboard). Windows Modern Standby is designed to wake on input from a paired Bluetooth HID keyboard, and a normal key like Space wakes the display where special keys may not. Tap **Connect as Bluetooth keyboard** in the Power tab card, allow Nearby devices / Bluetooth if prompted, tap your PC in the list and confirm the pairing on both devices (or use **PC not listed? Pair from Windows instead** and pick the phone in Windows Settings → Bluetooth & devices → Add device). Once paired, the card shows **Connected**; the Wake actions send Space down/up twice.
  - A foreground service (`BtWakeService`, type `connectedDevice`) keeps the Bluetooth keyboard registered while the phone is locked/asleep or Kimyos is in the background, with an ongoing notification **"Kimyos Bluetooth keyboard"** whose **Wake PC** action sends Space × 2 without opening the app. Android 13+ asks for notification permission for the notification to show; the service still runs if it is denied.
  - The **floating keyboard button** (amber circle with a keyboard icon and a small `x2` badge at the bottom-right of the connected screen): single tap only shows a hint; **double-tap within 450 ms** sends Bluetooth Space × 2 (if paired), Wake-on-LAN packets, and a wake-display request. If the PC is unreachable it opens the sleeping panel and keeps waking.
  - Limits: Bluetooth must be on for phone and PC, the phone must support Android's HID Device role (Android 9+), and the PC lid should be open (Windows 11 24H2+ suppresses input wake when the lid is closed with no external display). While Kimyos is in front, the phone's Bluetooth HID Host role is paused (audio devices are unaffected). If the PC firmware does not arm paired Bluetooth HID devices as wake sources, no app can force it — use rest mode.
- A shut-down PC, a locked PC, and UAC/secure-desktop prompts cannot be controlled or woken.

The helpers use only documented Windows user-mode APIs (`SetThreadExecutionState`, synthetic pointer input, `BluetoothEnableDiscovery`/`BluetoothEnableIncomingConnections` for optional discoverability) and standard Android APIs. Nothing is installed on the PC for the Bluetooth keyboard wake — Windows' built-in Bluetooth keyboard driver handles the phone.

## Privacy and security

- Kimyos runs only on your local network. Traffic is plain HTTP on port 47800, authenticated with a 6-digit pairing code sent in an `X-Pin` header (rate limited: repeated wrong codes pause that client). Use it only on networks you trust.
- The PC app listens on all interfaces on port 47800 and UDP 47801 for discovery; the installer adds local-subnet firewall rules.
- **App Lock** is a convenience privacy lock (hashed 4–6 digit PIN stored on the phone + Android biometric prompt where available); it does not encrypt app data.
- File sharing only offers the files you explicitly copy/choose; there is no endpoint to browse arbitrary PC paths. Files are stored in the Android app's private inbox.
- The APK is signed with the self-signed release key in `android-client/keystore/` so users can update in place. If you fork Kimyos and publish your own builds, generate your own keystore.

## Build from source

Requirements: Python 3.12 with `pillow`, `psutil`, `qrcode`, `pystray`; Android SDK (`platforms/android-34`, `build-tools/34.0.0`, `cmdline-tools/latest` for d8, `platform-tools`) and JDK 21. The ZXing core jar is bundled at `android-client/libs/core-3.5.3.jar` (Apache-2.0, from Maven Central `com.google.zxing:core:3.5.3`).

```powershell
# Android APK -> dist\Kimyos.apk
python android-client\build_apk.py

# Windows EXE (embeds the APK) -> dist\KimyosServer.exe
python -m PyInstaller --noconfirm --clean --onefile --windowed --name KimyosServer `
  --hidden-import pystray._win32 --hidden-import qrcode.image.pil `
  --icon windows-client\assets\bedcontrol.ico `
  --add-data "windows-client\assets;assets" --add-data "dist\Kimyos.apk;." `
  --distpath windows-client\dist --workpath windows-client\build\pyi --specpath windows-client\build `
  windows-client\bedcontrol_server.py
copy windows-client\dist\KimyosServer.exe dist\
```

`tools/test_server.py` starts a temporary headless server on port 47850 with a temp data folder and smoke-tests auth, state, monitors, pairing page, sleep timer, file offers/download, clipboard, cursor highlight, wake-display, keep-awake toggle, pointer movement, discovery and the served APK.

## Project layout

```
android-client/
  src/com/bedcontrol/remote/
    MainActivity.java      WebView shell, JS bridge, discovery, downloads, Bluetooth permission/pairing glue
    BtWake.java            Bluetooth HID keyboard controller (register, connect, Space x2 wake, scan/pair, status JSON)
    BtWakeService.java     foreground service keeping the keyboard registered while the phone sleeps + Wake PC notification action
    BtWakeActivity.java    standalone pairing screen (legacy; the main UI pairs inline in the Power tab)
    QrScanActivity.java    in-app QR scanner (Camera API + ZXing, amber overlay)
    InboxProvider.java     read-only content provider for the private inbox
  assets/                  index.html, app.css, app.js  (the whole UI)
  libs/core-3.5.3.jar      ZXing core (offline QR decoding)
  res/                     launcher icons, theme, notification icon
  AndroidManifest.xml      versionCode 14 / versionName 2.6.1, package com.bedcontrol.remote
  build_apk.py             aapt2 + javac + d8 + zipalign + apksigner
  keystore/                self-signed release key (password: bedcontrol)

windows-client/
  bedcontrol_server.py     HTTP server + Windows APIs + tkinter window + system tray
  assets/                  application icons
  install.ps1 / uninstall.ps1 / .bat, requirements.txt

dist/                      release artefacts (binaries are attached to GitHub Releases, not committed)
tools/                     icon generator, smoke tests, GUI screenshot helper
```

## HTTP API (reference)

Base `http://<pc-ip>:47800`. `X-Pin: <6-digit code>` is required for `/api/*` except `/api/ping`. Wrong PIN → 401; repeated wrong attempts from one IP → 429 with `retry_after`.

| Method & path | Purpose |
|---|---|
| `GET /` | install page with the APK download button |
| `GET /app.apk` | signed Android APK |
| `GET /pair?pin=<code>` | QR pairing page with a `kimyos://connect?host=…&port=…&pin=…` link |
| `GET /api/ping` | public identity `{app, name, version, port}` |
| `GET /api/state` | name, IP, screen, monitors, battery, CPU, memory, uptime, keep_awake, brightness, MACs, shares, sleep timer |
| `GET /api/screen?w=1240&q=56` | JPEG frame with the cursor highlight drawn in |
| `POST /api/input` | `{t: …}` actions: `move`, `move_rel`, `down`, `up`, `click`, `wheel`, `key`, `type`, `media`, `brightness`, `open`, `url`, `keepawake`, `wake_display`, `monitor`, `sleep_timer`, `bt_discover`, `power` (`lock`, `sleep`, `restart`, `shutdown`) |
| `GET/POST /api/clipboard` | read/write the PC clipboard text |
| `GET /api/shares` | list pending file offers (no local paths exposed) |
| `GET /api/share/<id>` | download one offered file |
| `POST /api/shares/done` | remove an offer |
| `POST /api/local/share` | loopback only: queue local files (used by "Send files to phone" / SendTo) |

UDP 47801: send `BEDCONTROL_DISCOVER_V1` → JSON identity reply.

## Known limitations

- Windows 10/11 x64 only; the Android app needs Android 7+ (Bluetooth keyboard wake needs Android 9+).
- Protected content (DRM, some full-screen games), the Windows lock screen and UAC prompts cannot be captured or controlled. Use Android's own screen lock for security; App Lock is only a convenience.
- Wake-on-LAN over Wi-Fi and Bluetooth-keyboard wake from Modern Standby are hardware/firmware dependent. Rest mode (**Keep PC awake**) is the guaranteed option when a laptop does not wake.
- Sleep enters Modern Standby where supported; on systems that reject it the server falls back to turning the display off.
- Physical-device Bluetooth pairing and the actual sleep → wake hop depend on the phone's Android build (the HID Device role) and should be verified on your own hardware; the code paths are testable in an Android emulator without real Bluetooth peers.
- The background notifications and Bluetooth keyboard foreground service depend on the Android system not force-stopping the app (check battery optimisation settings on aggressive OEM ROMs).
- Background file notifications run only while the app process is alive; they are not a persistent push service.

## Third-party

- [ZXing core](https://github.com/zxing/zxing) 3.5.3 (Apache-2.0) — QR decoding in the Android app.
