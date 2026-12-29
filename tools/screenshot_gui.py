"""Spawn the Kimyos PC GUI in a temp profile, bring it forward, screenshot it, then close."""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time

from PIL import ImageGrab

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "windows-client", "bedcontrol_server.py")
OUT = os.path.join(ROOT, "docs", "gui-window.png")
PORT = 47855

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def force_foreground(hwnd):
    orig = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(orig, None)
    cur_tid = kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(cur_tid, fg_tid, True)
    user32.ShowWindow(hwnd, 9)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.SetActiveWindow(hwnd)
    user32.AttachThreadInput(cur_tid, fg_tid, False)
    return orig


def main():
    tmp = tempfile.mkdtemp(prefix="bedcontrol-gui-")
    env = os.environ.copy()
    proc = subprocess.Popen([sys.executable, SERVER, "--port", str(PORT), "--data-dir", tmp], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    try:
        hwnd = 0
        for _ in range(60):
            time.sleep(0.25)
            hwnd = user32.FindWindowW(None, "Kimyos PC")
            if hwnd:
                break
        if not hwnd:
            print("window not found")
            return
        time.sleep(2.0)
        orig = force_foreground(hwnd)
        time.sleep(0.8)
        rect = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        # capture full screen crop around the window
        img = ImageGrab.grab()
        pad = 12
        box = (max(0, rect.left - pad), max(0, rect.top - pad), min(img.width, rect.right + pad), min(img.height, rect.bottom + pad))
        img.crop(box).save(OUT)
        print("window rect:", rect.left, rect.top, rect.right, rect.bottom, "saved", OUT)
        try:
            user32.AttachThreadInput(kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(orig, None), True)
            user32.SetForegroundWindow(orig)
            user32.AttachThreadInput(kernel32.GetCurrentThreadId(), user32.GetWindowThreadProcessId(orig, None), False)
        except Exception:
            pass
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=3)
        except Exception:
            proc.kill()
            out = b""
        text = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out)
        if text.strip():
            print("server output:\n", text[-2000:])
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
