#!/usr/bin/env python3
"""Open N real sites in tabs via WebDriver, idle, then report footprint and idle CPU."""
import os, argparse, json, shutil, subprocess, tempfile, time
from pathlib import Path
import psutil
import wd
from bench import FIREFOX_PREFS, context_switches, footprint_mb, idle_wakeups, launch_bundle, tree

SITES = [
    "https://www.bbc.com/news", "https://www.youtube.com/", "https://github.com/servo/servo",
    "https://en.wikipedia.org/wiki/Rust_(programming_language)", "https://www.reddit.com/r/rust/",
    "https://news.ycombinator.com/", "https://www.theguardian.com/international", "https://stackoverflow.com/questions",
    "https://www.nytimes.com/", "https://www.amazon.com/", "https://x.com/", "https://www.cnn.com/",
    "https://developer.mozilla.org/en-US/", "https://www.twitch.tv/", "https://www.imdb.com/",
    "https://www.espn.com/", "https://www.weather.com/", "https://www.ebay.com/",
    "https://www.npr.org/", "https://medium.com/",
]
PORT = 7015 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))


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
    from collections import Counter
    from bench import busiest_threads, thread_names
    names = Counter(re.sub(r"[\d#]+$", "", n) or "?" for n in thread_names(pid))
    print(f"threads: {sum(names.values())}", dict(names.most_common()))
    print("busiest threads (% of one core over 10 s):")
    for pct, name in busiest_threads(pid):
        print(f"  {pct:6.1f}  {name}")
    d.new_tab()
    d.get("about:memory")
    d.js("window.__mem = null; navigator.servo.reportMemory().then(c => window.__mem = c)")
    raw = None
    for _ in range(150):
        time.sleep(2)
        raw = d.js("return window.__mem")
        if raw:
            break
    if not raw:
        print("about:memory: no report")
        return None
    procs = json.loads(raw)
    print(memory_summary(procs))
    return procs


def memory_summary(procs):
    """Explicit heap by component (URL prefixes folded into one 'url(...)' bucket), plus per-URL totals."""
    import re
    from collections import Counter
    by_comp, by_url, other = Counter(), Counter(), Counter()
    for proc in procs:
        for r in proc["reports"]:
            path, size = r["path"], r["size"]
            if not r["kind"].startswith("Explicit"):
                other["/".join(path)] += size
                continue
            if path[0].startswith("url("):
                by_url[path[0][4:-1][:90]] += size
                by_comp["url/" + "/".join(re.sub(r"\(.*", "", p) for p in path[1:3])] += size
            else:
                by_comp["/".join(path[:2])] += size
    mib = lambda c: "\n".join(f"  {v / 2**20:9.1f}  {k}" for k, v in c.most_common() if v >= 2**19)
    return (f"explicit by component (MiB, total {sum(by_comp.values()) / 2**20:.0f}):\n{mib(by_comp)}\n"
            f"explicit by url (MiB):\n{mib(by_url)}\nother (MiB):\n{mib(other)}")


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
        pids = lambda: [x.pid for x in tree(proc)]
        c0, w0, s0 = cpu_seconds(proc), idle_wakeups(pids()), context_switches(pids())
        time.sleep(a.cpu_window)
        cpu_pct = (cpu_seconds(proc) - c0) / a.cpu_window * 100
        wakeups_per_s = (idle_wakeups(pids()) - w0) / a.cpu_window
        csw_per_s = (context_switches(pids()) - s0) / a.cpu_window
        fp_idle = footprint_mb([x.pid for x in tree(proc)])
        out = {"browser": a.browser, "tabs": a.n, "footprint_after_load_mb": fp_loaded,
               "footprint_idle_mb": fp_idle, "idle_cpu_pct": cpu_pct, "idle_wakeups_per_s": wakeups_per_s, "context_switches_per_s": csw_per_s,
               "load": os.getloadavg()[0], "idle_s": time.time() - loaded,
               "procs": len(tree(proc)), "threads": sum(x.num_threads() for x in tree(proc))}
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
    ap.add_argument("--env", nargs="*", default=[], help="KEY=VALUE for Ferrate (bundle launch)")
    ap.add_argument("--browser", choices=["ferrate", "firefox", "chrome"], default="ferrate")
    ap.add_argument("--bundle", action="store_true",
                    help="start Ferrate through LaunchServices as an app bundle, as users do (App Nap opt-out applies)")
    a, unknown = ap.parse_known_args()
    a.extra += unknown  # e.g. --extra --unload-tabs-after=0
    prof = tempfile.mkdtemp(prefix="tabs-")
    if a.browser != "ferrate":
        return other_browser(a, prof)
    args = ["--config-dir", prof, f"--webdriver={PORT}", *a.extra, "about:blank"]
    if a.bundle:
        proc = launch_bundle(SHELL, args, a.env)
        p = proc
    else:
        p = subprocess.Popen([str(SHELL), *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        pids = lambda: [x.pid for x in tree(proc)]
        c0, w0, s0 = cpu_seconds(proc), idle_wakeups(pids()), context_switches(pids())
        time.sleep(a.cpu_window)
        cpu_pct = (cpu_seconds(proc) - c0) / a.cpu_window * 100
        wakeups_per_s = (idle_wakeups(pids()) - w0) / a.cpu_window
        csw_per_s = (context_switches(pids()) - s0) / a.cpu_window
        fp_idle = footprint_mb([x.pid for x in tree(proc)])
        out = {"browser": "ferrate", "tabs": a.n, "footprint_after_load_mb": fp_loaded, "footprint_idle_mb": fp_idle,
               "idle_cpu_pct": cpu_pct, "idle_wakeups_per_s": wakeups_per_s, "context_switches_per_s": csw_per_s,
               "load": os.getloadavg()[0], "idle_s": time.time() - loaded, "procs": len(tree(proc)),
               "threads": sum(x.num_threads() for x in tree(proc))}
        print(json.dumps(out))
        if a.diag:
            procs = diagnose(d, p.pid)
            if procs and a.json:
                a.json.with_suffix(".memory.json").write_text(json.dumps(procs))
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
