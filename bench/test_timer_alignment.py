#!/usr/bin/env python3
"""Idle wakeups with 10 hidden tabs that each run a 50 ms setInterval at a random phase.
Throttled timers must be aligned so hidden tabs wake together: wakeups/s stays low."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd
from bench import idle_wakeups

SHELL = Path(os.environ.get("FERROUS_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7024 + int(os.environ.get("FERROUS_PORT_OFFSET", 0))
PAGE = (b"<!doctype html><script>setTimeout(() => setInterval(() => { window.n = (window.n || 0) + 1 }, 50),"
        b" Math.random() * 1000)</script>")
TABS = 10
LIMIT = 40  # wakeups/s; unaligned this is ~TABS per second plus baseline


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="align-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--unload-tabs-after=0",
                          "--tab-memory-budget-mb=0", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        for i in range(TABS):
            if i:
                d.new_tab()
            d.get(f"http://127.0.0.1:{srv.server_port}/{i}")
        d.new_tab()
        d.get("about:blank")
        time.sleep(5)
        w0 = idle_wakeups([p.pid])
        time.sleep(20)
        rate = (idle_wakeups([p.pid]) - w0) / 20
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"idle wakeups with {TABS} hidden timer tabs: {rate:.1f}/s (limit {LIMIT})")
    print("PASS" if rate < LIMIT else "FAIL")
    sys.exit(0 if rate < LIMIT else 1)


if __name__ == "__main__":
    main()
