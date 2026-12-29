#!/usr/bin/env python3
"""Kimyos PC - Windows server for the Kimyos Android remote app.

Runs a small HTTP API + UDP discovery responder, captures the primary display as
JPEG frames on demand, injects mouse/keyboard/media input, and exposes a few
system controls (clipboard, power, app launching).

Usage:
    python bedcontrol_server.py                # desktop window
    python bedcontrol_server.py --headless     # console only
    python bedcontrol_server.py --port 47800 --data-dir C:\\temp\\bc
"""
from __future__ import annotations

import argparse
import ctypes
import getpass
import hmac
import html as html_lib
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

# ---------------------------------------------------------------------------
# Optional dependencies (Pillow and psutil are listed in requirements.txt)
# ---------------------------------------------------------------------------
try:
    from PIL import Image, ImageDraw, ImageGrab
except Exception as exc:  # pragma: no cover
    Image = None
    ImageGrab = None
    _PIL_ERR = exc
else:
    _PIL_ERR = None

try:
    import psutil
except Exception:
    psutil = None

try:
    import qrcode
except Exception:
    qrcode = None

try:
    import pystray
except Exception:
    pystray = None

APP_NAME = "BedControl"  # internal protocol identifier (kept for compatibility)
BRAND = "Kimyos"
VERSION = "2.6.1"
DEFAULT_PORT = 47800
DISCOVERY_PORT = 47801
MAX_SHARE_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB per file

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RES_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
# Internal config folder is kept as BedControl so existing pairings survive the visible rename.
DEFAULT_DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "BedControl")
CREATE_NO_WINDOW = 0x08000000

# Be DPI aware so screen coordinates, capture pixels and SetCursorPos agree on
# scaled displays (e.g. 2560x1600 at 150%).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    powrprof = ctypes.windll.powrprof
except Exception:
    powrprof = None

kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
kernel32.SetThreadExecutionState.restype = wintypes.DWORD

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

ULONG_PTR = ctypes.c_size_t

# ---------------------------------------------------------------------------
# Windows input helpers
# ---------------------------------------------------------------------------
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ULONG_PTR]
user32.mouse_event.restype = None

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_MOVE = 0x0001

BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32),
    ]


_MONITOR_INDEX = 0
_MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(_RECT), wintypes.LPARAM)
try:
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayMonitors.argtypes = [wintypes.HANDLE, wintypes.HANDLE, _MonitorEnumProc, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL
except Exception:
    pass


def enumerate_monitors():
    """Return physical monitors, primary first (physical pixels, DPI aware)."""
    out = []
    try:
        def _cb(hmon, hdc, lprect, lparam):
            info = _MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                r = info.rcMonitor
                out.append({
                    "x": int(r.left), "y": int(r.top),
                    "w": max(1, int(r.right - r.left)), "h": max(1, int(r.bottom - r.top)),
                    "primary": bool(info.dwFlags & 1), "name": str(info.szDevice),
                })
            return True
        user32.EnumDisplayMonitors(None, None, _MonitorEnumProc(_cb), 0)
    except Exception:
        out = []
    if not out:
        out = [{"x": 0, "y": 0, "w": int(user32.GetSystemMetrics(0) or 1920),
                "h": int(user32.GetSystemMetrics(1) or 1080), "primary": True, "name": "DISPLAY1"}]
    out.sort(key=lambda m: (0 if m.get("primary") else 1, m.get("x", 0), m.get("y", 0)))
    for i, m in enumerate(out):
        m["index"] = i
    return out


def active_monitor():
    global _MONITOR_INDEX
    ms = enumerate_monitors()
    if _MONITOR_INDEX < 0 or _MONITOR_INDEX >= len(ms):
        _MONITOR_INDEX = 0
    return ms[_MONITOR_INDEX]


def monitor_list_public():
    return [{"index": m["index"], "w": m["w"], "h": m["h"], "primary": bool(m.get("primary"))} for m in enumerate_monitors()]


def set_active_monitor(index):
    global _MONITOR_INDEX
    ms = enumerate_monitors()
    try:
        idx = int(index)
    except Exception:
        return None
    if idx < 0 or idx >= len(ms):
        return None
    _MONITOR_INDEX = idx
    return ms[idx]


def screen_size():
    m = active_monitor()
    return int(m["w"]), int(m["h"])


def _clamp01(v, default=0.5):
    try:
        f = float(v)
    except Exception:
        return default
    if f != f:  # NaN
        return default
    return 0.0 if f < 0.0 else (1.0 if f > 1.0 else f)


def mouse_move_norm(x=None, y=None):
    m = active_monitor()
    w, h, left, top = m["w"], m["h"], m["x"], m["y"]
    if x is not None:
        px = int(left + round(_clamp01(x) * (w - 1)))
        py = int(top + round(_clamp01(y) * (h - 1)))
        user32.SetCursorPos(px, py)


def _mouse_button_event(button, down):
    b = (button or "left").lower()
    flags = BUTTON_FLAGS.get(b, BUTTON_FLAGS["left"])
    user32.mouse_event(flags[0] if down else flags[1], 0, 0, 0, 0)


def mouse_click(button="left", double=False):
    _mouse_button_event(button, True)
    time.sleep(0.012)
    _mouse_button_event(button, False)
    if double:
        time.sleep(0.075)
        _mouse_button_event(button, True)
        time.sleep(0.012)
        _mouse_button_event(button, False)


def mouse_wheel(notches):
    try:
        n = float(notches)
    except Exception:
        return
    n = max(-200.0, min(200.0, n))
    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(round(n * 120.0)) & 0xFFFFFFFF, 0)


_rel_lock = threading.Lock()
_rel_acc_x = 0.0
_rel_acc_y = 0.0


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL


def mouse_move_rel(dx, dy):
    """Relative pointer move for the phone's Trackpad tab (linear, no OS acceleration)."""
    global _rel_acc_x, _rel_acc_y
    try:
        fdx = float(dx)
        fdy = float(dy)
    except Exception:
        return
    if fdx != fdx or fdy != fdy:
        return
    fdx = max(-400.0, min(400.0, fdx))
    fdy = max(-400.0, min(400.0, fdy))
    with _rel_lock:
        _rel_acc_x += fdx
        _rel_acc_y += fdy
        ix = int(_rel_acc_x)
        iy = int(_rel_acc_y)
        _rel_acc_x -= ix
        _rel_acc_y -= iy
        if not ix and not iy:
            return
        pt = _POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return
        m = active_monitor()
        left, top, w, h = m["x"], m["y"], m["w"], m["h"]
        nx = max(left, min(left + w - 1, pt.x + ix))
        ny = max(top, min(top + h - 1, pt.y + iy))
        user32.SetCursorPos(nx, ny)


_wake_lock = threading.Lock()
_last_wake_ts = 0.0


def wake_display_hard():
    """Wake the display safely (never sends SC_MONITORPOWER, which can cause display power-state loops on some Modern Standby laptops."""
    global _last_wake_ts
    now = time.time()
    with _wake_lock:
        if now - _last_wake_ts < 1.2:
            return
        _last_wake_ts = now
    try:
        kernel32.SetThreadExecutionState(ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    except Exception:
        pass
    try:
        user32.mouse_event(MOUSEEVENTF_MOVE, 1, 0, 0, 0)
        time.sleep(0.015)
        user32.mouse_event(MOUSEEVENTF_MOVE, 0xFFFFFFFF, 0, 0, 0)
    except Exception:
        pass
    try:
        pt = _POINT()
        m = active_monitor()
        left, top, w, h = m["x"], m["y"], m["w"], m["h"]
        if user32.GetCursorPos(ctypes.byref(pt)) and w > 4 and left <= pt.x < left + w and top <= pt.y < top + h:
            nx = pt.x + 1 if pt.x < left + w - 2 else pt.x - 1
            user32.SetCursorPos(nx, pt.y)
            time.sleep(0.02)
            user32.SetCursorPos(pt.x, pt.y)
    except Exception:
        pass


_bt_disc_lock = threading.Lock()
_bt_disc_token = 0


def _bluetooth_api():
    for name in ("bluetoothapis.dll", "bthprops.cpl"):
        try:
            dll = ctypes.WinDLL(name, use_last_error=True)
            dll.BluetoothEnableDiscovery.argtypes = [wintypes.HANDLE, wintypes.BOOL]
            dll.BluetoothEnableDiscovery.restype = wintypes.BOOL
            dll.BluetoothEnableIncomingConnections.argtypes = [wintypes.HANDLE, wintypes.BOOL]
            dll.BluetoothEnableIncomingConnections.restype = wintypes.BOOL
            dll.BluetoothIsDiscoverable.argtypes = [wintypes.HANDLE]
            dll.BluetoothIsDiscoverable.restype = wintypes.BOOL
            return dll
        except Exception:
            continue
    return None


def set_bt_discoverable(seconds=120):
    """Best-effort: make this PC discoverable to Bluetooth devices for a while so the phone can
    find it and start pairing. Uses only the documented user-mode Win32 Bluetooth API
    (BluetoothEnableIncomingConnections / BluetoothEnableDiscovery) - no registry or driver
    changes. Some Windows builds still require the Settings Add-device window; the phone app
    falls back to making the phone visible instead."""
    global _bt_disc_token
    try:
        seconds = max(15, min(int(seconds or 120), 300))
    except Exception:
        seconds = 120
    dll = _bluetooth_api()
    if dll is None:
        return {"ok": False, "error": "bluetooth api unavailable"}
    try:
        try:
            dll.BluetoothEnableIncomingConnections(None, True)
        except Exception:
            pass
        ok = bool(dll.BluetoothEnableDiscovery(None, True))
        # Windows returns FALSE with E_INVALIDARG if discovery is already on, so report the
        # actual radio state instead of the "changed" result.
        try:
            now_disc = bool(dll.BluetoothIsDiscoverable(None))
        except Exception:
            now_disc = ok
        with _bt_disc_lock:
            _bt_disc_token += 1
            token = _bt_disc_token

        def _expire():
            with _bt_disc_lock:
                if token != _bt_disc_token:
                    return
            try:
                dll.BluetoothEnableDiscovery(None, False)
            except Exception:
                pass

        t = threading.Timer(seconds, _expire)
        t.daemon = True
        t.start()
        return {"ok": True, "discoverable": now_disc, "changed": ok, "seconds": seconds}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def enable_shutdown_privilege():
    """Enable SeShutdownPrivilege in this process token so SetSuspendState actually works as a normal user."""
    try:
        advapi32 = ctypes.windll.advapi32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
        advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
        advapi32.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        class LUID(ctypes.Structure):
            _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

        class LUID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

        class TOKEN_PRIVILEGES(ctypes.Structure):
            _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)):
            return False
        try:
            luid = LUID()
            if not advapi32.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(luid)):
                return False
            tp = TOKEN_PRIVILEGES()
            tp.PrivilegeCount = 1
            tp.Privileges[0].Luid = luid
            tp.Privileges[0].Attributes = 0x00000002  # SE_PRIVILEGE_ENABLED
            ctypes.set_last_error(0)
            ok = advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
            err = ctypes.get_last_error()
            return bool(ok) and err == 0
        finally:
            kernel32.CloseHandle(token)
    except Exception:
        return False


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ULONG_PTR]
user32.keybd_event.restype = None

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "pause": 0x13,
    "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "end": 0x23, "home": 0x24, "arrowleft": 0x25, "left": 0x25,
    "arrowup": 0x26, "up": 0x26, "arrowright": 0x27, "right": 0x27,
    "arrowdown": 0x28, "down": 0x28, "printscreen": 0x2C, "prtsc": 0x2C,
    "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C, "apps": 0x5D, "menu": 0x5D,
    "sleep": 0x5F, "numlock": 0x90, "scrolllock": 0x91,
    "multiply": 0x6A, "add": 0x6B, "separator": 0x6C, "subtract": 0x6D,
    "decimal": 0x6E, "divide": 0x6F,
    "volume_mute": 0xAD, "mute": 0xAD, "volume_down": 0xAE, "voldown": 0xAE,
    "volume_up": 0xAF, "volup": 0xAF, "media_next": 0xB0, "next": 0xB0,
    "media_prev": 0xB1, "prev": 0xB1, "previous": 0xB1, "media_stop": 0xB2,
    "stop": 0xB2, "media_play_pause": 0xB3, "play_pause": 0xB3, "playpause": 0xB3,
    "semicolon": 0xBA, "equals": 0xBB, "comma": 0xBC, "minus": 0xBD,
    "period": 0xBE, "slash": 0xBF, "grave": 0xC0, "backtick": 0xC0,
    "bracketleft": 0xDB, "backslash": 0xDC, "bracketright": 0xDD, "quote": 0xDE,
}
for _i in range(1, 25):
    VK["f%d" % _i] = 0x6F + _i

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E,
    0x5B, 0x5C, 0x5D, 0x90, 0x2F, 0xA3, 0xA5,
}
MOD_VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "lwin": 0x5B}
MEDIA_KEYS = {
    "play_pause": "play_pause", "playpause": "play_pause", "play": "play_pause",
    "next": "next", "next_track": "next", "prev": "prev", "previous": "prev",
    "stop": "stop", "mute": "mute", "volume_mute": "mute",
    "volup": "volup", "volume_up": "volup", "voldown": "voldown", "volume_down": "voldown",
}


