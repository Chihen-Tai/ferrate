#!/usr/bin/env python3
"""E2E: ads/trackers are blocked, ordinary CDN scripts load. Exits non-zero on failure."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7014 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
EXPECT = {
    "ad": ("https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js", "blocked"),
    "ga": ("https://www.google-analytics.com/analytics.js", "blocked"),
    "cdn": ("https://cdn.jsdelivr.net/npm/jquery@3.7.1/dist/jquery.min.js", "loaded"),
    "fp": ("https://cdnjs.cloudflare.com/ajax/libs/lodash.js/4.17.21/lodash.min.js", "loaded"),
}
PAGE = ("<!doctype html><script>window.r={}</script>" + "".join(
    f'<script src="{url}" onload="r.{k}=\'loaded\'" onerror="r.{k}=\'blocked\'"></script>'
    for k, (url, _) in EXPECT.items())).encode()


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def launch(prof):
    return subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    prof = tempfile.mkdtemp(prefix="cb-")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # First run downloads lists and builds the engine; wait for the cache file.
    p = launch(prof)
    deadline = time.time() + 90
    while not list(Path(prof, "content-blocking").glob("engine-*.dat")) and time.time() < deadline:
        time.sleep(1)
    p.kill(); p.wait()
    # Second run: engine loads from cache, as on every normal start.
    p = launch(prof)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(2)
        d.get(f"http://127.0.0.1:{srv.server_port}/")
        time.sleep(6)
        got = d.js("return window.r")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    fails = {k: (got.get(k), want) for k, (_, want) in EXPECT.items() if got.get(k) != want}
    print("results:", got)
    if fails:
        print("FAIL:", fails)
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
