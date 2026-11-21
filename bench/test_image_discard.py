#!/usr/bin/env python3
"""E2E: decoded images of a tab hidden longer than image_discard_hidden_after_ms are dropped
(the footprint outside GPU memory, which WebRender's texture cache frees on its own, falls by most
of their decoded size) and come back when the tab is shown again:
the pixels render, img.complete/naturalWidth and the layout are unchanged."""
import io, os, re, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
from PIL import Image
import wd
from bench import footprint_mb

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7021 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
N, SIZE, DISCARD_AFTER_MS = 40, 2000, 3000
COLORS = [((i * 53) % 256, (i * 97 + 40) % 256, (i * 29 + 200) % 256) for i in range(N)]
DECODED_MB = N * SIZE * SIZE * 4 / 2**20


def png(color):
    out = io.BytesIO()
    Image.new("RGB", (SIZE, SIZE), color).save(out, "PNG")
    return out.getvalue()


IMAGES = {f"/{i}.png": png(c) for i, c in enumerate(COLORS)}
PAGE = ("<!doctype html><style>body{margin:0}img{width:80px;height:80px;display:block;float:left}</style>"
        + "".join(f'<img src="/{i}.png">' for i in range(N))).encode()
STATE = ("return [...document.images].map(i => {const r = i.getBoundingClientRect(); "
         "return [i.complete, i.naturalWidth, r.x, r.y, r.width, r.height]})")


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body, kind = (IMAGES[self.path], "image/png") if self.path in IMAGES else (PAGE, "text/html")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def graphics_mb(pid):
    """Dirty GPU memory (IOAccelerator/IOSurface categories) in the macOS footprint."""
    try:
        out = subprocess.run(["footprint", "-p", str(pid)], capture_output=True, text=True, timeout=20).stdout
    except subprocess.TimeoutExpired:
        return None  # the footprint tool needs a task port; it can wedge until reboot
    units = {"B": 2**-20, "KB": 2**-10, "MB": 1, "GB": 1024}
    return sum(float(m[1]) * units[m[2]] for m in
               re.finditer(r"^\s*([\d.]+) (B|KB|MB|GB) .*(IOAccelerator|IOSurface|graphics)", out, re.M))


def wrong_pixels(d, state):
    shot = Image.open(io.BytesIO(d.screenshot_png())).convert("RGB")
    scale = shot.width / d.js("return window.innerWidth")
    wrong = 0
    for color, (_, _, x, y, w, h) in zip(COLORS, state):
        px = shot.getpixel((int((x + w / 2) * scale), int((y + h / 2) * scale)))
        wrong += any(abs(a - b) > 8 for a, b in zip(px, color))
    return wrong


def main():
    http.server.ThreadingHTTPServer.request_queue_size = 128  # 40 parallel image requests
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="imgdiscard-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}",
                          "--pref", f"image_discard_hidden_after_ms={DISCARD_AFTER_MS}",
                          "--tab-memory-budget-mb=0", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        tab, *extra = d.handles()
        for handle in extra:  # A stray startup window would keep the new tab from hiding ours.
            d.switch(handle)
            d.cmd("DELETE", "/window")
        d.switch(tab)
        d.get(f"http://127.0.0.1:{srv.server_port}/")
        deadline = time.time() + 30
        while not all(s[0] for s in d.js(STATE)) and time.time() < deadline:
            time.sleep(0.5)
        before_state = d.js(STATE)
        wrong_before = wrong_pixels(d, before_state)
        time.sleep(3)
        shown, shown_gpu = footprint_mb([p.pid]), graphics_mb(p.pid)
        d.new_tab()
        d.get("about:blank")
        handles = len(d.handles())
        time.sleep(DISCARD_AFTER_MS / 1000 + 15)
        hidden, hidden_gpu = footprint_mb([p.pid]), graphics_mb(p.pid)
        d.switch(tab)
        t0 = time.time()
        wrong_after = N
        while wrong_after and time.time() - t0 < 15:
            wrong_after = wrong_pixels(d, before_state)
        restore_s = time.time() - t0
        after_state = d.js(STATE)
        after_page = d.js("return [location.href, document.hidden]")
        time.sleep(3)
        reshown = footprint_mb([p.pid])
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    measurable = shown_gpu is not None and hidden_gpu is not None
    shown_gpu, hidden_gpu = shown_gpu or 0, hidden_gpu or 0
    dropped = (shown - shown_gpu) - (hidden - hidden_gpu)
    print(f"decoded {DECODED_MB:.0f} MB; footprint shown {shown:.0f} -> hidden {hidden:.0f} "
          f"(non-graphics {-dropped:+.0f}) -> reshown {reshown:.0f} MB; graphics {shown_gpu:.0f} -> {hidden_gpu:.0f} MB; "
          f"images rendered again in {restore_s:.1f} s")
    checks = {
        "second tab opened in the same window (2 handles)": handles == 2,
        "images rendered before hiding": wrong_before == 0,
    }
    if measurable:
        checks[f"non-graphics footprint dropped by most of the decoded bytes (>{DECODED_MB * 0.6:.0f} MB)"] = \
            dropped > DECODED_MB * 0.6
    else:
        print("SKIP non-graphics footprint check: `footprint` tool unavailable")
    checks |= {
        f"images rendered after showing ({N - wrong_after}/{N})": wrong_after == 0,
        "images rendered again within 2 s": restore_s < 2,
        "complete/naturalWidth/layout unchanged": after_state == before_state
        and all(s[0] and s[1] == SIZE for s in after_state),
    }
    if not all(checks.values()):
        print("shown page:", after_page, "first images:", after_state[:2])
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
