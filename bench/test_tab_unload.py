#!/usr/bin/env python3
"""E2E: a hidden tab is unloaded after --unload-tabs-after, its memory is released, and it is
restored (reloaded, same URL) when activated again. A tab with an edited form is never unloaded."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil
import wd
from bench import footprint_mb

SHELL = Path(os.environ.get("FERRULE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7019 + int(os.environ.get("FERRULE_PORT_OFFSET", 0))
# ~200 MB of live JS objects, so unloading is visible in the process footprint.
HEAVY = (b"<!doctype html><title>heavy</title><script>window.token=Math.random();"
         b"window.blob=[];for(let i=0;i<200;i++)window.blob.push(new Float64Array(131072).fill(i));</script>")
FORM = b"<!doctype html><title>form</title><input id=i>"


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(FORM if self.path.startswith("/form") else HEAVY)

    def log_message(self, *a):
        pass


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    prof = tempfile.mkdtemp(prefix="unload-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--unload-tabs-after=5",
                          "--tab-memory-budget-mb=0", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = True
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        heavy = d.handles()[0]
        d.get(base + "/heavy")
        token = d.js("return window.token")
        form = d.new_tab()
        d.get(base + "/form")
        d.js("document.getElementById('i').value = 'unsaved'")
        d.new_tab()
        d.get("about:blank")
        time.sleep(3)
        before = footprint_mb([p.pid])
        time.sleep(15)
        after = footprint_mb([p.pid])
        d.switch(heavy)
        time.sleep(3)
        restored_url = d.js("return location.pathname")
        new_token = d.js("return window.token")
        d.switch(form)
        time.sleep(1)
        form_value = d.js("return document.getElementById('i').value")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"footprint {before:.0f} -> {after:.0f} MB; restored {restored_url} token changed="
          f"{new_token != token}; form kept={form_value == 'unsaved'}")
    checks = {"memory released (>100 MB)": before - after > 100, "restored URL": restored_url == "/heavy",
              "reloaded": new_token != token, "dirty form kept": form_value == "unsaved"}
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
