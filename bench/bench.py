#!/usr/bin/env python3
"""Cold-start and idle-memory benchmark: ferrate (servoshell) vs Firefox vs Chrome.

startup_ms: process spawn -> `load` event of a local page reported back over HTTP.
footprint_mb (macOS phys_footprint) / rss_mb: summed over the whole process tree after `--settle` seconds.
"""
import ctypes, argparse, http.server, json, os, re, shutil, statistics, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil

ROOT = Path(__file__).resolve().parent
BROWSERS = {
    "ferrate": lambda url, prof: [os.environ.get("FERRATE_SHELL", str(ROOT.parent / "servo/target/release/servoshell")), "--config-dir", prof, url],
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


BUNDLE_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>CFBundleExecutable</key><string>servoshell</string>
<key>CFBundleIdentifier</key><string>org.ferrate.bench</string><key>CFBundleName</key><string>FerrateBench</string>
<key>CFBundlePackageType</key><string>APPL</string><key>NSHighResolutionCapable</key><true/></dict></plist>"""


def launch_bundle(shell, args, env=()):
    """Start servoshell the way Ferrate.app starts: through LaunchServices with a bundle identity.
    App defaults (the App Nap opt-out) only apply to bundled launches; a bare binary started by a
    background process gets App Nap ~30 s in. `args` must contain a unique --config-dir.
    Returns the psutil.Process of the browser."""
    app = Path(tempfile.mkdtemp(prefix="ferrate-app-")) / "FerrateBench.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    exe = Path(shell).resolve()
    (app / "Contents/MacOS/servoshell").symlink_to(exe)
    (app / "Contents/MacOS/lib").symlink_to(exe.parent / "lib")
    (app / "Contents/Info.plist").write_text(BUNDLE_PLIST)
    env = [*env, *os.environ.get("FERRATE_BUNDLE_ENV", "").split()]  # e.g. _RJEM_MALLOC_CONF=narenas:40
    subprocess.run(["open", "-n", *(x for e in env for x in ("--env", e)), "-a", str(app), "--args", *args], check=True)
    key = args[args.index("--config-dir") + 1]
    for _ in range(200):
        for proc in psutil.process_iter(["cmdline"]):
            if key in (proc.info["cmdline"] or []):
                return proc
        time.sleep(0.05)
    raise RuntimeError("bundled servoshell did not start")


def tree(proc):
    try:
        return [proc] + proc.children(recursive=True)
    except psutil.NoSuchProcess:
        return []


_libproc = ctypes.CDLL("/usr/lib/libproc.dylib")


def rusage(pid):
    """proc_pid_rusage(RUSAGE_INFO_V4): no task port needed, works for same-user processes."""
    buf = (ctypes.c_uint64 * 64)()
    if _libproc.proc_pid_rusage(int(pid), 4, ctypes.byref(buf)) != 0:
        return None
    # After the 16-byte uuid: user, system, pkg_idle_wkups, interrupt_wkups, pageins, wired,
    # resident, phys_footprint.
    return {"idle_wakeups": buf[4], "phys_footprint": buf[9]}


def footprint_mb(pids):
    """macOS phys_footprint (Activity Monitor's "Memory"), summed over pids."""
    return sum((r or {}).get("phys_footprint", 0) for r in map(rusage, pids)) / 2**20


def thread_names(pid):
    """Names of a process's threads via proc_pidinfo (no task port, unlike `sample`)."""
    ids = (ctypes.c_uint64 * 4096)()
    n = _libproc.proc_pidinfo(int(pid), 28, 0, ctypes.byref(ids), ctypes.sizeof(ids))  # LISTTHREADIDS
    names = []
    info = ctypes.create_string_buffer(112)  # struct proc_threadinfo
    for tid in ids[:max(n, 0) // 8]:
        if _libproc.proc_pidinfo(int(pid), 15, ctypes.c_uint64(tid), info, 112) == 112:  # THREADID64INFO
            names.append(info.raw[48:112].split(b"\0")[0].decode(errors="replace"))
    return names


def thread_cpu(pid):
    """{(tid, name): cpu seconds} via proc_pidinfo."""
    ids = (ctypes.c_uint64 * 4096)()
    n = _libproc.proc_pidinfo(int(pid), 28, 0, ctypes.byref(ids), ctypes.sizeof(ids))
    out = {}
    info = ctypes.create_string_buffer(112)
    for tid in ids[:max(n, 0) // 8]:
        if _libproc.proc_pidinfo(int(pid), 15, ctypes.c_uint64(tid), info, 112) == 112:
            user, system = ctypes.c_uint64.from_buffer_copy(info.raw[0:8]).value, \
                ctypes.c_uint64.from_buffer_copy(info.raw[8:16]).value
            name = info.raw[48:112].split(b"\0")[0].decode(errors="replace")
            out[(tid, name)] = (user + system) / 1e9
    return out


def busiest_threads(pid, seconds=10, top=12):
    a = thread_cpu(pid)
    time.sleep(seconds)
    b = thread_cpu(pid)
    rows = sorted(((b[k] - a.get(k, 0)) / seconds * 100, k[1] or f"tid {k[0]}") for k in b)
    return [(round(pct, 1), name) for pct, name in reversed(rows[-top:]) if pct > 0.1]


def context_switches(pids):
    """Context switches summed over pids (proc_taskinfo.pti_csw). Unlike idle_wakeups, which only
    counts wakeups that bring an idle CPU package out of idle (and reads ~0 on a loaded machine),
    this does not depend on what else is running."""
    total = 0
    buf = ctypes.create_string_buffer(96)
    for pid in pids:
        if _libproc.proc_pidinfo(int(pid), 4, 0, buf, 96) == 96:  # PROC_PIDTASKINFO
            total += int.from_bytes(buf.raw[80:84], "little")
    return total


def idle_wakeups(pids):
    return sum((r or {}).get("idle_wakeups", 0) for r in map(rusage, pids))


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
