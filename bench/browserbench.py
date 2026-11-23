#!/usr/bin/env python3
"""Speedometer 3.1, JetStream 2.2 and MotionMark 1.3.1 (hosted on browserbench.org) in Ferrate, Firefox, Chrome.

Ferrate: servoshell --webdriver (wd.py), started as a bundle via LaunchServices (bench.launch_bundle). Firefox: --marionette (compat.Marionette), windowed, throwaway profile.
Chrome: --remote-debugging-port, a stdlib CDP client below; throwaway profile. Every browser gets a WxH window
(fits the 1440x932 pt laptop screen, so MotionMark picks the "medium" stage everywhere) and stays frontmost.
Appends {browser, bench, score, details, load} to --json (default results/browserbench-<date>.json).
"""
import argparse, base64, json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import urlparse
import psutil
import wd
import compat
import bench as benchlib
from bench import FIREFOX_PREFS, tree

ROOT = Path(__file__).resolve().parent
W, H = 1400, 860
PORT = 7030 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
SHELL = os.environ.get("FERRATE_SHELL", str(ROOT.parent / "servo/target/release/servoshell"))
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

BENCHES = {
    "speedometer": dict(
        url="https://browserbench.org/Speedometer3.1/?startAutomatically",
        ready="return true", start=None,
        progress="return document.querySelector('#progress-completed, .progress')?.style.width || document.title",
        done="return !!(window.benchmarkClient && benchmarkClient._hasResults)",
        result="""const r = document.getElementById('result-number').textContent;
                  const m = {}; for (const v of Object.values(benchmarkClient.metrics || {}))
                    if (!v.name.startsWith('Iteration-') && !v.name.includes('/')) m[v.name] = v.mean;
                  return [r, m];"""),
    "jetstream": dict(
        url="https://browserbench.org/JetStream2.2/",
        ready="return !!document.querySelector('#status a') || /ERROR/.test(document.getElementById('status').textContent)",
        progress="return [...document.querySelectorAll('.benchmark-running h3, .benchmark-running')].map(e => e.id || e.textContent).join(',').slice(0, 120)",
        start="window.__bbErr = null; JetStream.start().catch(e => window.__bbErr = String(e)); return true",
        done="return !!document.querySelector('#result-summary.done') || !!window.__bbErr"
             " || /ERROR/.test((document.getElementById('status')||{}).textContent||'')",
        result="""const s = document.querySelector('#result-summary .score');
                  const m = {}; for (const b of JetStream.benchmarks) { try { m[b.name] = b.score } catch (e) { m[b.name] = null } }
                  return [s ? s.textContent : 'error: ' + window.__bbErr, m];"""),
    "motionmark": dict(
        url="https://browserbench.org/MotionMark1.3.1/",
        ready="const b = document.getElementById('start-button'); return !!(b && !b.disabled)",
        start="benchmarkController.startBenchmark(); return true",
        progress="return (document.querySelector('#test-container iframe') || {}).src",
        done="return !!(window.benchmarkRunnerClient && benchmarkRunnerClient.results"
             " && document.querySelector('#results .score') && document.querySelector('#results .score').textContent)",
        result="""const s = document.querySelector('#results .score').textContent;
                  const m = {};
                  try { const it = benchmarkRunnerClient.results._results.iterationsResults[0].testsResults;
                        for (const suite of Object.values(it)) for (const [k, v] of Object.entries(suite)) m[k] = v.score;
                  } catch (e) { m.error = String(e); }
                  return [s, m];"""),
}


class Chrome:
    """Just enough CDP over a hand-rolled WebSocket (no masking on receive, no fragmentation needed)."""

    def __init__(self, port, timeout=30):
        deadline = time.time() + timeout
        while True:
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5))
                ws = next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"]
                break
            except (OSError, StopIteration):
                if time.time() > deadline:
                    raise
                time.sleep(0.3)
        u = urlparse(ws)
        self.sock = socket.create_connection((u.hostname, u.port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        self.f, self.id = self.sock.makefile("rb"), 0
        while self.f.readline() not in (b"\r\n", b""):
            pass

    def _send(self, obj):
        data = json.dumps(obj).encode()
        n, mask = len(data), os.urandom(4)
        hdr = bytes([0x81, 0x80 | n]) if n < 126 else bytes([0x81, 0x80 | 126]) + n.to_bytes(2, "big") \
            if n < 65536 else bytes([0x81, 0x80 | 127]) + n.to_bytes(8, "big")
        self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self):
        payload = b""
        while True:
            b0, b1 = self.f.read(2)
            n = b1 & 0x7F
            if n >= 126:
                n = int.from_bytes(self.f.read(2 if n == 126 else 8), "big")
            chunk = self.f.read(n)
            if b0 & 0x0F >= 8:  # control frame
                continue
            payload += chunk
            if b0 & 0x80:
                return json.loads(payload)

    def cmd(self, method, params=None):
        self.id += 1
        self._send({"id": self.id, "method": method, "params": params or {}})
        while (m := self._recv()).get("id") != self.id:
            pass
        if "error" in m:
            raise RuntimeError(m["error"])
        return m["result"]

    def get(self, url):
        self.cmd("Page.navigate", {"url": url})

    def js(self, script):
        r = self.cmd("Runtime.evaluate", {"expression": f"(function(){{{script}}})()", "returnByValue": True})
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("text"))
        return r["result"].get("value")


