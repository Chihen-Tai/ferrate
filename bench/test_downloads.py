#!/usr/bin/env python3
"""E2E: downloads. Attachment responses, non-renderable types, <a download> (same-origin and
blob:), a 50 MB file streamed to disk without the footprint growing by its size, the current page
staying loaded, unique names on collision, and the persisted list."""
import json, os, http.server, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd
from bench import footprint_mb

SHELL = Path(os.environ.get("FERROUS_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7030 + int(os.environ.get("FERROUS_PORT_OFFSET", 0))
BIG = 50 * 2**20
CHUNK = b"\x5a" * 2**16

PAGE = b"""<!doctype html><title>downloads</title>
<a id=same href=/same.txt download=named.txt>same</a>
<a id=data href="data:text/plain,hello%20data" download=hello.txt>data</a>
<script>
function blobDownload() {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['a,b\\n1,2\\n'], {type: 'text/csv'}));
  a.download = 'generated.csv';
  document.body.append(a);
  a.click();
}
</script>"""


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send(self, body, content_type, extra=()):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/page":
            self.send(PAGE, "text/html")
        elif self.path == "/attach":
            self.send(b"attachment body", "text/plain",
                      [("Content-Disposition", "attachment; filename=\"report.txt\"")])
        elif self.path == "/archive.zip":
            self.send(b"PK\x05\x06" + b"\0" * 18, "application/zip")
        elif self.path == "/same.txt":
            self.send(b"same origin", "text/plain")
        elif self.path == "/big":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", "attachment; filename=big.bin")
            self.send_header("Content-Length", str(BIG))
            self.end_headers()
            for _ in range(BIG // len(CHUNK)):
                self.wfile.write(CHUNK)
        else:
            self.send_error(404)

    def log_message(self, *a):
        pass


def wait_for(path, size=None, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists() and not Path(str(path) + ".part").exists() and \
                (size is None or path.stat().st_size == size):
            return True
        time.sleep(0.1)
    return False


def private_window(base):
    """A private window's download is saved, but not written to downloads.json."""
    prof = Path(tempfile.mkdtemp(prefix="downloads-prof-"))
    out = Path(tempfile.mkdtemp(prefix="downloads-out-"))
    p = subprocess.Popen([str(SHELL), "--config-dir", str(prof), f"--webdriver={PORT + 1}",
                          "--download-dir", str(out), "--private-window", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    checks = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT + 1}")
        d.get(base + "/page")
        d.js(f"location.href = '{base}/attach'")
        checks["private window download saved"] = wait_for(out / "report.txt")
        time.sleep(1)
        listed = (prof / "downloads.json").read_text() if (prof / "downloads.json").exists() else "[]"
        checks["private download not persisted"] = "report.txt" not in listed
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=20)
    finally:
        if p.poll() is None:
            p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)
    return checks


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    prof = Path(tempfile.mkdtemp(prefix="downloads-prof-"))
    out = Path(tempfile.mkdtemp(prefix="downloads-out-"))
    p = subprocess.Popen([str(SHELL), "--config-dir", str(prof), f"--webdriver={PORT}",
                          "--download-dir", str(out), "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    checks = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(base + "/page")
        d.js("window.marker = 'still here'")

        def stays():
            return d.js("return [location.pathname, window.marker]") == ["/page", "still here"]

        d.js(f"location.href = '{base}/attach'")
        checks["attachment saved under its Content-Disposition name"] = \
            wait_for(out / "report.txt") and (out / "report.txt").read_bytes() == b"attachment body"
        time.sleep(0.5)
        checks["page stays loaded after an attachment navigation"] = stays()

        d.js(f"location.href = '{base}/archive.zip'")
        checks["application/zip navigation downloads"] = wait_for(out / "archive.zip", 22)
        time.sleep(0.5)
        checks["page stays loaded after a zip navigation"] = stays()
        checks["history untouched"] = d.js("return history.length") == 2

        d.js("document.getElementById('same').click()")
        checks["<a download> same-origin uses the attribute name"] = \
            wait_for(out / "named.txt") and (out / "named.txt").read_bytes() == b"same origin"

        d.js("blobDownload()")
        checks["<a download> blob: from JS"] = \
            wait_for(out / "generated.csv") and (out / "generated.csv").read_bytes() == b"a,b\n1,2\n"
        d.js("document.getElementById('data').click()")
        checks["<a download> data:"] = \
            wait_for(out / "hello.txt") and (out / "hello.txt").read_bytes() == b"hello data"
        checks["page stays loaded after <a download>"] = stays()

        d.js(f"location.href = '{base}/attach'")
        checks["collision gets a unique name"] = wait_for(out / "report(1).txt") and \
            (out / "report.txt").read_bytes() == b"attachment body"

        time.sleep(2)
        before = footprint_mb([p.pid])
        peak = before
        d.js(f"location.href = '{base}/big'")
        deadline = time.time() + 120
        while time.time() < deadline and not wait_for(out / "big.bin", BIG, timeout=0):
            peak = max(peak, footprint_mb([p.pid]))
            time.sleep(0.02)
        done = wait_for(out / "big.bin", BIG, timeout=1)
        print(f"50 MB download: footprint {before:.0f} MB, peak {peak:.0f} MB (+{peak - before:.0f})")
        checks["50 MB file streamed completely"] = done
        checks["footprint grows far less than the file (< 25 MB)"] = peak - before < 25
        checks["page stays loaded after the large download"] = stays()

        time.sleep(1)
        saved = json.loads((prof / "downloads.json").read_text())
        names = sorted(Path(entry["path"]).name for entry in saved)
        print("downloads.json:", names)
        checks["list persisted to downloads.json"] = names == sorted(
            ["report.txt", "archive.zip", "named.txt", "generated.csv", "hello.txt", "report(1).txt",
             "big.bin"])
        checks["no .part files left"] = not list(out.glob("*.part"))
        p.send_signal(signal.SIGTERM)
        try:
            checks["exits on SIGTERM"] = p.wait(timeout=20) == 0
        except subprocess.TimeoutExpired:
            checks["exits on SIGTERM"] = False
    finally:
        if p.poll() is None:
            p.kill(); p.wait()
        print("files:", sorted(f.name for f in out.iterdir()))
        shutil.rmtree(prof, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)
    checks.update(private_window(base))
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