def _vk_press(vk, extended=False, up=False):
    scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
    flags = 0
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if up:
        flags |= KEYEVENTF_KEYUP
    user32.keybd_event(vk, scan, flags, 0)


def _resolve_key(key):
    if key is None:
        return None
    k = str(key)
    low = k.strip().lower()
    if low in VK:
        vk = VK[low]
        return vk, vk in EXTENDED_VKS, False
    if len(k) == 1:
        code = ord(k)
        if code > 0xFFFF:
            return None
        res = user32.VkKeyScanW(k)
        if res != -1:
            vk = res & 0xFF
            state = (res >> 8) & 0xFF
            return vk, vk in EXTENDED_VKS, bool(state & 1)
    return None


def press_key(key, mods=None):
    mods = [str(m).strip().lower() for m in (mods or []) if str(m).strip()]
    resolved = _resolve_key(key)
    if resolved is None:
        return False
    vk, extended, need_shift = resolved
    if need_shift and "shift" not in mods:
        mods.append("shift")
    mod_vks = []
    for name in ("ctrl", "shift", "alt", "win"):
        if name in mods:
            mod_vks.append(MOD_VK[name])
    for mv in mod_vks:
        _vk_press(mv, False, False)
    if mod_vks:
        time.sleep(0.012)
    _vk_press(vk, extended, False)
    time.sleep(0.014)
    _vk_press(vk, extended, True)
    for mv in reversed(mod_vks):
        _vk_press(mv, False, True)
    return True


def _send_unicode_unit(unit):
    for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
        inp = INPUT()
        inp.type = 1
        inp.ki.wVk = 0
        inp.ki.wScan = unit & 0xFFFF
        inp.ki.dwFlags = flags
        inp.ki.time = 0
        inp.ki.dwExtraInfo = 0
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def type_text(text):
    s = str(text)
    if len(s) > 4000:
        s = s[:4000]
    for ch in s:
        if ch == "\r":
            continue
        if ch == "\n":
            press_key("enter")
            time.sleep(0.01)
            continue
        if ch == "\t":
            press_key("tab")
            time.sleep(0.01)
            continue
        data = ch.encode("utf-16-le", errors="ignore")
        for i in range(0, len(data), 2):
            unit = data[i] | (data[i + 1] << 8)
            _send_unicode_unit(unit)
        time.sleep(0.004)
    return True


# ---------------------------------------------------------------------------
# Clipboard
# ---------------------------------------------------------------------------
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p


def clipboard_get():
    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr) or ""
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def clipboard_set(text):
    data = (str(text) + "\0").encode("utf-16-le", errors="ignore")
    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            kernel32.GlobalFree(h)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            return False
        return True
    finally:
        user32.CloseClipboard()


CF_HDROP = 15
shell32 = ctypes.windll.shell32
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
shell32.DragQueryFileW.restype = wintypes.UINT


def clipboard_sequence():
    try:
        return int(user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def clipboard_files():
    """Return the file list currently on the Windows clipboard (CF_HDROP), or []."""
    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return []
    try:
        handle = user32.GetClipboardData(CF_HDROP)
        if not handle:
            return []
        count = int(shell32.DragQueryFileW(handle, 0xFFFFFFFF, None, 0) or 0)
        if count <= 0:
            return []
        out = []
        for i in range(min(count, 50)):
            ln = int(shell32.DragQueryFileW(handle, i, None, 0) or 0)
            if ln <= 0:
                continue
            buf = ctypes.create_unicode_buffer(ln + 1)
            shell32.DragQueryFileW(handle, i, buf, ln + 1)
            if buf.value:
                out.append(buf.value)
        return out
    except Exception:
        return []
    finally:
        try:
            user32.CloseClipboard()
        except Exception:
            pass


def _fmt_size(n):
    try:
        n = float(n)
    except Exception:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024.0 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "?"


# ---------------------------------------------------------------------------
# Brightness (WMI, via PowerShell; cached)
# ---------------------------------------------------------------------------
def _run_ps(command, timeout=7):
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
        return (r.stdout or "").strip()
    except Exception:
        return ""


def brightness_get():
    out = _run_ps(
        "try { $b = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1; "
        "if ($b) { [int]$b.CurrentBrightness } else { 'NONE' } } catch { 'NONE' }"
    )
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if lines and lines[-1].isdigit():
        return max(0, min(100, int(lines[-1])))
    return None


def brightness_set(value):
    value = max(0, min(100, int(value)))
    out = _run_ps(
        "$b=[int]%d; try { (Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop | "
        "Select-Object -First 1).WmiSetBrightness(1,$b); 'OK' } catch { 'ERR' }" % value
    )
    return out.splitlines()[-1].strip().endswith("OK") if out else False


# ---------------------------------------------------------------------------
# Screen capture
# ---------------------------------------------------------------------------
_RESAMPLE = getattr(getattr(Image, "Resampling", Image), "BILINEAR", 1) if Image is not None else 1


def draw_cursor_marker(img, mon):
    """Draw a clearly visible pointer at the real cursor position (GDI capture never includes the cursor).
    Only drawn when the cursor is on the selected monitor."""
    try:
        left, top, screen_w, screen_h = mon["x"], mon["y"], mon["w"], mon["h"]
        if screen_w <= 0 or screen_h <= 0:
            return img
        pt = _POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return img
        if not (left <= pt.x < left + screen_w and top <= pt.y < top + screen_h):
            return img
        iw, ih = img.size
        cx = int(round((pt.x - left + 0.5) * iw / float(screen_w)))
        cy = int(round((pt.y - top + 0.5) * ih / float(screen_h)))
        cx = max(0, min(iw - 1, cx))
        cy = max(0, min(ih - 1, cy))
        s = max(1.15, min(2.2, iw / 1150.0))
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        # highlight ring: black outer ring + amber inner ring so it shows on light and dark content
        r = int(round(10 * s))
        w_out = max(2, int(round(3.2 * s)))
        w_in = max(2, int(round(2.2 * s)))
        d.ellipse((cx - r - w_out, cy - r - w_out, cx + r + w_out, cy + r + w_out), outline=(0, 0, 0, 205), width=w_out)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(242, 169, 59, 255), width=w_in)
        # pointer arrow with its tip exactly at the cursor hot-spot
        rel = [(0, 0), (0, 18), (4.4, 13.8), (7.6, 21.0), (10.9, 19.5), (7.7, 12.4), (13.2, 12.4)]
        pts = [(cx + int(round(px * s)), cy + int(round(py * s))) for px, py in rel]
        off = max(2, int(round(2.0 * s)))
        d.polygon([(x + off, y + off) for x, y in pts], fill=(0, 0, 0, 215))
        d.polygon(pts, fill=(255, 255, 255, 255))
        return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    except Exception:
        return img


def capture_jpeg(max_width=1240, quality=56):
    if ImageGrab is None:
        raise RuntimeError("Pillow is not installed")
    try:
        max_width = int(max_width)
    except Exception:
        max_width = 1240
    try:
        quality = int(quality)
    except Exception:
        quality = 56
    max_width = max(480, min(2560, max_width))
    quality = max(25, min(90, quality))
    mon = active_monitor()
    bbox = (mon["x"], mon["y"], mon["x"] + mon["w"], mon["y"] + mon["h"])
    try:
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    except Exception:
        img = ImageGrab.grab(bbox=None, all_screens=False)
    w, h = img.size
    if w > max_width:
        new_h = max(1, int(round(h * max_width / float(w))))
        img = img.resize((max_width, new_h), _RESAMPLE)
    img = draw_cursor_marker(img, mon)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False, subsampling=2)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------
def resource_file(rel):
    return os.path.join(RES_DIR, rel)