def launch(browser, prof):
    if browser == "ferrate":
        argv = [SHELL, "--config-dir", prof, f"--webdriver={PORT}", f"--window-size={W}x{H}", "about:blank"]
        return argv, lambda: wd.WebDriver(f"http://127.0.0.1:{PORT}")
    if browser == "firefox":
        Path(prof, "user.js").write_text(FIREFOX_PREFS + 'user_pref("marionette.port", 0);\n')
        compat.W, compat.H = W, H  # Marionette() resizes the viewport to compat.W x compat.H
        return [compat.FIREFOX, "--marionette", "-no-remote", "-profile", prof, "about:blank"], lambda: compat.Marionette(prof)
    cport = 9230 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
    return [CHROME, f"--user-data-dir={prof}", f"--remote-debugging-port={cport}", "--no-first-run",
            "--no-default-browser-check", f"--window-size={W},{H + 87}",
            # Chrome stops rAF in a window macOS reports as occluded, and the agent cannot raise
            # windows; these only change behaviour for background/occluded windows.
            "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling", "about:blank"], lambda: Chrome(cport)


def run(browser, bench, timeout, quick=False):
    spec = dict(BENCHES[bench])
    if quick and bench == "speedometer":
        spec["url"] += "&iterationCount=1"
    prof = tempfile.mkdtemp(prefix=f"bb-{browser}-")
    argv, connect = launch(browser, prof)
    load0 = os.getloadavg()[0]
    if browser == "ferrate":  # bundled launch, as a user starts Ferrate.app (see bench.launch_bundle)
        p = benchlib.launch_bundle(argv[0], argv[1:])
        p.poll = lambda: None if p.is_running() else 0
        p.wait = lambda: None
    else:
        log = open(os.environ["BB_LOG"], "a") if os.environ.get("BB_LOG") else subprocess.DEVNULL
        p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
    t0 = time.time()
    try:
        d = connect()
        try:
            d.get(spec["url"])
        except Exception as e:  # page-load timeout on slow subresources: poll anyway
            print("navigate:", e, file=sys.stderr)
        def safe(js):  # page may be mid-load, or the WebDriver call may fail mid-navigation
            try:
                return d.js(f"try {{ {js} }} catch (e) {{ return false }}")
            except urllib.error.HTTPError:
                return False
        while not safe(spec["ready"]):
            if time.time() - t0 > 300:
                raise TimeoutError("benchmark page never became ready")
            time.sleep(2)
        if spec["start"]:
            d.js(spec["start"])
        t1 = time.time()
        last = 0
        while not safe(spec["done"]):
            if time.time() - last > 60 and spec.get("progress"):
                last = time.time()
                try:  # the test iframe may be mid-navigation
                    progress = d.js(spec['progress'])
                except Exception as e:
                    progress = f"(progress unavailable: {e})"
                print(f"  [{browser} {bench} {round(last - t1)}s] {progress}", file=sys.stderr, flush=True)
            if time.time() - t1 > timeout:
                raise TimeoutError(f"no result after {timeout}s")
            if p.poll() is not None:
                raise RuntimeError("browser exited")
            time.sleep(5)
        score, details = d.js(spec["result"])
        return {"browser": browser, "bench": bench, "score": score, "details": details,
                "run_s": round(time.time() - t1), "load_before": round(load0, 1), "load_after": round(os.getloadavg()[0], 1),
                "shell": SHELL if browser == "ferrate" else None}
    except Exception as e:
        body = e.read()[:300].decode(errors="replace") if isinstance(e, urllib.error.HTTPError) else ""
        return {"browser": browser, "bench": bench, "score": None, "error": f"{type(e).__name__}: {e} {body}"[:600],
                "load_before": round(load0, 1)}
    finally:
        for c in reversed(tree(psutil.Process(p.pid)) if p.poll() is None else []):
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        p.wait()
        shutil.rmtree(prof, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", nargs="+", default=["ferrate", "firefox", "chrome"])
    ap.add_argument("--bench", nargs="+", default=list(BENCHES))
    ap.add_argument("-n", type=int, default=1, help="runs per (browser, bench), interleaved")
    ap.add_argument("--quick", action="store_true", help="Speedometer with 1 iteration (smoke test)")
    ap.add_argument("--timeout", type=float, default=2400)
    ap.add_argument("--json", type=Path, default=ROOT / f"results/browserbench-{date.today()}.json")
    a = ap.parse_args()
    for _ in range(a.n):
        for bench in a.bench:
            for browser in a.browser:
                r = run(browser, bench, a.timeout, a.quick)
                print(json.dumps({k: v for k, v in r.items() if k != "details"}), flush=True)
                old = json.loads(a.json.read_text()) if a.json.exists() else []
                a.json.parent.mkdir(exist_ok=True)
                a.json.write_text(json.dumps(old + [r], indent=1))


if __name__ == "__main__":
    main()
