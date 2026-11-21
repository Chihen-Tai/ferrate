#!/usr/bin/env python3
"""E2E: a playing video in a hidden tab must stop costing CPU (audio-less video is suspended).
Prints CPU% with the video tab visible vs hidden; fails if hidden >= 50% of visible."""
import os, functools, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil
import wd
from tabs import cpu_seconds

ROOT = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERRATE_SHELL", ROOT.parent / "servo/target/release/servoshell"))
PORT = 7017 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
PAGE = b'<!doctype html><video src="/fixtures/test720.webm" autoplay muted loop></video>'


class H(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)
        else:
            super().do_GET()

    def log_message(self, *a):
        pass


def cpu_pct(proc, seconds=10):
    c0 = cpu_seconds(proc)
    time.sleep(seconds)
    return (cpu_seconds(proc) - c0) / seconds * 100


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="bgvideo-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(f"http://127.0.0.1:{srv.server_port}/")
        time.sleep(3)
        playing = d.js("const v=document.querySelector('video'); return !v.paused && v.currentTime > 0")
        visible = cpu_pct(proc)
        d.new_tab()
        d.get("about:blank")
        time.sleep(2)
        hidden = cpu_pct(proc)
        d.switch(d.handles()[0])
        t0 = d.js("return document.querySelector('video').currentTime")
        time.sleep(2)
        resumed = d.js("return document.querySelector('video').currentTime") > t0
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"playing={playing} visible={visible:.1f}% hidden={hidden:.1f}% resumed={resumed}")
    if not playing or not resumed or hidden >= visible * 0.5:
        print("FAIL")
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
