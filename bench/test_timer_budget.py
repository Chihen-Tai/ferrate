#!/usr/bin/env python3
"""Budget throttling (Gecko's TimeoutManager): a hidden tab whose timer burns 50 ms per tick
must be slowed below the 1 s throttled rate, while a cheap hidden timer keeps ticking every
second, and both run at full speed again once shown."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7026 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
PAGE = ("<!doctype html><script>window.n = 0; const burn = location.pathname == '/heavy';"
        "setInterval(() => { n++; if (burn) { const t = performance.now(); while (performance.now() - t < 50); } }, 100)"
        "</script>").encode()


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
    prof = tempfile.mkdtemp(prefix="budget-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--unload-tabs-after=0",
                          "--tab-memory-budget-mb=0", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = True
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        tabs = {}
        for i, name in enumerate(["heavy", "light"]):
            if i:
                tabs[name] = d.new_tab()
            else:
                tabs[name] = d.handles()[0]
            d.get(f"http://127.0.0.1:{srv.server_port}/{name}")
        blank = d.new_tab()
        d.get("about:blank")
        time.sleep(5)  # spend the initial 50 ms budget
        n0 = {}
        for name, h in tabs.items():
            d.switch(h); n0[name] = d.js("return n"); d.switch(blank)
        # Reading `n` shows the tab for a moment; read both at the end instead.
        time.sleep(30)
        rates = {}
        for name, h in tabs.items():
            d.switch(h); rates[name] = (d.js("return n") - n0[name]) / 30
            d.switch(blank)
        print(f"hidden ticks/s: heavy {rates['heavy']:.2f}, light {rates['light']:.2f}")
        # light: the 1 s minimum on the aligned 1 s grid (0.5-1 ticks/s).
        # heavy: 50 ms per tick at 1 ms regained per 100 ms -> one tick per ~5 s.
        ok &= 0.4 <= rates["light"] <= 1.3
        ok &= rates["heavy"] <= 0.4
        d.switch(tabs["heavy"])
        time.sleep(0.5)  # timers padded while hidden are pulled in when the tab is shown
        a = d.js("return n"); time.sleep(3); b = d.js("return n")
        print(f"heavy tab shown: {(b - a) / 3:.1f} ticks/s")
        ok &= (b - a) / 3 >= 4
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