def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        finally:
            s.close()
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def get_mac_addresses():
    """Physical network adapters (for the phone's Wake-on-LAN button)."""
    out = []
    if psutil is None:
        return out
    skip = (
        "loopback", "bluetooth", "vethernet", "hyper-v", "virtual", "wan miniport",
        "wi-fi direct", "pseudo", "tunnel", "teredo", "isatap", "tap-", "npcap",
        "docker", "vmware", "vbox", "virtualbox", "zerotier", "tailscale",
    )
    try:
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
    except Exception:
        return out
    for name, entries in addrs.items():
        low = str(name).lower()
        if "*" in str(name) or any(tok in low for tok in skip):
            continue
        mac = ""
        for entry in entries:
            fam = getattr(entry, "family", None)
            if fam == getattr(psutil, "AF_LINK", object()):
                mac = str(getattr(entry, "address", "") or "")
                break
        if not mac:
            try:
                mac = str(psutil.net_if_addrs()[name][-1].address or "")
            except Exception:
                mac = ""
        mac = mac.replace("-", ":").upper().strip()
        if len(mac) != 17 or mac in ("00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"):
            continue
        if not all(c in "0123456789ABCDEF:" for c in mac):
            continue
        is_up = bool(getattr(stats.get(name), "isup", False)) if name in stats else False
        kind = "wifi" if ("wi-fi" in low or "wlan" in low or "wireless" in low) else ("ethernet" if "ethernet" in low else "other")
        out.append({"name": str(name), "mac": mac, "up": is_up, "kind": kind})
    out.sort(key=lambda m: (0 if m["kind"] == "ethernet" else (1 if m["kind"] == "wifi" else 2), 0 if m["up"] else 1, m["name"]))
    return out


