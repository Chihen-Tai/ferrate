#!/usr/bin/env python3
"""E2E: an AudioContext created without user activation stays suspended (no audio device
wakeups); after a click it can be resumed. Mirrors Firefox/Chrome autoplay policy."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd
from bench import idle_wakeups, thread_names

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7025 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
PAGE = (b"<!doctype html><button id=b style='width:300px;height:200px'>go</button><script>"
        b"window.ctx = new AudioContext(); const o = ctx.createOscillator(); o.connect(ctx.destination); o.start();"
        b"b.onclick = () => ctx.resume();</script>")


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
    prof = tempfile.mkdtemp(prefix="webaudio-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(f"http://127.0.0.1:{srv.server_port}/")
        time.sleep(3)
        before = d.js("return ctx.state")
        audio_threads_before = sum(n.startswith("com.apple.audio") for n in thread_names(p.pid))
        w0 = idle_wakeups([p.pid]); time.sleep(10); wakeups = (idle_wakeups([p.pid]) - w0) / 10
        el = d.cmd("POST", "/element", {"using": "css selector", "value": "#b"})
        d.cmd("POST", f"/element/{list(el.values())[0]}/click", {})
        time.sleep(2)
        after = d.js("return ctx.state")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"before click: state={before} audio threads={audio_threads_before} wakeups={wakeups:.1f}/s; "
          f"after click: state={after}")
    checks = {"suspended without user activation": before == "suspended",
              "no CoreAudio IO thread before activation": audio_threads_before == 0,
              "resumes after a click": after == "running"}
    for name, ok in checks.items():
        print(("PASS " if ok else "FAIL ") + name)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
