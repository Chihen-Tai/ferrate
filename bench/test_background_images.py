#!/usr/bin/env python3
"""E2E: many CSS background images loading at once must all paint (ADR-0023 "Servo gaps": about 8
of 40 `::before` backgrounds painted, a different few after each relayout). A local server serves
N distinct solid-colour PNGs; the page has one `div::before` per image. Every cell is checked in a
WebDriver screenshot after load and again after a forced relayout."""
import io, os, http.server, shutil, struct, subprocess, sys, tempfile, threading, time, zlib
from pathlib import Path
from PIL import Image
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7031 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
N = int(os.environ.get("BG_IMAGES", 48))
COLORS = [((i * 53) % 256, (i * 97 + 80) % 256, (i * 151 + 160) % 256) for i in range(N)]


def png(rgb, size=16):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    raw = b"".join(b"\0" + bytes(rgb) * size for _ in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PNGS = [png(c) for c in COLORS]
CSS = "".join(f".c{i}::before{{content:'';display:block;width:16px;height:16px;background-image:url(i{i}.png)}}\n"
              for i in range(N))
PAGE = (f"<!doctype html><style>body{{margin:8px;background:#fff}} #g{{display:flex;flex-wrap:wrap;width:400px}}"
        f" #g div{{margin:4px}} body.r #g{{width:360px;padding-left:12px}}\n{CSS}</style>"
        f"<div id=g>{''.join(f'<div class=c{i}></div>' for i in range(N))}</div>").encode()


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        p = self.path.lstrip("/")
        if p.startswith("i") and p.endswith(".png"):
            time.sleep(0.02)  # let the loads overlap
            body, ctype = PNGS[int(p[1:-4])], "image/png"
        else:
            body, ctype = PAGE, "text/html"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


RECTS = ("return [...document.querySelectorAll('#g div')].map(d => {const r = d.getBoundingClientRect();"
         " return [r.left + 8, r.top + 8];}).concat([[innerWidth, 0]]);")


def painted(d):
    pts = d.js(RECTS)
    vw = pts.pop()[0]
    img = Image.open(io.BytesIO(d.screenshot_png())).convert("RGB")
    s = img.width / vw
    return [i for i, (x, y) in enumerate(pts)
            if max(abs(a - b) for a, b in zip(img.getpixel((int(x * s), int(y * s))), COLORS[i])) <= 8]


def wait_painted(d, label, timeout=15):
    deadline = time.time() + timeout
    while True:
        ok = painted(d)
        if len(ok) == N or time.time() > deadline:
            print(f"{label}: {len(ok)}/{N} painted" + ("" if len(ok) == N else f", missing {sorted(set(range(N)) - set(ok))}"))
            return len(ok) == N
        time.sleep(0.5)


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="bgimg-")
    url = f"http://127.0.0.1:{srv.server_port}/"
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=open(os.environ.get("BG_LOG", os.devnull), "w"))
    ok = True
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}", timeout=30)
        d.get(url)
        ok &= wait_painted(d, "after load")
        for k in range(3):
            d.js("document.body.classList.toggle('r'); document.body.offsetWidth;")
            ok &= wait_painted(d, f"after relayout {k + 1}", timeout=5)
        d.get(url + "?again")
        ok &= wait_painted(d, "after reload (cached)")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
