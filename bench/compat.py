#!/usr/bin/env python3
"""Visual compatibility of the Tranco top-N (bench/data/tranco-top100.json): Ferrule vs Firefox screenshots.

Both browsers: fresh process per site, load the URL, wait --wait s, screenshot the WxH viewport (DPR 1).
Ferrule: servoshell --headless --window-size=WxH over WebDriver (wd.py).
Firefox: firefox --headless --marionette, throwaway profile with bench.FIREFOX_PREFS (sandbox untouched).
  `--firefox-cli` uses `firefox --headless --screenshot` instead, but that shoots at the load event with no
  delay, so SPA skeletons (youtube.com) and pre-webfont text (wikipedia.org) end up as the reference.

Similarity, on both images converted to grayscale 160x100:
  hist   = 1 - mean |CDF_a - CDF_b| of the 64-bin gray histograms (brightness balance; tolerant of
           small colour shifts, which plain bin intersection is not)
  struct = Pearson r, clipped at 0, of the 16x10 block means of the gradient magnitude (where content is)
  ink    = min/max of the total gradient energy (how much content was drawn)
  score  = 0.2 hist + 0.4 struct + 0.4 ink, in 0..1 (hist is ~0.9 for any two light pages, so it gets
           less weight)
blank: the gray image's std < BLANK_STD (one flat colour, e.g. a white page that never painted).
error text: the page's innerText matches ERROR_RE ("Application error", "Something went wrong", ...).
  Sites whose scripts fail in Servo often show their own error page, which can look as busy as a
  degraded page; the text tells them apart. Used below ERROR_TEXT_BELOW (Firefox side: below OK_FROM).
Classes, in order:
  firefox_failed = Firefox crash / timeout / network error page / blank / error text (excluded from rate)
  broken   = Ferrule crash / timeout / network error page / blank / error text / score < BROKEN_BELOW
  (a crash, timeout or network error page is retried once before it counts)
  degraded = score < OK_FROM;  ok otherwise.
usable rate = (ok + degraded) / (sites where Firefox succeeded).
CALIBRATION: three top-100 runs (2026-11-20/21); every pair scoring below 0.75 was looked at side by side.
  Site error pages / empty skeletons / splash screens that never finish: 0.11-0.37 (afternic 0.34, tiktok 0.37)
  Visibly incomplete but usable pages (missing hero, carousel, ads):     0.39-0.60 (adobe 0.40, mail.ru 0.58)
  Matching pages (cookie banner or rotating content aside):              0.60+     (europa 0.61, brave 0.71)
  Own error pages that keep the site chrome score up to 0.52 (spotify, unity3d, f5), hence ERROR_RE;
  roku.com (0.60) shows "Something went wrong" only in its video hero, hence ERROR_TEXT_BELOW = 0.55.
  Known misreads: zoom.us (0.31, logo and cards missing but usable) lands in broken.
"""
import argparse, base64, html, json, os, queue, re, shutil, socket, subprocess, tempfile, threading, time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import numpy as np
import psutil
from PIL import Image
import wd
from bench import FIREFOX_PREFS, tree

ROOT = Path(__file__).resolve().parent
SHELL = os.environ.get("FERRULE_SHELL", str(ROOT.parent / "servo/target/release/servoshell"))
FIREFOX = "/Applications/Firefox.app/Contents/MacOS/firefox"
PORT = 7400 + int(os.environ.get("FERRULE_PORT_OFFSET", 0))  # + worker index
W, H = 1280, 800
BLANK_STD, BROKEN_BELOW, OK_FROM, ERROR_TEXT_BELOW = 4.0, 0.38, 0.60, 0.55  # see CALIBRATION
ERROR_RE = re.compile(r"something went wrong|something has gone wrong|application error|unexpected error|"
                      r"couldn.t load|internal server error|technical difficulties|request (is|was) blocked|"
                      r"error 403|access denied|leider gibt es ein problem|произошла ошибка|"
                      r"出错了|发生错误|發生錯誤|出現錯誤|出现错误", re.I)
NET_ERROR = "Could not load the requested page"
PAGE_INFO ="return [location.href, document.title, document.body ? document.body.innerText.slice(0, 5000) : '']"


def kill_tree(p):
    procs = tree(psutil.Process(p.pid)) if p.poll() is None else []
    for c in reversed(procs):
        try:
            c.kill()
        except psutil.NoSuchProcess:
            pass
    p.wait()


