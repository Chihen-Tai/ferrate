#!/usr/bin/env python3
"""E2E: a WebDriver element click right after load runs the button's onclick, in the main
document and inside a cross-origin iframe (the Storage Access checks in test_privacy_m4 click
this way). Regression test for the display-link refresh driver (ADR-0025), with which such
clicks were lost."""
import os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7032 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
ROUNDS = int(os.environ.get("CLICK_ROUNDS", 5))


def handler(body_for):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = body_for(self.path).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    return H


BUTTON = "<button id=b onclick=\"window.result='clicked'\" style='width:120px;height:40px'>go</button>"


def click(d, selector):
    el = d.cmd("POST", "/element", {"using": "css selector", "value": selector})[ELEMENT]
    d.cmd("POST", f"/element/{el}/click", {})


def result(d, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = d.js("return window.result || null")
        if r:
            return r
        time.sleep(0.1)
    return None


PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def main():
    # One server for every host; a.test and c.test embed b.test, as test_privacy_m4's /embed does
    # (an iframe at the top left followed by an image).
    def body_for(path):
        if path.startswith("/frame"):
            return f"<!doctype html>{BUTTON}"
        return (f"<!doctype html><iframe src='http://b.test:{port[0]}/frame?{path}' width=300 height=200>"
                f"</iframe><img src='/i.png?{path}'><br>{BUTTON}")
    port = [0]
    H = handler(body_for)
    class H2(H):
        def do_GET(self):
            if self.path.startswith("/i.png"):
                self.send_response(200); self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(PNG))); self.end_headers(); self.wfile.write(PNG)
            else:
                super().do_GET()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H2)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port[0] = srv.server_port
    hosts = tempfile.NamedTemporaryFile("w", suffix=".hosts", delete=False)
    hosts.write("127.0.0.1 a.test b.test c.test\n")
    hosts.close()
    prof = tempfile.mkdtemp(prefix="click-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=dict(os.environ, HOST_FILE=hosts.name))
    top_ok = frame_ok = 0
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}", timeout=30)
        for i in range(ROUNDS):
            d.get(f"http://{'ac'[i % 2]}.test:{port[0]}/top?{i}")
            # Straight into the frame, as test_privacy_m4's click_in_frame does.
            d.cmd("POST", "/frame", {"id": 0})
            click(d, "#b")
            frame_ok += result(d) == "clicked"
            d.cmd("POST", "/frame/parent", {})
            click(d, "#b")
            top_ok += result(d) == "clicked"
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
        os.unlink(hosts.name)
    print(f"main document clicks handled: {top_ok}/{ROUNDS}")
    print(f"iframe clicks handled: {frame_ok}/{ROUNDS}")
    ok = top_ok == ROUNDS and frame_ok == ROUNDS
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
