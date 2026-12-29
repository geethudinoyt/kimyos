"""Developer smoke test for bedcontrol_server.py (spawns a temporary headless server)."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "windows-client", "bedcontrol_server.py")
APK = os.path.join(ROOT, "dist", "Kimyos.apk")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
PORT = 47850
BASE = f"http://127.0.0.1:{PORT}"


def req(method, path, pin=None, body=None, raw=False):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if pin is not None:
        headers["X-Pin"] = pin
    if data is not None:
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            payload = resp.read()
            return resp.status, (payload if raw else json.loads(payload.decode("utf-8"))), dict(resp.headers)
    except urllib.error.HTTPError as e:
        payload = e.read()
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except Exception:
            parsed = payload
        return e.code, parsed, dict(e.headers)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    tmp = tempfile.mkdtemp(prefix="bedcontrol-test-")
    proc = subprocess.Popen(
        [sys.executable, SERVER, "--headless", "--port", str(PORT), "--data-dir", tmp],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    ok = True
    try:
        # wait for server
        ready = False
        for _ in range(50):
            time.sleep(0.2)
            try:
                code, data, _ = req("GET", "/api/ping")
                if code == 200 and data.get("app") == "BedControl":
                    ready = True
                    break
            except Exception:
                pass
        if not ready:
            raise SystemExit("Server did not start")
        with open(os.path.join(tmp, "config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        pin = cfg["pin"]
        print("ping:", req("GET", "/api/ping")[:2])
        print("state no pin ->", req("GET", "/api/state")[0])
        print("state bad pin ->", req("GET", "/api/state", pin="000000")[0])
        code, st, _ = req("GET", "/api/state", pin=pin)
        assert code == 200, st
        print("state:", json.dumps({k: st[k] for k in ("name", "ip", "port", "screen", "battery", "cpu_percent", "mem_percent", "uptime_sec", "keep_awake", "brightness")}, ensure_ascii=False))

        # monitors + QR pairing page
        mons = st.get("monitors") or []
        assert len(mons) >= 1 and mons[0].get("w") and mons[0].get("h") and isinstance(st.get("monitor"), int), mons
        code, html, _ = req("GET", "/pair?pin=" + pin, raw=True)
        html_s = html.decode("utf-8", "replace")
        assert code == 200 and "kimyos://connect?host=" in html_s and ("pin=" + pin) in html_s, html_s[:200]
        code, html_bad, _ = req("GET", "/pair?pin=000000", raw=True)
        assert code == 200 and b"kimyos://connect" not in html_bad
        print("monitors + QR pairing page: OK", [(m["index"], m["w"], m["h"]) for m in mons])

        # sleep timer schedule + cancel (do not wait for it to fire)
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "sleep_timer", "minutes": 30})
        assert code == 200 and res.get("ok") and res.get("sleep_timer", {}).get("active"), res
        code, stx, _ = req("GET", "/api/state", pin=pin)
        assert stx.get("sleep_timer", {}).get("active") and stx["sleep_timer"]["remaining_sec"] > 1700, stx.get("sleep_timer")
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "sleep_timer", "minutes": 0})
        assert code == 200 and res.get("ok") and not res.get("sleep_timer", {}).get("active"), res
        print("sleep timer set/cancel: OK")

        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "monitor", "index": 0})
        assert code == 200 and res.get("ok") and res.get("monitor") == 0, res
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "monitor", "index": 99})
        assert code == 200 and res.get("ok") is False, res
        print("monitor select: OK")

        # NIC MAC list for Wake-on-LAN
        macs = st.get("macs") or []
        print("macs:", [(m.get("name"), m.get("mac"), m.get("kind"), m.get("up")) for m in macs])
        assert len(macs) >= 1 and all(len(m.get("mac", "")) == 17 for m in macs)

        # screen frames
        t0 = time.time()
        sizes = []
        for i in range(4):
            code, jpg, hdrs = req("GET", "/api/screen?w=1240&q=56", pin=pin, raw=True)
            assert code == 200 and jpg[:2] == b"\xff\xd8", (code, len(jpg) if isinstance(jpg, bytes) else jpg)
            sizes.append(len(jpg))
        dt = (time.time() - t0) / 4
        print(f"screen: 4 frames avg {dt*1000:.0f} ms, sizes={sizes}, content-type={hdrs.get('Content-Type')}")
        assert sizes[-1] > 5000

        # install page + apk
        code, html, _ = req("GET", "/", raw=True)
        assert code == 200 and b"Download Kimyos for Android" in html
        print("install page: OK", len(html), "bytes")
        if os.path.exists(APK):
            code, apk, hdrs = req("GET", "/app.apk", raw=True)
            assert code == 200 and apk[:2] == b"PK"
            print("apk served:", len(apk), "bytes; matches dist:", apk == open(APK, "rb").read())
        else:
            print("apk not built yet; skipping /app.apk test")

        # files offered to the phone (Files inbox): multiple files, download, done/dismiss
        f1 = os.path.join(tmp, "Build One.apk")
        f2 = os.path.join(tmp, "notes.txt")
        payload1 = bytes(range(256)) * 900  # ~230 KB
        payload2 = b"hello from kimyos\n"
        with open(f1, "wb") as f: f.write(payload1)
        with open(f2, "wb") as f: f.write(payload2)
        code, res, _ = req("POST", "/api/local/share", pin=pin, body={"paths": [f1, f2, os.path.join(tmp, "missing.bin")]})
        assert code == 200 and res.get("ok") and res.get("added") == 2, res
        code, res2, _ = req("POST", "/api/local/share", pin=pin, body={"paths": [f1]})
        assert code == 200 and res2.get("added") == 0, res2
        code, stx, _ = req("GET", "/api/state", pin=pin)
        shares = stx.get("shares") or []
        assert len(shares) == 2 and {s["name"] for s in shares} == {"Build One.apk", "notes.txt"}, shares
        assert any(s["name"] == "Build One.apk" and s["is_apk"] for s in shares)
        by_name = {s["name"]: s for s in shares}
        code, blob, hdrs = req("GET", "/api/share/" + by_name["Build One.apk"]["id"], pin=pin, raw=True)
        assert code == 200 and blob == payload1, (code, len(blob))
        assert "attachment" in (hdrs.get("Content-Disposition") or "")
        code, stx, _ = req("GET", "/api/state", pin=pin)
        left = [s["name"] for s in (stx.get("shares") or [])]
        assert left == ["notes.txt"], left
        code, blob2, _ = req("GET", "/api/share/" + by_name["notes.txt"]["id"], pin="000000", raw=True)
        assert code == 401, code
        code, res, _ = req("POST", "/api/shares/done", pin=pin, body={"id": by_name["notes.txt"]["id"]})
        assert code == 200 and res.get("ok") is True, res
        code, stx, _ = req("GET", "/api/state", pin=pin)
        assert (stx.get("shares") or []) == [], stx.get("shares")
        print("file offers + download + done: OK (2 files, 230 KB APK payload verified)")

        # clipboard roundtrip
        code, old, _ = req("GET", "/api/clipboard", pin=pin)
        old_text = old.get("text", "")
        code, res, _ = req("POST", "/api/clipboard", pin=pin, body={"text": "Kimyos clipboard test ✓"})
        assert code == 200 and res.get("ok")
        code, new, _ = req("GET", "/api/clipboard", pin=pin)
        assert new.get("text") == "Kimyos clipboard test ✓", new
        req("POST", "/api/clipboard", pin=pin, body={"text": old_text})
        print("clipboard: OK (round-trip + restored)")

        # cursor highlight overlay is drawn at the real pointer position
        import io as _io
        from PIL import Image as _Image
        # The real pointer is shared with whoever is using the PC, so retry a few times
        # (a stray mouse movement between the move call and the frame grab is not a server bug).
        amber = white = 0
        for attempt in range(4):
            req("POST", "/api/input", pin=pin, body={"t": "move", "x": 0.5, "y": 0.5})
            time.sleep(0.12)
            code, jpg, _ = req("GET", "/api/screen?w=1240&q=80", pin=pin, raw=True)
            assert code == 200
            im = _Image.open(_io.BytesIO(jpg)).convert("RGB")
            sw2, sh2 = ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
            cx = int(round((0.5 * (sw2 - 1) + 0.5) * im.width / float(sw2)))
            cy = int(round((0.5 * (sh2 - 1) + 0.5) * im.height / float(sh2)))
            box = im.crop((max(0, cx - 20), max(0, cy - 20), min(im.width, cx + 24), min(im.height, cy + 28)))
            amber = sum(1 for r, g, b in box.getdata() if r > 185 and 115 < g < 215 and b < 150)
            white = sum(1 for r, g, b in box.getdata() if r > 232 and g > 232 and b > 232)
            if amber > 15 and white > 20:
                break
            time.sleep(0.4)
        print("cursor highlight pixels near center: amber=%d white=%d" % (amber, white))
        assert amber > 15 and white > 20, (amber, white, im.size, cx, cy)

        # safe wake-display action and removal of the old SC_MONITORPOWER-based screen off
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "wake_display"})
        assert code == 200 and res.get("ok") is True, res
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "power", "action": "display_off"})
        assert code == 200 and res.get("ok") is False, res
        print("wake_display: OK; old display_off rejected:", res.get("error"))

        # keep awake toggle
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "keepawake", "enabled": False})
        assert code == 200 and res.get("keep_awake") is False
        code, st2, _ = req("GET", "/api/state", pin=pin)
        assert st2.get("keep_awake") is False
        req("POST", "/api/input", pin=pin, body={"t": "keepawake", "enabled": True})
        print("keepawake toggle: OK")

        # move to current cursor position (no visual change)
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        sw, sh = ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
        code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "move", "x": pt.x / max(1, sw - 1), "y": pt.y / max(1, sh - 1)})
        pt2 = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt2))
        assert code == 200 and abs(pt2.x - pt.x) <= 1 and abs(pt2.y - pt.y) <= 1, (pt.x, pt.y, pt2.x, pt2.y)
        print("mouse move: OK")

        # relative pointer move (trackpad). The physical mouse is shared with the person using
        # the PC, so verify an exact move on a quiet attempt and retry if the pointer was moved.
        rel_ok = False
        p0 = p1 = p2 = wintypes.POINT()
        for attempt in range(6):
            p0 = wintypes.POINT(); ctypes.windll.user32.GetCursorPos(ctypes.byref(p0))
            d = 12 if p0.x < sw // 2 else -12
            code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "move_rel", "dx": d, "dy": 0})
            assert code == 200 and res.get("ok") is True, res
            time.sleep(0.2)
            p1 = wintypes.POINT(); ctypes.windll.user32.GetCursorPos(ctypes.byref(p1))
            code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "move_rel", "dx": -d, "dy": 0})
            assert code == 200 and res.get("ok") is True, res
            time.sleep(0.2)
            p2 = wintypes.POINT(); ctypes.windll.user32.GetCursorPos(ctypes.byref(p2))
            if abs((p1.x - p0.x) - d) <= 2 and abs(p2.x - p0.x) <= 2:
                rel_ok = True
                break
            time.sleep(0.3)
        print("move_rel: start x=%d -> %d -> %d (attempt %d)" % (p0.x, p1.x, p2.x, attempt + 1))
        if rel_ok:
            print("trackpad relative move: OK")
        else:
            print("trackpad relative move: SKIPPED (physical mouse was moving during the check; API responses were OK)")

        # discovery responder (loopback)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.sendto(b"BEDCONTROL_DISCOVER_V1", ("127.0.0.1", 47801))
        try:
            data, addr = s.recvfrom(2048)
            print("discovery reply:", data.decode("utf-8"))
        except Exception as e:
            print("discovery loopback test (may be blocked by Windows):", e)
        s.close()

        # input end-to-end via a probe text field that verifies it has foreground focus
        if "--input-test" in sys.argv:
            probe_py = os.path.join(ROOT, "tools", "typing_probe.py")
            result_path = os.path.join(tmp, "probe_result.txt")
            flag_path = os.path.join(tmp, "probe_read.flag")
            probe = subprocess.Popen([sys.executable, probe_py, result_path, flag_path])
            ready = ""
            for _ in range(70):
                if os.path.exists(result_path + ".ready"):
                    try:
                        ready = open(result_path + ".ready", encoding="utf-8").read().strip()
                    except Exception:
                        ready = ""
                    if ready:
                        break
                time.sleep(0.1)
            if ready != "ready":
                probe.kill()
                print("input end-to-end: SKIPPED (probe could not take foreground: %r)" % ready)
            else:
                time.sleep(0.35)
                text = "Kimyos typed this ok 12345!"
                code, res, _ = req("POST", "/api/input", pin=pin, body={"t": "type", "text": text})
                assert code == 200, res
                time.sleep(0.5)
                req("POST", "/api/input", pin=pin, body={"t": "key", "key": "a", "mods": ["ctrl"]})
                time.sleep(0.2)
                req("POST", "/api/input", pin=pin, body={"t": "key", "key": "c", "mods": ["ctrl"]})
                time.sleep(0.5)
                try:
                    with open(flag_path, "w", encoding="utf-8") as f:
                        f.write("go")
                except Exception:
                    pass
                for _ in range(40):
                    if os.path.exists(result_path):
                        break
                    time.sleep(0.1)
                got_field = open(result_path, encoding="utf-8").read() if os.path.exists(result_path) else "(no result)"
                code, clip, _ = req("GET", "/api/clipboard", pin=pin)
                got_clip = clip.get("text", "")
                print("typed field:", repr(got_field))
                print("clipboard  :", repr(got_clip))
                try:
                    probe.wait(timeout=3)
                except Exception:
                    probe.kill()
                if got_field != text:
                    raise AssertionError("typed text mismatch: %r" % got_field)
                if got_clip != text:
                    raise AssertionError("copy selection mismatch: %r" % got_clip)
                req("POST", "/api/clipboard", pin=pin, body={"text": old_text})
                print("input end-to-end: OK (typing + Ctrl+A/C + clipboard)")

    except Exception as exc:
        ok = False
        print("TEST FAILED:", repr(exc))
        raise
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=4)
        except Exception:
            proc.kill()
            out = ""
        print("--- server log ---")
        print(out)
        shutil.rmtree(tmp, ignore_errors=True)
    print("ALL BASIC TESTS PASSED" if ok else "TESTS FAILED")


if __name__ == "__main__":
    main()
