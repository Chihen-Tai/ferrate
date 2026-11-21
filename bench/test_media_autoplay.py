#!/usr/bin/env python3
"""E2E: audible media autoplay is blocked until user activation (Firefox default); muted
autoplay and media without an audio track still play; after a click play() works."""
import os, functools, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

ROOT = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERROUS_SHELL", ROOT.parent / "servo/target/release/servoshell"))
PORT = 7026 + int(os.environ.get("FERROUS_PORT_OFFSET", 0))
PAGE = b"""<!doctype html>
<video id=audible src=/fixtures/test_av.webm autoplay loop></video>
<video id=muted src=/fixtures/test_av.webm autoplay muted loop></video>
<video id=silent src=/fixtures/test720.webm autoplay loop></video>
<button id=b style="width:300px;height:100px">play</button>
<script>
window.r = {};
audible.play().then(() => r.promise = "resolved", e => r.promise = e.name);
b.onclick = () => audible.play().then(() => r.after = "playing", e => r.after = e.name);
</script>"""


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


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="autoplay-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(f"http://127.0.0.1:{srv.server_port}/")
        time.sleep(4)
        state = d.js("return {audible: audible.paused, muted: muted.paused, silent: silent.paused, promise: r.promise}")
        el = d.cmd("POST", "/element", {"using": "css selector", "value": "#b"})
        d.cmd("POST", f"/element/{list(el.values())[0]}/click", {})
        time.sleep(2)
        after = d.js("return [r.after, audible.paused]")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"before click: {state}; after click: {after}")
    checks = {"audible autoplay blocked": state["audible"] is True,
              "play() rejected with NotAllowedError": state["promise"] == "NotAllowedError",
              "muted autoplay plays": state["muted"] is False,
              "video without audio track plays": state["silent"] is False,
              "play() after a click plays": after == ["playing", False]}
    for name, ok in checks.items():
        print(("PASS " if ok else "FAIL ") + name)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
