#!/usr/bin/env python3
"""Open N real sites in tabs via WebDriver, idle, then report footprint and idle CPU."""
import os, argparse, json, shutil, subprocess, tempfile, time
from pathlib import Path
import psutil
import wd
from bench import FIREFOX_PREFS, footprint_mb, idle_wakeups, tree

SITES = [
    "https://www.bbc.com/news", "https://www.youtube.com/", "https://github.com/servo/servo",
    "https://en.wikipedia.org/wiki/Rust_(programming_language)", "https://www.reddit.com/r/rust/",
    "https://news.ycombinator.com/", "https://www.theguardian.com/international", "https://stackoverflow.com/questions",
    "https://www.nytimes.com/", "https://www.amazon.com/", "https://x.com/", "https://www.cnn.com/",
    "https://developer.mozilla.org/en-US/", "https://www.twitch.tv/", "https://www.imdb.com/",
    "https://www.espn.com/", "https://www.weather.com/", "https://www.ebay.com/",
    "https://www.npr.org/", "https://medium.com/",
]
PORT = 7015 + int(os.environ.get("FERRULE_PORT_OFFSET", 0))
SHELL = Path(os.environ.get("FERRULE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))


def cpu_seconds(proc):
    t = 0.0
    for p in tree(proc):
        try:
            c = p.cpu_times()
            t += c.user + c.system
        except psutil.NoSuchProcess:
            pass
    return t


def diagnose(d, pid):
    import re
    sample = subprocess.run(["sample", str(pid), "3"], capture_output=True, text=True).stdout
    # Leaf-frame accounting from sample's "Sort by top of stack" section.
    top = sample.split("Sort by top of stack")[-1]
    leaves = [l.strip() for l in top.splitlines()[1:40] if l.strip()]
    print("top-of-stack:\n  " + "\n  ".join(leaves[:25]))
    d.new_tab()
    d.get("about:memory")
    d.js("document.querySelector('#startButton').click()")
    text = ""
    for _ in range(60):
        time.sleep(2)
        d.js("document.querySelectorAll('details').forEach(e => e.open = true)")
        text = d.js("return document.querySelector('#reports').innerText") or ""
        if "explicit" in text:
            time.sleep(2)
            d.js("document.querySelectorAll('details').forEach(e => e.open = true)")
            text = d.js("return document.querySelector('#reports').innerText")
            break
    rows = re.findall(r"([\d.]+) MiB -- (url\(.*?\)|[\w-]+)", text)
    print("about:memory (MiB):")
    for size, name in rows[:120]:
        print(f"  {float(size):8.1f}  {name[:100]}")


def other_browser(a, prof):
    """Firefox/Chrome: all sites as command-line tabs, then the same idle measurement."""
    urls = SITES[:a.n]
    if a.browser == "firefox":
        Path(prof, "user.js").write_text(FIREFOX_PREFS)
        cmd = ["/Applications/Firefox.app/Contents/MacOS/firefox", "-no-remote", "-profile", prof, *urls]
    else:
        cmd = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", f"--user-data-dir={prof}",
               "--no-first-run", "--no-default-browser-check", *urls]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    try:
        time.sleep(60)  # loads run in parallel
        loaded = time.time()
        fp_loaded = footprint_mb([x.pid for x in tree(proc)])
        time.sleep(max(0, a.idle - a.cpu_window))
        c0, w0 = cpu_seconds(proc), idle_wakeups([x.pid for x in tree(proc)])
        time.sleep(a.cpu_window)
        cpu_pct = (cpu_seconds(proc) - c0) / a.cpu_window * 100
        wakeups_per_s = (idle_wakeups([x.pid for x in tree(proc)]) - w0) / a.cpu_window
        fp_idle = footprint_mb([x.pid for x in tree(proc)])
        out = {"browser": a.browser, "tabs": a.n, "footprint_after_load_mb": fp_loaded,
               "footprint_idle_mb": fp_idle, "idle_cpu_pct": cpu_pct, "idle_wakeups_per_s": wakeups_per_s, "idle_s": time.time() - loaded,
               "procs": len(tree(proc))}
        print(json.dumps(out))
        if a.json:
            a.json.write_text(json.dumps(out, indent=1))
    finally:
        for c in reversed(tree(proc)):
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        shutil.rmtree(prof, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("--idle", type=float, default=300, help="seconds idle before measuring")
    ap.add_argument("--cpu-window", type=float, default=60)
    ap.add_argument("--extra", nargs="*", default=[])
    ap.add_argument("--json", type=Path)
    ap.add_argument("--diag", action="store_true", help="dump about:memory per URL and busy threads")
    ap.add_argument("--browser", choices=["ferrule", "firefox", "chrome"], default="ferrule")
    a = ap.parse_args()
    prof = tempfile.mkdtemp(prefix="tabs-")
    if a.browser != "ferrule":
        return other_browser(a, prof)
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", *a.extra, "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(30)  # first run: content-blocking lists download
        for i, url in enumerate(SITES[:a.n]):
            if i:
                d.new_tab()
            try:
                d.get(url)
            except Exception as e:
                print("load failed", url, e)
        loaded = time.time()
        fp_loaded = footprint_mb([x.pid for x in tree(proc)])
        time.sleep(max(0, a.idle - a.cpu_window))
        c0, w0 = cpu_seconds(proc), idle_wakeups([x.pid for x in tree(proc)])
        time.sleep(a.cpu_window)
        cpu_pct = (cpu_seconds(proc) - c0) / a.cpu_window * 100
        wakeups_per_s = (idle_wakeups([x.pid for x in tree(proc)]) - w0) / a.cpu_window
        fp_idle = footprint_mb([x.pid for x in tree(proc)])
        out = {"browser": "ferrule", "tabs": a.n, "footprint_after_load_mb": fp_loaded, "footprint_idle_mb": fp_idle,
               "idle_cpu_pct": cpu_pct, "idle_wakeups_per_s": wakeups_per_s, "idle_s": time.time() - loaded, "procs": len(tree(proc))}
        print(json.dumps(out))
        if a.diag:
            diagnose(d, p.pid)
        if a.json:
            a.json.write_text(json.dumps(out, indent=1))
    finally:
        for c in reversed(tree(proc)):
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        shutil.rmtree(prof, ignore_errors=True)


if __name__ == "__main__":
    main()
