#!/usr/bin/env python3
"""E2E: a plain <video src> (no MSE) gives its GStreamer pipeline and audio device back when
paused for media_decoder_release_timeout_ms (3 s here) or right away in a hidden tab, and plays
on from the same position afterwards.

  1. Audible video plays 4 s, is paused: threads, footprint and wakeups are taken while the
     pipeline is kept (1 s after pause) and after the release (6 s after pause).
  2. play(): currentTime continues from the paused position (no jump back to 0) and advances.
  3. While paused-and-released, a seek to 40 s followed by play() continues from 40 s.
  4. Silent video playing in a tab that is then hidden: suspended and released; showing the tab
     resumes it near the position it was hidden at.

The fixture server answers range requests (the release needs them). Run from bench/
(needs wd.py, bench.py). With a build that keeps plain pipelines, the release checks fail.

--measure N: instead, open N tabs that each play the fixture (one audible, paused after 3 s;
one muted, playing), switch to a blank tab, wait 20 s and print threads, footprint, CPU and
wakeups over 20 s (GLib keeps idle pipeline threads for ~15 s, hence the wait)."""
import http.server, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import ctypes
import psutil
import wd
from bench import _libproc, footprint_mb, idle_wakeups, thread_names, tree
from tabs import cpu_seconds

HERE = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERRATE_SHELL", HERE.parent / "servo/target/release/servoshell"))
PORT = 7042 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
FIXTURES = next(p for p in (HERE / "fixtures", Path(wd.__file__).resolve().parent / "fixtures")
                if (p / "plain_av60.mp4").exists())
RELEASE_MS = 3000
PAGE = b"""<!doctype html><title>media</title>
<video id=v src=/fixtures/plain_av60.mp4 width=320 height=240></video>
<video id=s src=/fixtures/plain_av60.mp4 width=320 height=240 muted loop></video>
<script>window.errors = []; for (const e of [v, s]) e.onerror = () => errors.push(e.id + ':' + (e.error && e.error.code));</script>"""
served = []


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith("/fixtures/"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE if self.path == "/" else b"<!doctype html>blank")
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
        served.append((time.time(), start))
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


def snapshot(proc, seconds=5):
    pids = [x.pid for x in tree(proc)]
    c0, w0, i0 = cpu_seconds(proc), idle_wakeups(pids), interrupt_wakeups(pids)
    time.sleep(seconds)
    c1, w1, i1 = cpu_seconds(proc), idle_wakeups(pids), interrupt_wakeups(pids)
    names = thread_names(proc.pid)
    return {"threads": len(names),
            "gst_threads": sum(n.startswith(("GstPlay", "queue", "multiqueue", "typefind", "qtdemux",
                                             "avdec", "vtdec", "aqueue", "vqueue")) or "gst" in n.lower()
                               for n in names),
            "audio_io_thread": any("audio" in n.lower() or "AUHAL" in n for n in names),
            "footprint_mb": round(footprint_mb(pids), 1),
            "cpu_pct": round((c1 - c0) / seconds * 100, 2),
            "idle_wakeups_per_s": round((w1 - w0) / seconds, 1),
            "interrupt_wakeups_per_s": round((i1 - i0) / seconds, 1)}


def measure(n):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="mrel-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--window-size=1000x700",
                          "--pref", "media_autoplay_audible_requires_user_activation=false", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        for i in range(n):
            if i:
                d.new_tab()
            d.get(f"http://127.0.0.1:{srv.server_port}/")
            d.js("v.play(); s.play(); setTimeout(() => v.pause(), 3000)")
        time.sleep(4)
        visible = snapshot(proc, 10)
        d.new_tab()
        d.get(f"http://127.0.0.1:{srv.server_port}/blank")
        time.sleep(20)
        pids = [x.pid for x in tree(proc)]
        from bench import context_switches
        s0 = context_switches(pids)
        hidden = snapshot(proc, 20)
        hidden["csw_per_s"] = round((context_switches(pids) - s0) / 20, 1)
    finally:
        for c in reversed(tree(proc)):
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass
        p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"{n} media tabs, last one shown: {visible}")
    print(f"all hidden for 20 s: {hidden}")


def main():
    if "--measure" in sys.argv:
        return measure(int(sys.argv[sys.argv.index("--measure") + 1]))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    prof = tempfile.mkdtemp(prefix="mrel-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--window-size=1000x700",
                          "--pref", "media_autoplay_audible_requires_user_activation=false",
                          "--pref", f"media_decoder_release_timeout_ms={RELEASE_MS}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    r = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(base + "/")
        d.js("v.play()")
        time.sleep(4)
        r["playing"] = snapshot(proc, 3)
        t_pause = d.js("v.pause(); return v.currentTime")
        time.sleep(0.5)
        r["paused_kept"] = snapshot(proc, 2)
        time.sleep(RELEASE_MS / 1000 + 1)
        r["paused_released"] = snapshot(proc, 5)
        n_req = len(served)
        d.js("v.play()")
        time.sleep(0.6)
        t_early = d.js("return v.currentTime")
        time.sleep(2.5)
        t_late = d.js("return v.currentTime")
        r["resume"] = {"paused_at": round(t_pause, 2), "after_0.6s": round(t_early, 2), "after_3.1s": round(t_late, 2),
                       "refetches": [s for _, s in served[n_req:]]}
        d.js("v.pause()")
        time.sleep(RELEASE_MS / 1000 + 1.5)
        d.js("v.currentTime = 40")
        time.sleep(1)
        d.js("v.play()")
        time.sleep(2)
        r["seek_while_released"] = {"t": round(d.js("return v.currentTime"), 2), "paused": d.js("return v.paused")}
        d.js("v.pause()")

        d.js("s.play()")
        time.sleep(3)
        t_hide = d.js("return s.currentTime")
        main_tab = d.handles()[0]
        d.new_tab()
        d.get(base + "/blank")
        time.sleep(2)
        r["hidden_silent"] = snapshot(proc, 5)
        d.switch(main_tab)
        time.sleep(2.5)
        r["silent_resume"] = {"hidden_at": round(t_hide, 2), "after_show": round(d.js("return s.currentTime"), 2),
                              "paused": d.js("return s.paused")}
        r["errors"] = d.js("return errors")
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
    kept, rel, res = r["paused_kept"], r["paused_released"], r["resume"]
    checks = {
        "paused pipeline releases threads": rel["threads"] < kept["threads"] - 3,
        "paused pipeline releases the audio device": kept["audio_io_thread"] and not rel["audio_io_thread"],
        "play resumes from the paused position": res["paused_at"] - 0.3 <= res["after_0.6s"] <= res["paused_at"] + 1.5,
        "playback advances after resume": res["after_3.1s"] > res["after_0.6s"] + 1.5,
        "seek while released lands at the target": 40 <= r["seek_while_released"]["t"] <= 43
                                                   and not r["seek_while_released"]["paused"],
        "hidden silent video resumes where it was": r["silent_resume"]["hidden_at"] - 0.5
                                                   <= r["silent_resume"]["after_show"] <= r["silent_resume"]["hidden_at"] + 5
                                                   and not r["silent_resume"]["paused"],
        "no media errors": not r["errors"],
    }
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
