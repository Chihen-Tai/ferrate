#!/usr/bin/env python3
"""Cold-start and idle-memory benchmark: ferrule (servoshell) vs Firefox vs Chrome.

startup_ms: process spawn -> `load` event of a local page reported back over HTTP.
footprint_mb (macOS phys_footprint) / rss_mb: summed over the whole process tree after `--settle` seconds.
"""
import argparse, http.server, json, os, re, shutil, statistics, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil

ROOT = Path(__file__).resolve().parent
BROWSERS = {
    "ferrule": lambda url, prof: [os.environ.get("FERRULE_SHELL", str(ROOT.parent / "servo/target/release/servoshell")), "--config-dir", prof, url],
    "firefox": lambda url, prof: ["/Applications/Firefox.app/Contents/MacOS/firefox", "-no-remote", "-profile", prof, url],
    "chrome": lambda url, prof: ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", f"--user-data-dir={prof}",
                                 "--no-first-run", "--no-default-browser-check", url],
}
FIREFOX_PREFS = """
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("startup.homepage_welcome_url", "");
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("trailhead.firstrun.didSeeAboutWelcome", true);
user_pref("browser.startup.firstrunSkipsHomepage", true);
"""
PAGE = b"<!doctype html><title>ready</title><p>ready<script>addEventListener('load',()=>fetch('/ready'))</script>"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/ready"):
            self.server.ready.set()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def tree(proc):
    try:
        return [proc] + proc.children(recursive=True)
    except psutil.NoSuchProcess:
        return []


def footprint_mb(pids):
    """macOS phys_footprint (Activity Monitor's "Memory"), summed over pids."""
    out = subprocess.run(["footprint", "--noCategories", *sum((["-p", str(p)] for p in pids), [])],
                         capture_output=True, text=True).stdout
    total = 0.0
    for m in re.finditer(r"Footprint: ([\d.]+) (KB|MB|GB)", out):
        total += float(m[1]) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m[2]]
    return total


def mem(proc):
    pids, rss = [], 0
    for p in tree(proc):
        try:
            rss += p.memory_info().rss
            pids.append(p.pid)
        except psutil.NoSuchProcess:
            pass
    return footprint_mb(pids), rss / 2**20


def run_once(name, settle):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.ready = threading.Event()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix=f"bench-{name}-")
    if name == "firefox":
        Path(prof, "user.js").write_text(FIREFOX_PREFS)
    url = f"http://127.0.0.1:{srv.server_port}/"
    t0 = time.perf_counter()
    p = subprocess.Popen(BROWSERS[name](url, prof), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = srv.ready.wait(60)
    startup = (time.perf_counter() - t0) * 1000
    time.sleep(settle)
    proc = psutil.Process(p.pid)
    fp, rss = mem(proc)
    nproc = len(tree(proc))
    for c in reversed(tree(proc)):
        try:
            c.kill()
        except psutil.NoSuchProcess:
            pass
    p.wait()
    srv.shutdown()
    shutil.rmtree(prof, ignore_errors=True)
    if not ok:
        raise RuntimeError(f"{name}: page never reported load (not interactive within 60s)")
    return {"startup_ms": startup, "footprint_mb": fp, "rss_mb": rss, "procs": nproc}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("browsers", nargs="*", default=list(BROWSERS))
    ap.add_argument("-n", type=int, default=5)
    ap.add_argument("--settle", type=float, default=10)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    out = {}
    for b in a.browsers:
        runs = [run_once(b, a.settle) for _ in range(a.n)]
        out[b] = {k: statistics.median(r[k] for r in runs) for k in runs[0]}
        print(f"{b:8s} startup {out[b]['startup_ms']:7.0f} ms  footprint {out[b]['footprint_mb']:7.1f} MB  "
              f"rss {out[b]['rss_mb']:7.1f} MB  procs {out[b]['procs']:.0f}", flush=True)
    if a.json:
        a.json.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
