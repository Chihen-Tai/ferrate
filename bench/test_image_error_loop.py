#!/usr/bin/env python3
"""E2E: an <img> error handler that points src at another broken image (stackoverflow.com's
avatar fallback when it is rate-limited with 429s) must not freeze the page: events for cached
failures are fired from tasks, so other tasks still run, and once the hidden tab is frozen it
stops costing CPU."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil
import wd
from tabs import cpu_seconds

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7027 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
PAGE = (b"<!doctype html><img id=i src=/broken-a.png>"
        b"<script>i.onerror = () => { i.src = '/broken-b.png'; };"
        b"setInterval(() => fetch('/ping'), 200);</script>")
PINGS = []


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ping":
            PINGS.append(time.time())
        page = self.path == "/"
        self.send_response(200 if page else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE if page else b"not found")

    def log_message(self, *a):
        pass


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="imgloop-")
    url = f"http://127.0.0.1:{srv.server_port}/"
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--unload-tabs-after=0",
                          "--pref", "dom_hidden_freeze_delay_ms=5000", url],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    ok = True
    try:
        time.sleep(6)
        recent = [t for t in PINGS if t > time.time() - 3]
        # The page's other tasks (its 200 ms interval) must keep running beside the loop.
        print(f"pings in the last 3 s while the error loop runs: {len(recent)}")
        ok &= len(recent) >= 5
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}", timeout=30)
        d.new_tab()
        d.get("about:blank")
        time.sleep(10)  # hidden, frozen after 5 s
        c0 = cpu_seconds(proc)
        time.sleep(5)
        cpu = (cpu_seconds(proc) - c0) / 5 * 100
        print(f"CPU with the looping tab hidden and frozen: {cpu:.1f}%")
        ok &= cpu < 20
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
