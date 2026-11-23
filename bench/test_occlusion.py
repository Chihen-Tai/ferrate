#!/usr/bin/env python3
"""E2E: an occluded (here: minimized) window treats its visible tab like a hidden tab.

Phase 1, animated page (rAF moving a box, 100 ms setInterval reporting through fetch):
  - while minimized: document.visibilityState is "hidden", rAF stops, the interval is throttled,
    CPU and wakeups drop;
  - after restoring: "visible" again, rAF and the interval resume within a second.
Phase 2, audible <video src> playing when the window is minimized: it keeps playing (currentTime
advances, the CoreAudio IO thread stays), as in Firefox.

The window is minimized and restored through WebDriver (Minimize Window / Set Window Rect), so
only this test's own window is touched. Occlusion tracking is off under WebDriver by default;
the test turns it on with FERRATE_WINDOW_OCCLUSION=1. Run from bench/ (needs wd.py, bench.py).
Prints the measurements; with a build that has no occlusion handling the checks fail."""
import http.server, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil
import wd
from bench import _libproc, context_switches, idle_wakeups, thread_names, tree
from tabs import cpu_seconds
import ctypes

HERE = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERRATE_SHELL", HERE.parent / "servo/target/release/servoshell"))
PORT = 7041 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
FIXTURES = next(p for p in (HERE / "fixtures", Path(wd.__file__).resolve().parent / "fixtures")
                if (p / "plain_av60.mp4").exists())
WINDOW_S = 10

ANIM = b"""<!doctype html><title>anim</title>
<div id=box style="width:100px;height:100px;background:teal"></div>
<script>
window.log = []; window.frames = 0; let n = 0;
document.addEventListener('visibilitychange', () => log.push(document.visibilityState));
function f() { frames++; box.style.transform = 'translateX(' + (frames % 300) + 'px)'; requestAnimationFrame(f); }
requestAnimationFrame(f);
setInterval(() => fetch('/tick?' + (n++)), 100);
</script>"""
AUDIO = b"""<!doctype html><title>audio</title>
<video id=v src=/fixtures/plain_av60.mp4 loop></video>"""
ticks = []


class H(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/tick"):
            ticks.append(time.time())
        if not self.path.startswith("/fixtures/"):
            body = AUDIO if self.path.startswith("/audio") else ANIM
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
            return
        data = (FIXTURES / self.path.split("/")[-1]).read_bytes()
        start, end = 0, len(data) - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start, end = int(a or 0), int(b) if b else end
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
        self.end_headers()
        try:
            self.wfile.write(data[start:end + 1])
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *a):
        pass


def interrupt_wakeups(pids):
    total = 0
    for pid in pids:
        buf = (ctypes.c_uint64 * 64)()
        if _libproc.proc_pid_rusage(int(pid), 4, ctypes.byref(buf)) == 0:
            total += buf[5]
    return total


def sample(d, proc, seconds):
    pids = [x.pid for x in tree(proc)]
    f0, t0 = d.js("return frames"), time.time()
    c0, w0, i0, s0 = cpu_seconds(proc), idle_wakeups(pids), interrupt_wakeups(pids), context_switches(pids)
    time.sleep(seconds)
    c1, w1, i1, s1 = cpu_seconds(proc), idle_wakeups(pids), interrupt_wakeups(pids), context_switches(pids)
    t1 = time.time()
    return {"raf_per_s": round((d.js("return frames") - f0) / seconds, 1),
            "ticks_per_s": round(sum(t0 <= t < t1 for t in ticks) / seconds, 2),
            "cpu_pct": round((c1 - c0) / seconds * 100, 1),
            "idle_wakeups_per_s": round((w1 - w0) / seconds, 1),
            "interrupt_wakeups_per_s": round((i1 - i0) / seconds, 1),
            "csw_per_s": round((s1 - s0) / seconds, 1)}


def wait_for(d, script, timeout=8):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if d.js(script):
            return round(time.time() - t0, 2)
        time.sleep(0.05)
    return None


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    prof = tempfile.mkdtemp(prefix="occl-")
    env = {"FERRATE_WINDOW_OCCLUSION": "1", **os.environ}  # =0 gives the "before" numbers
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--window-size=1000x700",
                          "--pref", "media_autoplay_audible_requires_user_activation=false", "about:blank"],
                         env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    r = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(base + "/anim")
        time.sleep(3)
        # Other applications' windows can cover this one (that is occlusion too); the
        # comparison needs a visible start.
        if wait_for(d, "return document.visibilityState == 'visible'", 30) is None:
            print("INCONCLUSIVE: the test window is covered by another window")
            sys.exit(2)
        rect = d.cmd("GET", "/window/rect")
        r["visible"] = sample(d, proc, WINDOW_S)
        d.cmd("POST", "/window/minimize", {})
        r["hidden_after_s"] = wait_for(d, "return document.visibilityState == 'hidden'")
        time.sleep(1)
        r["occluded"] = sample(d, proc, WINDOW_S)
        d.cmd("POST", "/window/rect", rect)
        r["visible_after_s"] = wait_for(d, "return document.visibilityState == 'visible'")
        f0 = d.js("return frames")
        r["raf_after_s"] = wait_for(d, f"return frames > {f0} + 5")
        r["log"] = d.js("return log")

        d.get(base + "/audio")
        d.js("v.play()")
        wait_for(d, "return v.currentTime > 1", 15)
        d.cmd("POST", "/window/minimize", {})
        wait_for(d, "return document.visibilityState == 'hidden'")
        a = d.js("return v.currentTime")
        time.sleep(4)
        b = d.js("return v.currentTime")
        r["audio_occluded"] = {"advanced": round(b - a, 2), "paused": d.js("return v.paused"),
                               "audio_thread": any("audio" in n.lower() or "AUHAL" in n
                                                   for n in thread_names(p.pid))}
        d.cmd("POST", "/window/rect", rect)
    finally:
        for c in reversed(tree(proc)):
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    for k, v in r.items():
        print(f"{k}: {v}")
    vis, occ = r["visible"], r["occluded"]
    checks = {
        "occluded window reports visibilityState hidden": r["hidden_after_s"] is not None,
        "rAF stops while occluded": occ["raf_per_s"] == 0 and vis["raf_per_s"] > 20,
        "timers are throttled while occluded": occ["ticks_per_s"] <= 1.1 and vis["ticks_per_s"] >= 7,
        "CPU drops while occluded": occ["cpu_pct"] < vis["cpu_pct"] * 0.5,
        "visible again within 1 s of restore": (r["visible_after_s"] or 99) < 1,
        "rAF resumes within 1 s of restore": (r["raf_after_s"] or 99) < 1,
        "visibilitychange fired hidden then visible": r["log"][:2] == ["hidden", "visible"],
        "audible video keeps playing while occluded":
            r["audio_occluded"]["advanced"] > 3 and not r["audio_occluded"]["paused"]
            and r["audio_occluded"]["audio_thread"],
    }
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