INSTALL_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kimyos PC</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;
font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#f5f5f3;
background:radial-gradient(110% 90% at 50% 0%,#221b10 0%,#070708 45%,#000000 75%)}
.card{width:100%;max-width:460px;background:#101113;border:1px solid rgba(255,255,255,.09);
border-radius:26px;padding:26px 24px;box-shadow:0 24px 70px rgba(0,0,0,.55)}
.badge{display:inline-flex;align-items:center;gap:8px;font-size:12px;font-weight:700;color:#ffd27a;
background:rgba(242,169,59,.1);border:1px solid rgba(242,169,59,.25);padding:5px 11px;border-radius:999px}
.badge i{width:7px;height:7px;border-radius:50%;background:#f2a93b;box-shadow:0 0 8px #f2a93b}
h1{font-size:28px;margin:16px 0 6px;letter-spacing:-.03em;color:#f5f5f3}
p{color:#9a9ca2;line-height:1.55;font-size:14px;margin:0 0 14px}
.btn{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;height:52px;border-radius:16px;
text-decoration:none;font-weight:800;font-size:15px;color:#171107;margin:6px 0 16px;
background:linear-gradient(135deg,#ffc45c,#f2a93b 58%,#e19524);box-shadow:0 12px 28px rgba(242,169,59,.25)}
.steps{margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:9px}
.steps li{display:flex;gap:11px;font-size:13.5px;color:#d9dad6;line-height:1.45}
.steps b{flex:0 0 auto;width:23px;height:23px;border-radius:8px;background:rgba(242,169,59,.14);border:1px solid rgba(242,169,59,.24);
display:grid;place-items:center;font-size:12px;color:#f2a93b}
.note{margin-top:16px;font-size:12px;color:#707379}
code{font-family:ui-monospace,Consolas,monospace;color:#ffd27a;font-size:12.5px;word-break:break-all}
</style></head><body><div class="card">
<span class="badge"><i></i>Kimyos PC is running</span>
<h1>Control this PC from your phone</h1>
<p>Install the <b>Kimyos</b> Android app, connect to the same Wi-Fi, and enter the pairing code shown in the Kimyos PC window.</p>
<a class="btn" href="/app.apk">Download Kimyos for Android</a>
<ol class="steps">
<li><b>1</b><span>Tap the button above on your phone and install the APK (allow install from this browser if Android asks).</span></li>
<li><b>2</b><span>Open <b>Kimyos</b> on your phone. Your PC should appear under Nearby PCs.</span></li>
<li><b>3</b><span>Tap your PC, enter the 6-digit pairing code from the PC window and start controlling.</span></li>
</ol>
<p class="note">PC address: <code>__URL__</code> &nbsp;|&nbsp; If the PC isn't listed automatically, type the address shown in the PC window.</p>
</div></body></html>"""


PAIR_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pair with Kimyos</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;
font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:#f5f5f3;
background:radial-gradient(110% 90% at 50% 0%,#221b10 0%,#070708 45%,#000000 75%)}
.card{width:100%;max-width:460px;background:#101113;border:1px solid rgba(255,255,255,.09);
border-radius:26px;padding:26px 24px;box-shadow:0 24px 70px rgba(0,0,0,.55)}
.badge{display:inline-flex;align-items:center;gap:8px;font-size:12px;font-weight:700;color:#ffd27a;
background:rgba(242,169,59,.1);border:1px solid rgba(242,169,59,.25);padding:5px 11px;border-radius:999px}
.badge i{width:7px;height:7px;border-radius:50%;background:#f2a93b;box-shadow:0 0 8px #f2a93b}
h1{font-size:26px;margin:16px 0 6px;letter-spacing:-.03em;color:#f5f5f3}
p{color:#9a9ca2;line-height:1.55;font-size:14px;margin:0 0 14px}
.btn{display:flex;align-items:center;justify-content:center;gap:8px;width:100%;height:54px;border-radius:16px;
text-decoration:none;font-weight:800;font-size:15px;color:#171107;margin:8px 0 12px;
background:linear-gradient(135deg,#ffc45c,#f2a93b 58%,#e19524);box-shadow:0 12px 28px rgba(242,169,59,.25)}
.btn2{display:flex;align-items:center;justify-content:center;width:100%;height:44px;border-radius:14px;
text-decoration:none;font-weight:700;font-size:13px;color:#f5f5f3;margin:0 0 14px;
background:#17191c;border:1px solid rgba(255,255,255,.12)}
.note{margin-top:12px;font-size:12px;color:#8b8d93;line-height:1.6}
code{font-family:ui-monospace,Consolas,monospace;color:#ffd27a;font-size:13px;word-break:break-all}
.big{font-size:24px;font-weight:800;letter-spacing:.08em;color:#f5f5f3;font-family:ui-monospace,Consolas,monospace}
</style></head><body><div class="card">
<span class="badge"><i></i>Kimyos QR pairing</span>
<h1>Connect to __NAME__</h1>
<p>Your phone scanned the Kimyos QR code. Tap the button below to open the Kimyos app and connect automatically.</p>
<a class="btn" href="kimyos://connect?host=__HOST__&amp;port=__PORT__&amp;pin=__PIN__">Open Kimyos &amp; Connect</a>
<p>If the button does not open the app, install or update Kimyos first, then come back and tap it again.</p>
<a class="btn2" href="/app.apk">Download Kimyos.apk</a>
<p class="note">PC address <code>__HOST__:__PORT__</code><br>Pairing code <span class="big">__PIN__</span><br>
Or type these in the app under "Or connect manually". The code closes access when you tap New code in Kimyos PC.</p>
</div></body></html>"""


def make_pairing_qr(data):
    if qrcode is None:
        return None
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.make_image(fill_color="#000000", back_color="#ffffff").convert("RGB")


# ---------------------------------------------------------------------------
# Core application
# ---------------------------------------------------------------------------
class BedControlApp:
    def __init__(self, port=None, data_dir=None, headless=False):
        self.data_dir = os.path.abspath(data_dir or DEFAULT_DATA_DIR)
        os.makedirs(self.data_dir, exist_ok=True)
        self.cfg_file = os.path.join(self.data_dir, "config.json")
        self.cfg = self._load_config()
        self.port = int(port or self.cfg.get("port") or DEFAULT_PORT)
        self.headless = bool(headless)
        self.pc_name = self.cfg.get("device_name") or socket.gethostname()
        self.stop_event = threading.Event()
        self.httpd = None
        self._http_thread = None
        self._discovery_sock = None
        self._discovery_thread = None
        self._keep_thread = None
        self._capture_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._events_lock = threading.Lock()
        self.events = deque(maxlen=120)
        self._event_id = 0
        self.last_phone_ts = 0.0
        self.last_phone_ip = ""
        self.viewing = False
        self.keep_awake_enabled = bool(self.cfg.get("keep_awake", True))
        self.last_view_ts = 0.0
        self.last_input_ts = 0.0
        self.display_hold_until = 0.0
        self.brightness = None
        self._brightness_checked = False
        self.apk_bytes = self._load_apk()
        self._power_lock = threading.Lock()
        self._sleep_lock = threading.Lock()
        self._sleep_cancel = None
        self._sleep_minutes = 0.0
        self._sleep_fire_at = 0.0
        self._sleeping = False
        self._sleep_started = 0.0
        self._shares_lock = threading.Lock()
        self._shares = []
        self._share_seq = clipboard_sequence()
        self._share_thread = None
        self._pin_fail_lock = threading.Lock()
        self._pin_fails = {}
        self.show_event = threading.Event()
        if psutil is not None:
            try:
                psutil.cpu_percent(interval=None)
            except Exception:
                pass

    # ---------- config / apk ----------
    def _load_config(self):
        cfg = {}
        try:
            with open(self.cfg_file, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
        except Exception:
            cfg = {}
        changed = False
        pin = str(cfg.get("pin", ""))
        if not (len(pin) == 6 and pin.isdigit()):
            pin = "%06d" % (secrets.randbelow(900000) + 100000)
            cfg["pin"] = pin
            changed = True
        if "port" not in cfg:
            cfg["port"] = DEFAULT_PORT
            changed = True
        if "keep_awake" not in cfg:
            cfg["keep_awake"] = True
            changed = True
        if changed:
            self._save_config_dict(cfg)
        return cfg

    def _save_config_dict(self, cfg):
        try:
            tmp = self.cfg_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
            os.replace(tmp, self.cfg_file)
        except Exception as exc:
            self.log("Could not save config: %s" % exc)

    def save_config(self):
        self._save_config_dict(self.cfg)

    def regenerate_pin(self):
        pin = "%06d" % (secrets.randbelow(900000) + 100000)
        self.cfg["pin"] = pin
        self.save_config()
        self.log("Pairing code changed - reconnect on your phone with the new code")
        return pin

    def _load_apk(self):
        candidates = [
            resource_file("Kimyos.apk"),
            resource_file(os.path.join("assets", "Kimyos.apk")),
            os.path.join(BASE_DIR, "assets", "Kimyos.apk"),
            os.path.join(os.path.dirname(BASE_DIR), "dist", "Kimyos.apk"),
            os.path.join(BASE_DIR, "Kimyos.apk"),
            resource_file("UnderControl.apk"),
            resource_file(os.path.join("assets", "UnderControl.apk")),
            resource_file("BedControl.apk"),
            resource_file(os.path.join("assets", "BedControl.apk")),
            os.path.join(BASE_DIR, "assets", "BedControl.apk"),
            os.path.join(os.path.dirname(BASE_DIR), "dist", "BedControl.apk"),
            os.path.join(BASE_DIR, "BedControl.apk"),
        ]
        for p in candidates:
            try:
                if p and os.path.isfile(p):
                    with open(p, "rb") as f:
                        return f.read()
            except Exception:
                pass
        return None

    # ---------- logging ----------
    def log(self, msg):
        line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
        with self._events_lock:
            self._event_id += 1
            self.events.append((self._event_id, line))
        if self.headless:
            try:
                print(line, flush=True)
            except Exception:
                pass

    def get_events_since(self, last_id):
        with self._events_lock:
            out = [item for item in self.events if item[0] > last_id]
            if out:
                return out, out[-1][0]
            return [], last_id

    # ---------- lifecycle ----------
    def start(self):
        handler = ApiHandler
        self.httpd = BedControlHTTPServer(("0.0.0.0", self.port), handler)
        self.httpd.app = self
        self._http_thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.3}, daemon=True, name="bedcontrol-http")
        self._http_thread.start()

        # UDP discovery responder
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("", DISCOVERY_PORT))
            s.settimeout(0.6)
            self._discovery_sock = s
            self._discovery_thread = threading.Thread(target=self._discovery_loop, daemon=True, name="bedcontrol-discovery")
            self._discovery_thread.start()
        except OSError as exc:
            self.log("Discovery responder unavailable: %s" % exc)

        self._keep_thread = threading.Thread(target=self._keep_awake_loop, daemon=True, name="bedcontrol-awake")
        self._keep_thread.start()

        threading.Thread(target=self._brightness_probe, daemon=True, name="bedcontrol-brightness").start()

        self._share_thread = threading.Thread(target=self._share_watch_loop, daemon=True, name="bedcontrol-shares")
        self._share_thread.start()

        self.log("Kimyos PC ready - %s" % self.phone_url())
        if not self.headless:
            pass

    def stop(self):
        self.stop_event.set()
        try:
            if self.httpd is not None:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:
            pass
        try:
            if self._discovery_sock is not None:
                self._discovery_sock.close()
        except Exception:
            pass
        try:
            kernel32.SetThreadExecutionState(0x80000000)  # clear on GUI thread too (no-op if not set)
        except Exception:
            pass

    def phone_url(self):
        return "http://%s:%d" % (get_lan_ip(), self.port)

    # ---------- files offered to the phone (phone inbox) ----------
    def get_shares(self):
        with self._shares_lock:
            return [{
                "id": s["id"], "name": s["name"], "size": s["size"],
                "is_apk": s["name"].lower().endswith(".apk"), "source": s.get("source", ""),
            } for s in self._shares]

    def get_share(self, sid):
        with self._shares_lock:
            for s in self._shares:
                if s["id"] == sid:
                    return dict(s)
        return None

    def remove_share(self, sid):
        with self._shares_lock:
            before = len(self._shares)
            self._shares = [s for s in self._shares if s["id"] != sid]
            return len(self._shares) != before

    def offer_files(self, paths, source="local", announce=True):
        """Queue local files for the phone. Only files explicitly chosen/copied are offered."""
        added = []
        if not isinstance(paths, (list, tuple)):
            paths = [paths]
        with self._shares_lock:
            existing = {s["path"].lower() for s in self._shares}
            for raw in paths:
                try:
                    p = os.path.abspath(os.path.realpath(os.path.expanduser(str(raw))))
                    if not os.path.isfile(p):
                        continue
                    low = p.lower()
                    if low in existing:
                        continue
                    st = os.stat(p)
                    size = int(st.st_size)
                    if size > MAX_SHARE_BYTES:
                        continue
                    item = {
                        "id": secrets.token_hex(8), "path": p, "name": os.path.basename(p) or "file",
                        "size": size, "mtime": st.st_mtime, "source": source,
                    }
                except Exception:
                    continue
                self._shares.append(item)
                existing.add(item["path"].lower())
                added.append(item)
            if len(self._shares) > 30:
                self._shares = self._shares[-30:]
        if added and announce:
            names = ", ".join(x["name"] for x in added[:3])
            if len(added) > 3:
                names += " +%d more" % (len(added) - 3)
            self.log("Ready to copy to phone: %s" % names)
        return added

    def _share_watch_loop(self):
        """Watch for files copied in Explorer (Ctrl+C) without ever touching text clipboard content."""
        while not self.stop_event.is_set():
            try:
                seq = clipboard_sequence()
                if seq != self._share_seq:
                    self._share_seq = seq
                    files = clipboard_files()
                    if files:
                        self.offer_files(files, source="clipboard")
            except Exception:
                pass
            if self.stop_event.wait(0.45):
                break

    # ---------- pairing-code rate limiting ----------
    def auth_retry_after(self, ip):
        now = time.time()
        with self._pin_fail_lock:
            ent = self._pin_fails.get(ip)
            if not ent:
                return 0
            rem = ent.get("blocked_until", 0) - now
            return int(rem) + 1 if rem > 0 else 0

    def auth_failed(self, ip):
        now = time.time()
        with self._pin_fail_lock:
            ent = self._pin_fails.setdefault(ip, {"count": 0, "first": now, "blocked_until": 0.0})
            if now - ent.get("first", 0) > 60.0:
                ent["count"] = 0
                ent["first"] = now
            ent["count"] = int(ent.get("count", 0)) + 1
            if ent["count"] >= 12:
                ent["blocked_until"] = now + 60.0
                ent["count"] = 0
                ent["first"] = now
                self.log("Too many wrong pairing codes from %s - paused for 60 s" % (ip or "?"))
            if len(self._pin_fails) > 64:
                for k in list(self._pin_fails.keys()):
                    e = self._pin_fails.get(k) or {}
                    if e.get("blocked_until", 0) < now and now - e.get("first", 0) > 180:
                        self._pin_fails.pop(k, None)

    def auth_ok(self, ip):
        with self._pin_fail_lock:
            self._pin_fails.pop(ip, None)

    # ---------- background threads ----------
    def _discovery_loop(self):
        payload = json.dumps({
            "app": APP_NAME, "version": VERSION, "name": self.pc_name,
            "ip": get_lan_ip(), "port": self.port,
        }).encode("utf-8")
        while not self.stop_event.is_set():
            try:
                data, addr = self._discovery_sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                if data.strip() == b"BEDCONTROL_DISCOVER_V1":
                    self._discovery_sock.sendto(payload, addr)
            except Exception:
                pass

    def mark_awake_if_needed(self, force=False):
        if not self._sleeping:
            return
        # Ignore in-flight phone requests during the first seconds of going to sleep,
        # otherwise they would cancel the sleep we just started.
        if not force and self._sleep_started and (time.time() - self._sleep_started) < 8.0:
            return
        self._sleeping = False
        self._sleep_started = 0.0
        with self._state_lock:
            self.last_view_ts = 0.0
            self.last_input_ts = 0.0
        self.log("PC woke up - Kimyos is available again")

    def _keep_awake_loop(self):
        last_flags = None
        last_tick = time.time()
        last_wall = time.time()
        try:
            while not self.stop_event.is_set():
                now = time.time()
                elapsed = now - last_tick
                last_tick = now
                wall_now = time.time()
                wall_gap = wall_now - last_wall
                last_wall = wall_now
                # Detect an actual sleep/resume: either time jumped forward, or the wall clock
                # advanced much more than the monotonic clock (QPC may pause during Modern Standby).
                # Fail-safe for "Keep PC awake": if a Sleep request did not actually put the
                # machine into Modern Standby (still running 25 s later), or right after a real
                # resume, clear the sleeping flag and restore the keep-awake request.
                if self._sleeping and (elapsed > 3.0 or (wall_gap - elapsed) > 3.0
                                       or (self._sleep_started and (wall_now - self._sleep_started) > 25.0)):
                    self.mark_awake_if_needed(force=True)
                with self._state_lock:
                    enabled = self.keep_awake_enabled
                    active = ((time.time() - max(self.last_view_ts, self.last_input_ts)) < 8.0
                              or time.time() < self.display_hold_until)
                    sleeping = self._sleeping
                try:
                    if sleeping:
                        if last_flags != ES_CONTINUOUS:
                            kernel32.SetThreadExecutionState(ES_CONTINUOUS)
                            last_flags = ES_CONTINUOUS
                    elif enabled:
                        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
                        if active:
                            flags |= ES_DISPLAY_REQUIRED
                        kernel32.SetThreadExecutionState(flags)
                        last_flags = flags
                    else:
                        if last_flags != ES_CONTINUOUS:
                            kernel32.SetThreadExecutionState(ES_CONTINUOUS)
                            last_flags = ES_CONTINUOUS
                except Exception:
                    pass
                self.stop_event.wait(0.55)
        finally:
            try:
                kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            except Exception:
                pass

    def request_display_wake(self, hold=15.0):
        """Wake the panel and keep it required for `hold` seconds.

        The keep-awake loop (a long-lived thread) holds ES_DISPLAY_REQUIRED until
        display_hold_until, and wake_display_hard() nudges the pointer once right here plus a
        few more times from a short burst thread, so a display that has been off for a while
        comes back reliably. Never sends SC_MONITORPOWER."""
        now = time.time()
        with self._state_lock:
            self.last_view_ts = now
            self.last_input_ts = now
            self.display_hold_until = max(self.display_hold_until, now + max(1.0, float(hold)))
        wake_display_hard()
        try:
            threading.Thread(target=self._display_wake_burst, daemon=True).start()
        except Exception:
            pass

    def _display_wake_burst(self):
        for _ in range(3):
            if self.stop_event.wait(1.25):
                return
            try:
                wake_display_hard()
            except Exception:
                pass

    def _brightness_probe(self):
        val = brightness_get()
        with self._state_lock:
            self.brightness = val
            self._brightness_checked = True
        if val is not None:
            self.log("Brightness control ready (%d%%)" % val)

    def adjust_brightness(self, delta):
        try:
            delta = int(delta)
        except Exception:
            return None
        with self._state_lock:
            cur = self.brightness
        if cur is None:
            cur = brightness_get()
        if cur is None:
            return None
        new = max(0, min(100, cur + delta))
        ok = brightness_set(new)
        if ok:
            with self._state_lock:
                self.brightness = new
            threading.Timer(0.9, self._refresh_brightness).start()
            return new
        return None

    def _refresh_brightness(self):
        val = brightness_get()
        if val is not None:
            with self._state_lock:
                self.brightness = val

    # ---------- phone tracking / state ----------
    def note_phone(self, ip):
        now = time.time()
        with self._state_lock:
            was_offline = (now - self.last_phone_ts) > 20.0
            self.last_phone_ts = now
            self.last_phone_ip = ip or ""
        if was_offline:
            self.log("Phone connected: %s" % (ip or "?"))

    def _note_input(self):
        if self._sleeping:
            return
        now = time.time()
        with self._state_lock:
            gap = now - max(self.last_view_ts, self.last_input_ts)
            self.last_input_ts = now
        if gap > 8.0:
            self.request_display_wake(hold=10.0)

    # ---------- sleep timer ----------
    def sleep_timer_state(self):
        with self._sleep_lock:
            fire_at = self._sleep_fire_at
            minutes = self._sleep_minutes
        rem = int(max(0, round(fire_at - time.time()))) if fire_at else 0
        return {"active": bool(fire_at and rem > 0), "minutes": minutes, "remaining_sec": rem}

    def cancel_sleep_timer(self, silent=False):
        with self._sleep_lock:
            ev = self._sleep_cancel
            self._sleep_cancel = None
            self._sleep_minutes = 0.0
            self._sleep_fire_at = 0.0
        if ev is not None:
            ev.set()
            if not silent:
                self.log("Sleep timer cancelled")
            return True
        return False

    def set_sleep_timer(self, minutes):
        try:
            minutes = float(minutes)
        except Exception:
            return {"ok": False, "error": "invalid minutes"}
        if minutes <= 0:
            self.cancel_sleep_timer()
            return {"ok": True, "minutes": 0, "sleep_timer": self.sleep_timer_state()}
        if minutes > 720:
            return {"ok": False, "error": "maximum 12 hours"}
        ev = threading.Event()
        with self._sleep_lock:
            old = self._sleep_cancel
            self._sleep_cancel = ev
            self._sleep_minutes = minutes
            self._sleep_fire_at = time.time() + minutes * 60.0
        if old is not None:
            old.set()
        label = ("%d" % minutes) if abs(minutes - round(minutes)) < 0.01 else ("%g" % minutes)
        self.log("Sleep timer set: PC will sleep in %s minutes" % label)
        threading.Thread(target=self._sleep_timer_worker, args=(minutes * 60.0, ev), daemon=True, name="kimyos-sleep-timer").start()
        return {"ok": True, "minutes": minutes, "sleep_timer": self.sleep_timer_state()}

    def _sleep_timer_worker(self, seconds, ev):
        if ev.wait(max(0.05, seconds)):
            return
        with self._sleep_lock:
            if self._sleep_cancel is not ev:
                return
            self._sleep_cancel = None
            self._sleep_minutes = 0.0
            self._sleep_fire_at = 0.0
        if self.stop_event.is_set():
            return
        self.log("Sleep timer fired - putting the PC to sleep")
        self.do_power("sleep")

    def set_monitor_index(self, index):
        m = set_active_monitor(index)
        if not m:
            return {"ok": False, "error": "invalid monitor"}
        self.log("Viewing monitor %d (%dx%d)" % (m["index"] + 1, m["w"], m["h"]))
        return {"ok": True, "monitor": m["index"], "screen": {"w": m["w"], "h": m["h"]}}

    def get_state(self):
        cpu_pct = 0.0
        mem_pct = 0.0
        bat = None
        uptime = 0
        if psutil is not None:
            try:
                cpu_pct = psutil.cpu_percent(interval=None)
            except Exception:
                pass
            try:
                mem_pct = psutil.virtual_memory().percent
            except Exception:
                pass
            try:
                b = psutil.sensors_battery()
                if b is not None:
                    bat = {"percent": int(round(b.percent)), "plugged": bool(b.power_plugged)}
            except Exception:
                pass
            try:
                uptime = time.time() - psutil.boot_time()
            except Exception:
                pass
        mon = active_monitor()
        now = time.time()
        with self._state_lock:
            ka = self.keep_awake_enabled
            br = self.brightness
            viewing = (now - max(self.last_view_ts, self.last_input_ts)) < 8.0
            phone_ts = self.last_phone_ts
            phone_ip = self.last_phone_ip
        return {
            "ok": True,
            "app": APP_NAME,
            "version": VERSION,
            "name": self.pc_name,
            "ip": get_lan_ip(),
            "port": self.port,
            "screen": {"w": mon["w"], "h": mon["h"]},
            "monitor": mon["index"],
            "monitors": monitor_list_public(),
            "battery": bat,
            "cpu_percent": round(float(cpu_pct), 1),
            "mem_percent": round(float(mem_pct), 1),
            "uptime_sec": int(max(0, uptime)),
            "keep_awake": ka,
            "brightness": br,
            "viewing": viewing,
            "phone_seen_sec": (int(now - phone_ts) if phone_ts else None),
            "phone_ip": phone_ip or "",
            "macs": get_mac_addresses(),
            "shares": self.get_shares(),
            "sleep_timer": self.sleep_timer_state(),
        }

    def screen_jpeg(self, max_width, quality):
        now = time.time()
        with self._state_lock:
            idle = (now - max(self.last_view_ts, self.last_input_ts)) > 8.0
            self.last_view_ts = now
            sleeping = self._sleeping
        if idle and not sleeping:
            self.request_display_wake(hold=12.0)
            # give a display that was off a moment to come back before grabbing the first frame
            time.sleep(0.35)
        with self._capture_lock:
            return capture_jpeg(max_width, quality)

    # ---------- input handling ----------
    def handle_input(self, d):
        if not isinstance(d, dict):
            raise ValueError("invalid payload")
        t = str(d.get("t", "")).lower()
        if t == "wake_display":
            self.request_display_wake(hold=15.0)
            self.log("Display wake requested from phone")
            return {"ok": True}
        if t not in ("keepawake", "power", "sleep_timer", "monitor"):
            self._note_input()
        if t == "monitor":
            return self.set_monitor_index(d.get("index", 0))
        if t == "sleep_timer":
            return self.set_sleep_timer(d.get("minutes", 0))
        if t == "move":
            mouse_move_norm(d.get("x"), d.get("y"))
            return {"ok": True}
        if t == "move_rel":
            mouse_move_rel(d.get("dx", 0), d.get("dy", 0))
            return {"ok": True}
        if t == "down":
            mouse_move_norm(d.get("x"), d.get("y"))
            _mouse_button_event(d.get("button", "left"), True)
            return {"ok": True}
        if t == "up":
            _mouse_button_event(d.get("button", "left"), False)
            return {"ok": True}
        if t == "click":
            mouse_move_norm(d.get("x"), d.get("y"))
            mouse_click(d.get("button", "left"), bool(d.get("double")))
            return {"ok": True}
        if t == "wheel":
            mouse_wheel(d.get("delta", 0))
            return {"ok": True}
        if t == "key":
            ok = press_key(d.get("key"), d.get("mods") or [])
            return {"ok": ok}
        if t == "type":
            type_text(d.get("text", ""))
            return {"ok": True}
        if t == "media":
            key = MEDIA_KEYS.get(str(d.get("key", "")).lower())
            if not key:
                return {"ok": False, "error": "unknown media key"}
            press_key(key)
            return {"ok": True}
        if t == "brightness":
            new = self.adjust_brightness(d.get("delta", 0))
            return {"ok": new is not None, "brightness": new}
        if t == "open":
            return self.launch_app(str(d.get("target", "")).lower())
        if t == "url":
            return self.open_url(d.get("url", ""))
        if t == "keepawake":
            self.set_keep_awake(bool(d.get("enabled")))
            return {"ok": True, "keep_awake": self.keep_awake_enabled}
        if t == "power":
            return self.do_power(str(d.get("action", "")).lower())
        if t == "bt_discover":
            res = set_bt_discoverable(d.get("seconds", 120))
            self.log("Bluetooth discoverable request for phone pairing: %s" % res)
            return res
        return {"ok": False, "error": "unknown action"}

    def set_keep_awake(self, enabled):
        with self._state_lock:
            self.keep_awake_enabled = bool(enabled)
        self.cfg["keep_awake"] = bool(enabled)
        self.save_config()
        self.log("Keep-awake %s" % ("enabled" if enabled else "disabled"))

    # ---------- apps & urls ----------
    def launch_app(self, target):
        try:
            if target == "browser":
                os.startfile("https://www.google.com")
            elif target == "youtube":
                os.startfile("https://www.youtube.com")
            elif target == "explorer":
                subprocess.Popen(["explorer.exe"])
            elif target == "notepad":
                subprocess.Popen(["notepad.exe"])
            elif target == "calculator":
                subprocess.Popen(["calc.exe"])
            elif target == "terminal":
                try:
                    subprocess.Popen(["wt.exe"])
                except Exception:
                    subprocess.Popen(["powershell.exe"], creationflags=CREATE_NO_WINDOW)
            elif target == "settings":
                os.startfile("ms-settings:")
            elif target == "taskmgr":
                subprocess.Popen(["taskmgr.exe"])
            else:
                return {"ok": False, "error": "unknown app"}
            self.log("Opened app: %s" % target)
            return {"ok": True}
        except Exception as exc:
            self.log("Could not open app %s: %s" % (target, exc))
            return {"ok": False, "error": str(exc)}

    def open_url(self, url):
        try:
            u = str(url or "").strip()
            if not u or len(u) > 2048:
                return {"ok": False, "error": "invalid url"}
            p = urlparse(u)
            if p.scheme.lower() not in ("http", "https") or not p.netloc:
                return {"ok": False, "error": "only http(s) urls are allowed"}
            os.startfile(u)
            self.log("Opened URL: %s" % p.netloc)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ---------- power ----------
    def do_power(self, action):
        if action == "lock":
            user32.LockWorkStation()
            self.log("PC locked")
            return {"ok": True}
        if action in ("sleep", "restart", "shutdown"):
            self.cancel_sleep_timer(silent=True)
            if not self._power_lock.acquire(blocking=False):
                return {"ok": False, "error": "power action already pending"}
            self.log({"sleep": "Sleep requested from phone", "restart": "Restart requested from phone", "shutdown": "Shutdown requested from phone"}[action])
            threading.Thread(target=self._power_worker, args=(action,), daemon=True).start()
            return {"ok": True}
        return {"ok": False, "error": "unknown power action"}

    def _power_worker(self, action):
        time.sleep(0.4)
        try:
            if action == "sleep":
                with self._state_lock:
                    self._sleeping = True
                    self._sleep_started = time.time()
                    self.last_view_ts = 0.0
                    self.last_input_ts = 0.0
                    self.display_hold_until = 0.0
                # let the keep-awake thread release ES_SYSTEM_REQUIRED/ES_DISPLAY_REQUIRED
                time.sleep(1.2)
                enable_shutdown_privilege()
                ok = 0
                if powrprof is not None:
                    try:
                        powrprof.SetSuspendState.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
                        powrprof.SetSuspendState.restype = wintypes.BOOLEAN
                        ok = powrprof.SetSuspendState(False, False, False)
                    except Exception:
                        ok = 0
                if not ok:
                    # Modern Standby (S0ix) systems reject SetSuspendState with ERROR_NOT_SUPPORTED.
                    # Windows enters Modern Standby shortly after the display is switched off (native sleep path),
                    # provided nothing keeps the display awake. We have released keep-awake and the phone stops streaming.
                    self.log("Modern Standby sleep - switching display off")
                    try:
                        user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)  # HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, off
                    except Exception as exc:
                        self.log("Display off for sleep failed: %s" % exc)
            elif action == "restart":
                subprocess.Popen(["shutdown.exe", "/r", "/t", "2", "/c", "Restart requested from Kimyos"], creationflags=CREATE_NO_WINDOW)
            elif action == "shutdown":
                subprocess.Popen(["shutdown.exe", "/s", "/t", "2", "/c", "Shutdown requested from Kimyos"], creationflags=CREATE_NO_WINDOW)
        except Exception as exc:
            self.log("Power action %s failed: %s" % (action, exc))
        finally:
            try:
                self._power_lock.release()
            except RuntimeError:
                pass


# ---------------------------------------------------------------------------
# HTTP server & handler
# ---------------------------------------------------------------------------
class BedControlHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    app = None

    def handle_error(self, request, client_address):
        # Phone browsers/WebViews frequently drop keep-alive sockets; that is normal.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, X-Pin",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Private-Network": "true",
    "Access-Control-Max-Age": "600",
}


class ApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Kimyos/" + VERSION

    def log_message(self, fmt, *args):
        return

    @property
    def app(self):
        return self.server.app

    # ---------- low level ----------
    def _send(self, code, body=b"", ctype="application/octet-stream", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in CORS_HEADERS.items():
                self.send_header(k, v)
            if extra:
                for k, v in extra.items():
                    self.send_header(k, v)
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, separators=(",", ":")).encode("utf-8"), "application/json; charset=utf-8")

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length < 0 or length > 300000:
            raise ValueError("payload too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("invalid json object")
        return data

    def _authorized(self):
        pin = (self.headers.get("X-Pin") or "").strip()
        expected = str(self.app.cfg.get("pin", ""))
        try:
            return hmac.compare_digest(pin, expected)
        except Exception:
            return False

    def _require_auth(self):
        ip = self.client_address[0]
        retry = self.app.auth_retry_after(ip)
        if retry > 0:
            self._json(429, {"ok": False, "error": "too_many_attempts", "retry_after": retry})
            return False
        if not self._authorized():
            self.app.auth_failed(ip)
            self._json(401, {"ok": False, "error": "bad_pin"})
            return False
        self.app.auth_ok(ip)
        self.app.note_phone(ip)
        try:
            self.app.mark_awake_if_needed()
        except Exception:
            pass
        return True

    # ---------- verbs ----------
    def do_OPTIONS(self):
        try:
            self.send_response(204)
            self.send_header("Content-Length", "0")
            booked = self.headers.get("Access-Control-Request-Headers")
            for k, v in CORS_HEADERS.items():
                if k == "Access-Control-Allow-Headers" and booked:
                    self.send_header(k, booked)
                else:
                    self.send_header(k, v)
            self.end_headers()
        except Exception:
            pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self._handle_get()
        except Exception as exc:
            try:
                self.app.log("GET error: %s" % exc)
            except Exception:
                pass
            try:
                self._json(500, {"ok": False, "error": "server_error"})
            except Exception:
                pass

    def _handle_get(self):
        app = self.app
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            html = INSTALL_PAGE.replace("__URL__", app.phone_url())
            self._send(200, html, "text/html; charset=utf-8")
            return

        if path in ("/app.apk", "/Kimyos.apk", "/UnderControl.apk", "/BedControl.apk", "/download", "/download/app.apk"):
            if not app.apk_bytes:
                self._send(404, "APK is not bundled with this build. Copy Kimyos.apk next to the app.\n", "text/plain; charset=utf-8")
                return
            self._send(200, app.apk_bytes, "application/vnd.android.package-archive", {
                "Content-Disposition": 'attachment; filename="Kimyos.apk"',
            })
            return

        if path == "/favicon.ico":
            self._send(204)
            return

        if path in ("/pair", "/pair/"):
            qs = parse_qs(parsed.query)
            pin = (qs.get("pin") or [""])[0].strip()
            expected = str(app.cfg.get("pin", ""))
            if pin and hmac.compare_digest(pin, expected):
                host = get_lan_ip()
                page = (PAIR_PAGE
                        .replace("__NAME__", html_lib.escape(app.pc_name or "this PC"))
                        .replace("__HOST__", html_lib.escape(host))
                        .replace("__PORT__", str(int(app.port)))
                        .replace("__PIN__", html_lib.escape(expected)))
                app.log("QR pairing page opened from %s" % (self.client_address[0] or "?"))
                self._send(200, page, "text/html; charset=utf-8")
            else:
                self._send(200, INSTALL_PAGE.replace("__URL__", app.phone_url()), "text/html; charset=utf-8")
            return

        if path == "/api/ping":
            self._json(200, {"ok": True, "app": APP_NAME, "version": VERSION, "name": app.pc_name, "port": app.port})
            return

        if path == "/api/state":
            if not self._require_auth():
                return
            self._json(200, app.get_state())
            return

        if path == "/api/screen":
            if not self._require_auth():
                return
            qs = parse_qs(parsed.query)
            try:
                w = int((qs.get("w") or ["1240"])[0])
            except Exception:
                w = 1240
            try:
                q = int((qs.get("q") or ["56"])[0])
            except Exception:
                q = 56
            try:
                jpg = app.screen_jpeg(w, q)
            except Exception as exc:
                app.log("Screen capture failed: %s" % exc)
                self._json(500, {"ok": False, "error": "capture_failed"})
                return
            self._send(200, jpg, "image/jpeg")
            return

        if path == "/api/clipboard":
            if not self._require_auth():
                return
            self._json(200, {"ok": True, "text": clipboard_get()})
            return

        if path == "/api/shares":
            if not self._require_auth():
                return
            self._json(200, {"ok": True, "shares": app.get_shares()})
            return

        if path.startswith("/api/share/"):
            if not self._require_auth():
                return
            self._serve_share(path[len("/api/share/"):].strip("/"))
            return

        if path == "/api/health":
            self._json(200, {"ok": True, "app": APP_NAME, "version": VERSION})
            return

        self._json(404, {"ok": False, "error": "not_found"})

    def _serve_share(self, sid):
        app = self.app
        item = app.get_share(sid)
        if not item:
            self._json(404, {"ok": False, "error": "file_not_available"})
            return
        try:
            f = open(item["path"], "rb")
            size = int(os.fstat(f.fileno()).st_size)
        except Exception:
            app.remove_share(sid)
            self._json(404, {"ok": False, "error": "file_not_available"})
            return
        completed = False
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            ascii_name = item["name"].encode("ascii", "replace").decode("ascii").replace('"', "'")
            self.send_header("Content-Disposition", 'attachment; filename="%s"; filename*=UTF-8\'\'%s' % (ascii_name, quote(item["name"])))
            self.send_header("Cache-Control", "no-store")
            for k, v in CORS_HEADERS.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                sent = 0
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    sent += len(chunk)
                try:
                    self.wfile.flush()
                except Exception:
                    pass
                if sent >= size:
                    completed = True
                    app.remove_share(sid)
                    app.log("Phone copied: %s (%s)" % (item["name"], _fmt_size(size)))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            try:
                f.close()
            except Exception:
                pass
            if not completed and self.command != "HEAD":
                pass

    def do_POST(self):
        try:
            self._handle_post()
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            try:
                self.app.log("POST error: %s" % exc)
            except Exception:
                pass
            try:
                self._json(500, {"ok": False, "error": "server_error"})
            except Exception:
                pass

    def _handle_post(self):
        app = self.app
        parsed = urlparse(self.path)
        path = parsed.path
        if path not in ("/api/input", "/api/clipboard", "/api/shares/done", "/api/local/share", "/api/local/show"):
            self._json(404, {"ok": False, "error": "not_found"})
            return
        if not self._require_auth():
            return
        try:
            data = self._read_json()
        except Exception as exc:
            self._json(400, {"ok": False, "error": "invalid_json"})
            return
        if path == "/api/input":
            try:
                res = app.handle_input(data)
            except Exception as exc:
                app.log("Input error (%s): %s" % (data.get("t"), exc))
                self._json(500, {"ok": False, "error": str(exc)})
                return
            self._json(200, res if isinstance(res, dict) else {"ok": True})
            return
        if path == "/api/clipboard":
            text = data.get("text", "")
            ok = clipboard_set(text)
            if ok:
                app.log("Clipboard updated from phone (%d chars)" % len(str(text)))
            self._json(200, {"ok": bool(ok)})
            return
        if path == "/api/shares/done":
            sid = str(data.get("id") or "")
            ok = app.remove_share(sid) if sid else False
            self._json(200, {"ok": bool(ok)})
            return
        if path == "/api/local/show":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                self._json(403, {"ok": False, "error": "local_only"})
                return
            app.show_event.set()
            app.log("Show window requested")
            self._json(200, {"ok": True})
            return
        if path == "/api/local/share":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                self._json(403, {"ok": False, "error": "local_only"})
                return
            paths = data.get("paths")
            if not isinstance(paths, list):
                self._json(400, {"ok": False, "error": "paths_required"})
                return
            added = app.offer_files(paths, source="send")
            self._json(200, {"ok": True, "added": len(added), "shares": app.get_shares()})
            return


# ---------------------------------------------------------------------------
# Desktop GUI (tkinter)
# ---------------------------------------------------------------------------
def run_gui(app, start_minimized=False):
    import tkinter as tk
    from tkinter import font as tkfont

    BG = "#000000"
    CARD = "#101113"
    CARD2 = "#0a0b0c"
    BORDER = "#26282d"
    TEXT = "#f5f5f3"
    MUTED = "#9a9ca2"
    ACCENT = "#f2a93b"
    CYAN = "#ffd27a"
    GOOD = "#f2a93b"
    WARN = "#ffc45c"

    dpi = 96
    try:
        dpi = int(user32.GetDpiForSystem())
    except Exception:
        pass
    scale = max(1.0, dpi / 96.0)

    def px(v):
        return int(round(v * scale))

    root = tk.Tk()
    root.title("Kimyos PC")
    root.configure(bg=BG)
    root.geometry("%dx%d" % (px(560), px(780)))
    root.minsize(px(500), px(680))
    try:
        root.tk.call("tk", "scaling", dpi / 72.0)
    except Exception:
        pass
    ico_path = resource_file(os.path.join("assets", "bedcontrol.ico"))
    try:
        if os.path.exists(ico_path):
            root.iconbitmap(default=ico_path)
    except Exception:
        pass

    # fonts (point sizes; tk scaling above applies)
    F_TITLE = ("Segoe UI", 19, "bold")
    F_SUB = ("Segoe UI", 9)
    F_CARD_LABEL = ("Segoe UI", 8, "bold")
    F_PIN = ("Consolas", 31, "bold")
    F_BODY = ("Segoe UI", 10)
    F_BODY_B = ("Segoe UI", 10, "bold")
    F_SMALL = ("Segoe UI", 8)
    F_MONO = ("Consolas", 11, "bold")
    F_BTN = ("Segoe UI", 9, "bold")
    F_LOG = ("Consolas", 8)

    def make_card(parent, pady_bottom=10):
        outer = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        outer.pack(fill="x", pady=(0, px(pady_bottom)))
        inner = tk.Frame(outer, bg=CARD)
        inner.pack(fill="x", padx=px(16), pady=px(12))
        return inner

    def flat_btn(parent, text, command, bg="#181a1d", fg=TEXT, padx=12, pady=5):
        b = tk.Button(parent, text=text, command=command, bg=bg, fg=fg, activebackground="#26292e",
                      activeforeground=fg, relief="flat", bd=0, font=F_BTN, padx=px(padx), pady=px(pady),
                      cursor="hand2", highlightthickness=0)
        return b

    outer = tk.Frame(root, bg=BG)
    outer.pack(fill="both", expand=True, padx=px(20), pady=(px(16), px(10)))

    # ---------- Header ----------
    header = tk.Frame(outer, bg=BG)
    header.pack(fill="x", pady=(0, px(14)))
    logo_img = None
    logo_path = resource_file(os.path.join("assets", "icon.png"))
    try:
        if os.path.exists(logo_path) and Image is not None:
            from PIL import ImageTk
            im = Image.open(logo_path).convert("RGBA").resize((px(58), px(58)), Image.LANCZOS)
            logo_img = ImageTk.PhotoImage(im)
            tk.Label(header, image=logo_img, bg=BG, bd=0).pack(side="left", padx=(0, px(12)))
    except Exception:
        logo_img = None
    htext = tk.Frame(header, bg=BG)
    htext.pack(side="left", fill="x", expand=True)
    tk.Label(htext, text="Kimyos PC", font=F_TITLE, fg=TEXT, bg=BG).pack(anchor="w")
    tk.Label(htext, text="Remote control for this PC  |  v%s" % VERSION, font=F_SUB, fg=MUTED, bg=BG).pack(anchor="w", pady=(px(1), 0))
    hstatus = tk.Frame(header, bg=BG)
    hstatus.pack(side="right", anchor="ne", pady=(px(6), 0))
    status_dot = tk.Canvas(hstatus, width=px(10), height=px(10), bg=BG, highlightthickness=0)
    status_dot.pack(side="left", padx=(0, px(5)))
    status_dot.create_oval(px(1), px(1), px(9), px(9), fill=GOOD, outline="")
    tk.Label(hstatus, text="Ready", font=("Segoe UI", 9, "bold"), fg=GOOD, bg=BG).pack(side="left")

    # ---------- Pairing code card ----------
    pin_card = make_card(outer)
    top_row = tk.Frame(pin_card, bg=CARD)
    top_row.pack(fill="x")
    tk.Label(top_row, text="PAIRING CODE", font=F_CARD_LABEL, fg=ACCENT, bg=CARD).pack(side="left")
    pin_var = tk.StringVar(value=" ".join([str(app.cfg["pin"])[:3], str(app.cfg["pin"])[3:]]))
    pin_label = tk.Label(pin_card, textvariable=pin_var, font=F_PIN, fg="#ffffff", bg=CARD)
    pin_label.pack(anchor="w", pady=(px(2), px(2)))

    def on_new_code():
        pin = app.regenerate_pin()
        pin_var.set(pin[:3] + " " + pin[3:])
        app.log("New pairing code generated")

    flat_btn(top_row, "New code", on_new_code, padx=10, pady=3).pack(side="right")
    tk.Label(pin_card, text="Enter this 6-digit code in the Kimyos app on your phone.", font=F_SMALL, fg=MUTED, bg=CARD).pack(anchor="w")

    # ---------- Phone / URL card ----------
    phone_card = make_card(outer)
    tk.Label(phone_card, text="PHONE APP", font=F_CARD_LABEL, fg=ACCENT, bg=CARD).pack(anchor="w")
    url_var = tk.StringVar(value=app.phone_url())
    url_row = tk.Frame(phone_card, bg=CARD)
    url_row.pack(fill="x", pady=(px(6), px(6)))
    url_entry = tk.Entry(url_row, textvariable=url_var, font=F_MONO, fg=CYAN, bg=CARD2, readonlybackground=CARD2,
                         relief="flat", bd=0, highlightthickness=0, insertbackground=CYAN)
    url_entry.pack(side="left", fill="x", expand=True, ipady=px(7), padx=(0, px(8)))

    copy_note = tk.Label(phone_card, text="", font=F_SMALL, fg=GOOD, bg=CARD)

    def on_copy():
        ok = clipboard_set(url_var.get())
        copy_note.config(text="Link copied" if ok else "Could not copy", fg=GOOD if ok else WARN)
        root.after(2200, lambda: copy_note.config(text=""))

    def on_qr():
        try:
            url = app.phone_url() + "/pair?pin=" + str(app.cfg.get("pin", ""))
            img = make_pairing_qr(url)
            if img is None:
                raise RuntimeError("qrcode package not bundled")
            from PIL import ImageTk
            win = tk.Toplevel(root)
            win.title("Kimyos QR pairing")
            win.configure(bg=BG)
            win.resizable(False, False)
            win.transient(root)
            tk.Label(win, text="Scan with your phone camera", font=F_BODY_B, fg=TEXT, bg=BG).pack(padx=px(22), pady=(px(16), px(8)))
            size = px(250)
            photo = ImageTk.PhotoImage(img.resize((size, size), getattr(Image, "NEAREST", 0)))
            lbl = tk.Label(win, image=photo, bg="#ffffff", bd=0)
            lbl.image = photo
            lbl.pack(padx=px(22))
            tk.Label(win, text="Opens a one-tap “Open Kimyos & Connect” page.\nCode: %s  ·  %s" % (app.cfg.get("pin", ""), app.phone_url()),
                     font=F_SMALL, fg=MUTED, bg=BG, justify="center").pack(padx=px(22), pady=(px(10), px(16)))
            win.update_idletasks()
            try:
                x = root.winfo_rootx() + max(0, (root.winfo_width() - win.winfo_width()) // 2)
                y = root.winfo_rooty() + px(70)
                win.geometry("+%d+%d" % (x, y))
            except Exception:
                pass
        except Exception as exc:
            copy_note.config(text="QR: %s" % exc, fg=WARN)
            root.after(2600, lambda: copy_note.config(text=""))

    flat_btn(url_row, "Copy link", on_copy, padx=11, pady=5).pack(side="right")
    flat_btn(url_row, "QR code", on_qr, padx=10, pady=5).pack(side="right", padx=(0, px(6)))
    tk.Label(phone_card, text="Open this address in your phone's browser to download Kimyos.apk, or install the APK on your phone.",
             font=F_SMALL, fg=MUTED, bg=CARD, justify="left", wraplength=px(470)).pack(anchor="w")

    act_row = tk.Frame(phone_card, bg=CARD)
    act_row.pack(fill="x", pady=(px(8), 0))

    def on_send_files():
        try:
            from tkinter import filedialog
            paths = filedialog.askopenfilenames(parent=root, title="Send files to phone")
        except Exception:
            paths = ()
        if paths:
            added = app.offer_files(list(paths), source="send")
            if added:
                copy_note.config(text="Ready on phone: %d file%s" % (len(added), "" if len(added) == 1 else "s"), fg=GOOD)
            else:
                copy_note.config(text="Already waiting on phone", fg=WARN)
            root.after(2600, lambda: copy_note.config(text=""))

    flat_btn(act_row, "Send files to phone", on_send_files, padx=11, pady=5).pack(side="left")
    tk.Label(act_row, text="or Ctrl+C files in Explorer", font=F_SMALL, fg=MUTED, bg=CARD).pack(side="right")

    phone_row = tk.Frame(phone_card, bg=CARD)
    phone_row.pack(fill="x", pady=(px(8), 0))
    phone_dot = tk.Canvas(phone_row, width=px(10), height=px(10), bg=CARD, highlightthickness=0)
    phone_dot.pack(side="left", padx=(0, px(6)))
    phone_dot_id = phone_dot.create_oval(px(1), px(1), px(9), px(9), fill="#2a2d33", outline="")
    phone_lbl = tk.Label(phone_row, text="Phone: waiting for connection", font=F_SMALL, fg=MUTED, bg=CARD)
    phone_lbl.pack(side="left")

    # ---------- Keep awake card ----------
    awake_card = make_card(outer)
    awake_var = tk.BooleanVar(value=bool(app.keep_awake_enabled))

    def on_awake_toggle():
        app.set_keep_awake(bool(awake_var.get()))
        # keep GUI log in sync
        root.after(100, update_tick)

    cb = tk.Checkbutton(awake_card, text="Keep PC reachable while the screen is off", variable=awake_var, command=on_awake_toggle,
                        font=F_BODY_B, fg=TEXT, bg=CARD, activebackground=CARD, activeforeground=TEXT,
                        selectcolor="#181a1d", highlightthickness=0, bd=0, anchor="w", cursor="hand2")
    cb.pack(anchor="w")
    tk.Label(awake_card, text="Stops Windows from sleeping while Kimyos PC is open. The display can still turn off - viewing or tapping on the phone wakes it again.",
             font=F_SMALL, fg=MUTED, bg=CARD, justify="left", wraplength=px(470)).pack(anchor="w", pady=(px(4), 0))

    # ---------- Firewall + APK row ----------
    util_row = tk.Frame(outer, bg=BG)
    util_row.pack(fill="x", pady=(0, px(10)))

    def on_firewall():
        script = (
            "$ErrorActionPreference='SilentlyContinue'\r\n"
            "Remove-NetFirewallRule -DisplayName 'Kimyos Server (TCP %d)'\r\n"
            "New-NetFirewallRule -DisplayName 'Kimyos Server (TCP %d)' -Direction Inbound -Protocol TCP -LocalPort %d -Action Allow -Profile Any -RemoteAddress LocalSubnet | Out-Null\r\n"
            "Remove-NetFirewallRule -DisplayName 'Kimyos Discovery (UDP %d)'\r\n"
            "New-NetFirewallRule -DisplayName 'Kimyos Discovery (UDP %d)' -Direction Inbound -Protocol UDP -LocalPort %d -Action Allow -Profile Any -RemoteAddress LocalSubnet | Out-Null\r\n"
            "Remove-NetFirewallRule -DisplayName 'BedControl Server (TCP %d)'\r\n"
            "Remove-NetFirewallRule -DisplayName 'BedControl Discovery (UDP %d)'\r\n"
        ) % (app.port, app.port, app.port, DISCOVERY_PORT, DISCOVERY_PORT, DISCOVERY_PORT, app.port, DISCOVERY_PORT)
        path = os.path.join(tempfile.gettempdir(), "kimyos_firewall.ps1")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(script)
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                 "Start-Process -FilePath powershell.exe -Verb RunAs -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File','%s')" % path],
                creationflags=CREATE_NO_WINDOW,
            )
            app.log("Firewall prompt opened - approve it to allow your phone")
        except Exception as exc:
            app.log("Could not open firewall prompt: %s" % exc)

    flat_btn(util_row, "Allow phone through Windows Firewall", on_firewall, padx=12, pady=6).pack(side="left")
    apk_state = "APK bundled - ready to install" if app.apk_bytes else "APK missing - place Kimyos.apk next to this app"
    tk.Label(util_row, text=apk_state, font=F_SMALL, fg=(GOOD if app.apk_bytes else WARN), bg=BG).pack(side="right")

    # ---------- Activity log ----------
    log_card = make_card(outer, pady_bottom=6)
    tk.Label(log_card, text="ACTIVITY", font=F_CARD_LABEL, fg=ACCENT, bg=CARD).pack(anchor="w", pady=(0, px(5)))
    log_text = tk.Text(log_card, height=6, bg=CARD2, fg="#b9babd", font=F_LOG, relief="flat", bd=0,
                       highlightthickness=0, wrap="word", state="disabled", padx=px(8), pady=px(6))
    log_text.pack(fill="x")

    footer_lbl = tk.Label(outer, text="Closing this window stops remote control. Minimize it to keep the PC reachable.",
                          font=F_SMALL, fg="#717479", bg=BG)
    footer_lbl.pack(pady=(px(2), 0))

    # ---------- event/tick loop ----------
    last_event_id = 0
    last_url = {"value": ""}

    def append_event(text):
        log_text.config(state="normal")
        log_text.insert("end", text + "\n")
        # keep the text widget small
        lines = int(log_text.index("end-1c").split(".")[0])
        if lines > 80:
            log_text.delete("1.0", "%d.0" % (lines - 80))
        log_text.see("end")
        log_text.config(state="disabled")

    def update_tick():
        nonlocal last_event_id
        try:
            if app.show_event.is_set():
                app.show_event.clear()
                show_window()
        except Exception:
            pass
        # events
        try:
            events, last_event_id = app.get_events_since(last_event_id)
            for _, line in events:
                append_event(line)
        except Exception:
            pass

        # URL (LAN IP can change)
        u = app.phone_url()
        if u != last_url["value"]:
            last_url["value"] = u
            url_var.set(u)

        # keep awake checkbox mirrors app state (e.g. sleep action flips it)
        try:
            if bool(awake_var.get()) != bool(app.keep_awake_enabled):
                awake_var.set(bool(app.keep_awake_enabled))
        except Exception:
            pass

        # phone status
        now = time.time()
        seen = now - app.last_phone_ts if app.last_phone_ts else 1e9
        if seen < 12:
            phone_dot.itemconfig(phone_dot_id, fill=GOOD)
            phone_lbl.config(text="Phone: connected - %s" % (app.last_phone_ip or ""), fg=GOOD)
        elif app.last_phone_ts:
            phone_dot.itemconfig(phone_dot_id, fill=WARN)
            mins = int(seen // 60)
            ago = ("%ds ago" % int(seen)) if seen < 120 else ("%dm ago" % max(1, mins))
            phone_lbl.config(text="Phone: idle (last seen %s)" % ago, fg=MUTED)
        else:
            phone_dot.itemconfig(phone_dot_id, fill="#2a2d33")
            phone_lbl.config(text="Phone: waiting for connection", fg=MUTED)

        # viewing indicator in status? keep simple
        root.after(400, update_tick)

    tray_icon = None
    tray_available = False

    def show_window():
        try:
            root.deiconify()
            root.state("normal")
            root.lift()
            root.focus_force()
        except Exception:
            pass

    def hide_to_tray():
        try:
            root.withdraw()
            app.log("Kimyos PC hidden in the system tray - remote control keeps running")
        except Exception:
            pass

    def quit_app():
        nonlocal tray_icon, tray_available
        try:
            if tray_icon is not None:
                tray_icon.stop()
        except Exception:
            pass
        tray_icon = None
        tray_available = False
        try:
            app.stop()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass

    def start_tray():
        nonlocal tray_icon, tray_available
        if pystray is None:
            return
        try:
            from PIL import Image as _TrayImage
            tray_img = _TrayImage.open(resource_file(os.path.join("assets", "icon.png"))).convert("RGBA")
            def _open(icon, item):
                root.after(0, show_window)
            def _send(icon, item):
                root.after(0, on_send_files)
            def _quit(icon, item):
                root.after(0, quit_app)
            menu = pystray.Menu(
                pystray.MenuItem("Open Kimyos PC", _open, default=True),
                pystray.MenuItem("Send files to phone", _send),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit Kimyos PC", _quit),
            )
            tray_icon = pystray.Icon("kimyos", tray_img, "Kimyos PC", menu)
            tray_icon.run_detached()
            tray_available = True
            footer_lbl.config(text="Closing this window hides it in the system tray - remote control keeps running. Right-click the tray icon to quit.")
        except Exception as exc:
            tray_icon = None
            tray_available = False
            try:
                app.log("Tray icon unavailable: %s" % exc)
            except Exception:
                pass

    def on_close():
        if tray_available and tray_icon is not None:
            hide_to_tray()
        else:
            quit_app()

    start_tray()
    root.protocol("WM_DELETE_WINDOW", on_close)
    update_tick()
    if start_minimized:
        try:
            if tray_available and tray_icon is not None:
                root.withdraw()
            else:
                root.iconify()
        except Exception:
            pass
    elif tray_available:
        try:
            app.log("System tray ready - closing the window keeps Kimyos running")
        except Exception:
            pass
    root.mainloop()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def _local_post(args, path, payload=None, timeout=4):
    data_dir = os.path.abspath(args.data_dir or DEFAULT_DATA_DIR)
    cfg = {}
    try:
        with open(os.path.join(data_dir, "config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f) or {}
    except Exception:
        cfg = {}
    port = int(args.port or cfg.get("port") or DEFAULT_PORT)
    pin = str(cfg.get("pin") or "")
    body = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), data=body,
        headers={"Content-Type": "application/json", "X-Pin": pin}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _send_files_to_running(args):
    """Send files chosen from Explorer/the SendTo shortcut to the running PC app."""
    data_dir = os.path.abspath(args.data_dir or DEFAULT_DATA_DIR)
    cfg = {}
    try:
        with open(os.path.join(data_dir, "config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f) or {}
    except Exception:
        cfg = {}
    port = int(args.port or cfg.get("port") or DEFAULT_PORT)
    pin = str(cfg.get("pin") or "")
    body = json.dumps({"paths": list(args.send_files or [])}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:%d/api/local/share" % port, data=body,
        headers={"Content-Type": "application/json", "X-Pin": pin}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            res = json.loads(resp.read().decode("utf-8") or "{}")
            return 0 if res.get("ok") else 1
    except Exception as exc:
        msg = "Kimyos PC is not running, or could not receive the file.\n\n%s" % exc
        if args.headless:
            print(msg, file=sys.stderr)
        else:
            try:
                ctypes.windll.user32.MessageBoxW(0, msg, "Kimyos PC", 0x30)
            except Exception:
                print(msg, file=sys.stderr)
        return 1


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(description="Kimyos PC server")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default 47800)")
    parser.add_argument("--data-dir", default=None, help="Directory for config.json")
    parser.add_argument("--headless", action="store_true", help="Run without the desktop window")
    parser.add_argument("--minimized", action="store_true", help="Start the desktop window minimized")
    parser.add_argument("--send-files", nargs="+", default=None, help="Offer files to the phone via the running app")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    args = parser.parse_args(argv)

    if args.version:
        print("Kimyos PC %s" % VERSION)
        return 0
    if args.send_files:
        return _send_files_to_running(args)
    if _PIL_ERR is not None:
        msg = "Pillow is required (pip install -r requirements.txt): %s" % _PIL_ERR
        if args.headless:
            print(msg, file=sys.stderr)
        else:
            try:
                ctypes.windll.user32.MessageBoxW(0, msg, "Kimyos PC", 0x10)
            except Exception:
                print(msg, file=sys.stderr)
        return 1

    show_mutex = None
    if not args.headless:
        try:
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.GetLastError.restype = wintypes.DWORD
            show_mutex = kernel32.CreateMutexW(None, False, "Local\\KimyosServer")
            if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                asked = _local_post(args, "/api/local/show")
                if not asked and not args.minimized:
                    try:
                        ctypes.windll.user32.MessageBoxW(0, "Kimyos PC is already running — look for the Kimyos icon in the Windows system tray.", "Kimyos PC", 0x40)
                    except Exception:
                        pass
                return 0
        except Exception:
            show_mutex = None

    app = BedControlApp(port=args.port, data_dir=args.data_dir, headless=args.headless)
    try:
        app.start()
    except OSError as exc:
        msg = "Could not start on port %d: %s" % (args.port or DEFAULT_PORT, exc)
        if args.headless:
            print(msg, file=sys.stderr)
        else:
            try:
                ctypes.windll.user32.MessageBoxW(0, msg + "\n\nIs Kimyos PC already running?", "Kimyos PC", 0x10)
            except Exception:
                print(msg, file=sys.stderr)
        return 2

    if args.headless:
        print("Kimyos PC %s" % VERSION)
        print("Pairing code: %s" % app.cfg["pin"])
        print("Phone link  : %s" % app.phone_url())
        print("APK bundled : %s" % ("yes" if app.apk_bytes else "no"))
        print("Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            app.stop()
        return 0

    try:
        run_gui(app, start_minimized=bool(args.minimized))
    finally:
        try:
            app.stop()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
