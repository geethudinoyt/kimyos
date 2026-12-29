"""Focused text field used by test_server.py to verify remote typing safely.

Forces this window to the foreground (AttachThreadInput trick) and refuses to
report ready unless it is actually the foreground window, so the test never
types into whatever app the user has open.
"""
import ctypes
import os
import sys
import time
import tkinter as tk

result_path = sys.argv[1]
flag_path = sys.argv[2]

u = ctypes.windll.user32
k = ctypes.windll.kernel32

root = tk.Tk()
root.title("BedControl Input Probe")
root.attributes("-topmost", True)
root.geometry("620x110+260+170")
entry = tk.Entry(root, font=("Segoe UI", 15))
entry.pack(fill="x", padx=16, pady=22)
entry.focus_force()
root.update()
root.update_idletasks()
time.sleep(0.2)
root.update()

hwnd = u.GetParent(root.winfo_id())
orig = u.GetForegroundWindow()
fg_tid = u.GetWindowThreadProcessId(orig, None)
cur_tid = k.GetCurrentThreadId()
u.AttachThreadInput(cur_tid, fg_tid, True)
u.ShowWindow(hwnd, 5)
u.BringWindowToTop(hwnd)
u.SetForegroundWindow(hwnd)
u.SetFocus(hwnd)
u.SetActiveWindow(hwnd)
u.AttachThreadInput(cur_tid, fg_tid, False)
root.update()
time.sleep(0.25)
root.update()
has_fg = (u.GetForegroundWindow() == hwnd)

with open(result_path + ".ready", "w", encoding="utf-8") as f:
    f.write("ready" if has_fg else "noforeground")


def restore_and_close(write_result=True):
    if write_result:
        try:
            with open(result_path, "w", encoding="utf-8") as f:
                f.write(entry.get())
        except Exception:
            pass
    try:
        u.AttachThreadInput(cur_tid, fg_tid, True)
        u.SetForegroundWindow(orig)
        u.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


def poll():
    if os.path.exists(flag_path):
        restore_and_close(True)
        return
    root.after(100, poll)


root.after(100, poll)
root.after(9000, lambda: restore_and_close(False))
root.mainloop()