class Marionette:
    """Just enough of Firefox's Marionette protocol (length-prefixed JSON over TCP) to load and screenshot."""

    def __init__(self, prof, timeout=30):
        port_file = Path(prof, "MarionetteActivePort")
        deadline = time.time() + timeout
        while not (port_file.exists() and port_file.read_text().strip()):
            if time.time() > deadline:
                raise TimeoutError("Marionette did not start")
            time.sleep(0.2)
        self.sock = socket.create_connection(("127.0.0.1", int(port_file.read_text())))
        self.f, self.id = self.sock.makefile("rb"), 0
        self._recv()  # greeting
        self.cmd("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {"acceptInsecureCerts": False}}})
        r, (iw, ih) = self.cmd("WebDriver:GetWindowRect"), self.js("return [innerWidth, innerHeight]")
        self.cmd("WebDriver:SetWindowRect", {"width": W + r["width"] - iw, "height": H + r["height"] - ih})

    def _recv(self):
        n = b""
        while (c := self.f.read(1)) != b":":
            if not c:
                raise ConnectionError("Marionette closed the connection")
            n += c
        return json.loads(self.f.read(int(n)))

    def cmd(self, name, params=None):
        self.id += 1
        m = json.dumps([0, self.id, name, params or {}]).encode()
        self.sock.sendall(b"%d:%s" % (len(m), m))
        _, _, err, val = self._recv()
        if err:
            raise RuntimeError(f"{err.get('error')}: {err.get('message', '')[:150]}")
        return val

    def timeouts(self, ms):
        self.cmd("WebDriver:SetTimeouts", {"pageLoad": ms})

    def get(self, url):
        self.cmd("WebDriver:Navigate", {"url": url})

    def js(self, script):
        return self.cmd("WebDriver:ExecuteScript", {"script": script, "args": []})["value"]

    def screenshot_png(self):
        return base64.b64decode(self.cmd("WebDriver:TakeScreenshot", {"full": False})["value"])


def shot(argv, connect, url, out, wait, timeout):
    """Launch a browser, load url, wait, screenshot the WxH viewport. Never raises; returns a status dict."""
    p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fired = threading.Event()
    killer = threading.Timer(timeout, lambda: (fired.set(), p.kill()))
    killer.start()
    t0 = time.time()
    res = {}
    try:
        d = connect()
        d.timeouts(int(timeout * 1000 * 0.6))
        try:
            d.get(url)
        except (urllib.error.HTTPError, RuntimeError) as e:  # page-load timeout: still screenshot what is there
            res["load_error"] = str(e)[:200]
        res["load_s"] = round(time.time() - t0, 1)
        time.sleep(wait)
        out.write_bytes(d.screenshot_png())
        text = ""
        try:
            res["final_url"], res["title"], text = d.js(PAGE_INFO)
            text = text or ""
            m = ERROR_RE.search(text or "")
            res["error_text"] = m and m[0]
        except (urllib.error.HTTPError, RuntimeError) as e:  # script error; the screenshot still counts
            res["info_error"] = str(e)[:200]
        # The browser's own network error page (Servo: same URL with this text; Firefox: about:neterror).
        neterr = res.get("final_url", "http:")[:5] not in ("http:", "https") or text.startswith(NET_ERROR)
        res["status"] = "net_error" if neterr else "ok"
    except Exception as e:
        res["status"] = "timeout" if fired.is_set() else "crash" if p.poll() is not None else "error"
        res["error"] = f"{type(e).__name__}: {e}"[:200]
        res["exit_code"] = p.poll()
    finally:
        killer.cancel()
        kill_tree(p)
    return res


def ferrule_shot(url, out, port, prof, wait, timeout):
    argv = [SHELL, "--config-dir", prof, f"--webdriver={port}", "--headless", f"--window-size={W}x{H}", "about:blank"]
    return shot(argv, lambda: wd.WebDriver(f"http://127.0.0.1:{port}", timeout=30), url, out, wait, timeout)


def firefox_shot(url, out, wait, timeout, cli):
    prof = tempfile.mkdtemp(prefix="compat-ff-")
    Path(prof, "user.js").write_text(FIREFOX_PREFS + 'user_pref("marionette.port", 0);\n')
    try:
        if not cli:
            argv = [FIREFOX, "--headless", "--marionette", "-no-remote", "-profile", prof, "about:blank"]
            return shot(argv, lambda: Marionette(prof), url, out, wait, timeout)
        p = subprocess.Popen([FIREFOX, "--headless", "-no-remote", "-profile", prof, "--screenshot", str(out),
                              f"--window-size={W},{H}", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            p.wait(timeout)
            return {"status": "ok" if out.exists() else "no screenshot", "final_url": url}
        except subprocess.TimeoutExpired:
            return {"status": "timeout"}
        finally:
            kill_tree(p)
    finally:
        shutil.rmtree(prof, ignore_errors=True)


def gray(path):
    return np.asarray(Image.open(path).convert("L").resize((160, 100), Image.BOX), dtype=float)


def ink_map(g):
    gy, gx = np.gradient(g)
    return np.hypot(gx, gy).reshape(10, 10, 16, 10).mean(axis=(1, 3))


def similarity(a, b):
    ga, gb = gray(a), gray(b)
    ca, cb = (np.cumsum(np.histogram(g, 64, (0, 256))[0]) / g.size for g in (ga, gb))
    ma, mb = ink_map(ga), ink_map(gb)
    r = np.corrcoef(ma.ravel(), mb.ravel())[0, 1] if ma.std() and mb.std() else 0.0
    ink = min(ma.sum(), mb.sum()) / max(ma.sum(), mb.sum(), 1e-9)
    parts = {"hist": 1 - np.abs(ca - cb).mean(), "struct": max(r, 0.0), "ink": ink}
    score = 0.2 * parts["hist"] + 0.4 * parts["struct"] + 0.4 * parts["ink"]
    return {k: round(float(v), 3) for k, v in parts.items()} | {"score": round(float(score), 3)}


def classify(s, d):
    f, x = s["ferrule"], s["firefox"]
    fpng, xpng = d / "ferrule" / f"{s['domain']}.png", d / "firefox" / f"{s['domain']}.png"
    s.pop("sim", None)
    if x["status"] != "ok":
        return "firefox_failed", f"firefox {x['status']}: {x.get('error', '')}"
    if gray(xpng).std() < BLANK_STD:
        return "firefox_failed", "firefox blank page"
    if f["status"] != "ok":
        return "broken", f"ferrule {f['status']}: {f.get('error', '')}"
    if gray(fpng).std() < BLANK_STD:
        return "broken", "blank page"
    s["sim"] = similarity(fpng, xpng)
    sc = s["sim"]["score"]
    if sc < OK_FROM and x.get("error_text"):
        return "firefox_failed", f"firefox shows an error page ({x['error_text']})"
    if sc < ERROR_TEXT_BELOW and f.get("error_text"):
        return "broken", f"site error page ({f['error_text']}, score {sc})"
    if sc < BROKEN_BELOW:
        return "broken", f"very different from Firefox (score {sc})"
    return ("ok" if sc >= OK_FROM else "degraded"), ""


def capture(sites, d, workers, wait, timeout, cli):
    for sub in ("ferrule", "firefox"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    # One warmed profile (content-blocking lists downloaded) copied per worker; fresh process per site.
    warm = tempfile.mkdtemp(prefix="compat-warm-")
    p = subprocess.Popen([SHELL, "--config-dir", warm, "--headless", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 120
    while not list(Path(warm, "content-blocking").glob("engine-*.dat")) and time.time() < deadline:
        time.sleep(1)
    kill_tree(p)
    ports = queue.Queue()
    for i in range(workers):
        ports.put(PORT + i)

    def one(s):
        port = ports.get()
        prof = tempfile.mkdtemp(prefix=f"compat-{port}-")
        shutil.copytree(warm, prof, dirs_exist_ok=True)
        try:
            for attempt in (1, 2):  # one retry, so a harness hiccup is not counted as a broken site
                s["ferrule"] = ferrule_shot(s["url"], d / "ferrule" / f"{s['domain']}.png", port, prof, wait, timeout)
                s["firefox"] = firefox_shot(s["url"], d / "firefox" / f"{s['domain']}.png", wait, timeout, cli)
                s["attempts"] = attempt
                if s["ferrule"]["status"] == s["firefox"]["status"] == "ok":
                    break
        finally:
            shutil.rmtree(prof, ignore_errors=True)
            ports.put(port)
        print(f"{s['rank']:4d} {s['domain']:24s} ferrule={s['ferrule']['status']} firefox={s['firefox']['status']}",
              flush=True)

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, sites))
    shutil.rmtree(warm, ignore_errors=True)


def report(sites, d, meta):
    for s in sites:
        s["class"], s["reason"] = classify(s, d)
    classes = ["ok", "degraded", "broken", "firefox_failed"]
    counts = {c: sum(s["class"] == c for s in sites) for c in classes}
    ff_ok = len(sites) - counts["firefox_failed"]
    usable = round((counts["ok"] + counts["degraded"]) / ff_ok, 3) if ff_ok else 0.0
    summary = meta | {"thresholds": {"blank_std": BLANK_STD, "broken_below": BROKEN_BELOW, "ok_from": OK_FROM,
                                    "error_text_below": ERROR_TEXT_BELOW},
                      "counts": counts, "usable_rate": usable, "sites": sites}
    (d / "summary.json").write_text(json.dumps(summary, indent=1))
    color = {"ok": "#cfc", "degraded": "#ffc", "broken": "#fcc", "firefox_failed": "#ddd"}
    rows = "".join(
        f"<tr style='background:{color[s['class']]}'><td>{s['rank']}<br><b>{html.escape(s['domain'])}</b><br>{s['class']}"
        f"<br>score {s.get('sim', {}).get('score', '-')}<br><small>{html.escape(json.dumps(s.get('sim', {})))}<br>"
        f"{html.escape(s['reason'])}<br>{html.escape(str(s['ferrule'].get('title', ''))[:80])}</small></td>"
        + "".join(f"<td><a href='{b}/{s['domain']}.png'><img src='{b}/{s['domain']}.png' width=400 loading=lazy></a></td>"
                  for b in ("ferrule", "firefox")) + "</tr>" for s in sites)
    (d / "report.html").write_text(
        f"<!doctype html><meta charset=utf-8><title>Ferrule compat {meta['date']}</title><body style='font:13px sans-serif'>"
        f"<h1>Ferrule vs Firefox, Tranco top {len(sites)} ({meta['date']})</h1><p>{counts} &mdash; usable rate "
        f"<b>{usable:.1%}</b> (ok+degraded over sites where Firefox succeeded). Window {W}x{H}. Score and thresholds: "
        f"see <code>bench/compat.py</code> docstring; blank std &lt; {BLANK_STD}, broken &lt; {BROKEN_BELOW}, "
        f"ok &ge; {OK_FROM}.</p><table border=1 cellspacing=0 cellpadding=4><tr><th>site</th><th>Ferrule</th>"
        f"<th>Firefox</th></tr>{rows}</table>")
    print(json.dumps({"counts": counts, "usable_rate": usable}))
    for s in sites:
        if s["class"] == "broken":
            print(f"  broken {s['domain']}: {s['reason']}")
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=100)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--wait", type=float, default=4, help="seconds after load before each screenshot")
    ap.add_argument("--timeout", type=float, default=60, help="per-site hard timeout per browser")
    ap.add_argument("--firefox-cli", action="store_true", help="firefox --screenshot instead of Marionette")
    ap.add_argument("--out", type=Path, default=ROOT / f"results/compat-{date.today()}")
    ap.add_argument("--rescore", action="store_true", help="re-classify the screenshots already in --out")
    a = ap.parse_args()
    if a.rescore:
        prev = json.loads((a.out / "summary.json").read_text())
        meta = {k: prev[k] for k in ("date", "tranco_list_id", "servo_commit", "window", "wait_s", "firefox_method")}
        return report(prev["sites"], a.out, meta)
    lst = json.loads((ROOT / "data/tranco-top100.json").read_text())
    sites = [dict(s) for s in lst["sites"][:a.n]]
    servo = Path(SHELL).resolve().parents[2]
    commit = subprocess.run(["git", "-C", str(servo), "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    meta = {"date": str(date.today()), "tranco_list_id": lst["tranco_list_id"], "servo_commit": commit,
            "window": f"{W}x{H}", "wait_s": a.wait, "firefox_method": "cli --screenshot" if a.firefox_cli else "marionette"}
    capture(sites, a.out, a.workers, a.wait, a.timeout, a.firefox_cli)
    return report(sites, a.out, meta)


if __name__ == "__main__":
    main()
