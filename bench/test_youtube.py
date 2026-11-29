#!/usr/bin/env python3
"""E2E (network): YouTube plays through Media Source Extensions.

Opens https://www.youtube.com/watch?v=aqz-KE-bpKQ, clicks play like a user would, and checks:
  - MediaSource exists, no error overlay, readyState >= 3, currentTime advances over 10 s;
  - seeking to 120 s continues from there; pause holds the position; play resumes;
  - which codecs and resolution YouTube picked, and whether there is an audio stream.

--measure also prints the cost of 60 s of 1080p playback (CPU %, footprint) and the idle
wakeups of the paused tab with the decoders kept vs. released.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
import psutil
import wd
import ctypes
from bench import _libproc, busiest_threads, footprint_mb, idle_wakeups, thread_names
from bench import tree
from tabs import cpu_seconds

ROOT = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERRATE_SHELL", ROOT.parent / "servo/target/release/servoshell"))
PORT = 7033 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"

STATE = """
const v = document.querySelector('video.html5-main-video') || document.querySelector('video');
const err = document.querySelector('.ytp-error');
const p = document.getElementById('movie_player');
let stats = null;
try { stats = p && p.getStatsForNerds && p.getStatsForNerds(); } catch (e) {}
return {
  mse: typeof MediaSource,
  has_video: !!v,
  t: v ? v.currentTime : -1,
  rs: v ? v.readyState : -1,
  paused: v ? v.paused : null,
  muted: v ? v.muted : null,
  w: v ? v.videoWidth : 0, h: v ? v.videoHeight : 0,
  src: v ? v.src.slice(0, 40) : '',
  error: err && getComputedStyle(err).display !== 'none' ? err.innerText.slice(0, 120) : null,
  codecs: stats && stats.codecs, resolution: stats && stats.resolution,
  frames: v && v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality().totalVideoFrames : -1,
};
"""


def interrupt_wakeups(pids):
    """ri_interrupt_wkups: unlike package idle wakeups, still counted while other work keeps
    the CPU package busy."""
    total = 0
    for pid in pids:
        buf = (ctypes.c_uint64 * 64)()
        if _libproc.proc_pid_rusage(int(pid), 4, ctypes.byref(buf)) == 0:
            total += buf[5]
    return total


def state(d):
    return d.js(STATE) or {}


def click(d, css):
    try:
        el = d.cmd("POST", "/element", {"using": "css selector", "value": css})
        eid = next(iter(el.values()))
        d.cmd("POST", f"/element/{eid}/click", {})
        return True
    except Exception:
        return False


def launch(extra_prefs=()):
    prof = tempfile.mkdtemp(prefix="yt-")
    args = [str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--window-size=1600x1000"]
    for pref in extra_prefs:
        args += ["--pref", pref]
    p = subprocess.Popen(args + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return p, prof


def start_playback(d):
    d.timeouts(60000)
    d.get(URL)
    for _ in range(60):
        s = state(d)
        if s.get("has_video") and s.get("src"):
            break
        time.sleep(1)
    time.sleep(3)
    s = state(d)
    if s.get("paused") or s.get("t", 0) <= 0:
        click(d, ".ytp-large-play-button") or click(d, "video")
    for _ in range(30):
        s = state(d)
        if s.get("t", 0) > 0.5 or s.get("error"):
            break
        time.sleep(1)
    return s


def wait_seeked(d, target, timeout=20):
    for _ in range(timeout * 2):
        s = state(d)
        if s.get("t", 0) >= target - 1 and s.get("rs", 0) >= 3:
            return s
        time.sleep(0.5)
    return state(d)


def functional(d, p):
    r = {}
    s = start_playback(d)
    r["start"] = s
    t0 = s.get("t", 0)
    time.sleep(10)
    s = state(d)
    r["after10s"] = s
    r["advanced"] = s.get("t", 0) - t0
    # Audio can keep currentTime moving while the picture is frozen; count decoded frames too.
    r["frames"] = s.get("frames", -1) - r["start"].get("frames", -1)
    d.js("document.querySelector('video').currentTime = 120")
    wait_seeked(d, 120)
    s1 = state(d)
    time.sleep(4)
    s2 = state(d)
    r["seek"] = [round(s1.get("t", 0), 2), round(s2.get("t", 0), 2)]
    d.js("document.querySelector('video').pause()")
    time.sleep(1)
    a = state(d).get("t", 0)
    time.sleep(3)
    b = state(d).get("t", 0)
    r["pause"] = [round(a, 2), round(b, 2)]
    d.js("document.querySelector('video').play()")
    time.sleep(4)
    f0 = state(d).get("frames", -1)
    r["resume"] = round(state(d).get("t", 0), 2)
    time.sleep(2)
    r["frames_after_resume"] = state(d).get("frames", -1) - f0
    r["audio_thread"] = any("audio" in n.lower() or "AUHAL" in n for n in thread_names(p.pid))
    ok = (s.get("mse") == "function" and not s.get("error") and r["advanced"] >= 8
          and s.get("rs", 0) >= 3 and 119 <= r["seek"][0] and r["seek"][1] > r["seek"][0] + 2
          and abs(r["pause"][1] - r["pause"][0]) < 0.1 and r["resume"] > r["pause"][1] + 2
          and r["frames"] > 100 and r["frames_after_resume"] > 20)
    return ok, r


def measure(d, p):
    proc = psutil.Process(p.pid)
    m = {}
    start_playback(d)
    d.js("const p = document.getElementById('movie_player');"
         "p.setPlaybackQualityRange && p.setPlaybackQualityRange('hd1080', 'hd1080');")
    time.sleep(15)
    m["quality"] = state(d)
    pids = [x.pid for x in tree(proc)]
    c0, w0, i0 = cpu_seconds(proc), idle_wakeups(pids), interrupt_wakeups(pids)
    time.sleep(60)
    c1, w1, i1 = cpu_seconds(proc), idle_wakeups(pids), interrupt_wakeups(pids)
    m["playing_cpu_pct"] = round((c1 - c0) / 60 * 100, 1)
    m["playing_idle_wakeups_per_s"] = round((w1 - w0) / 60, 1)
    m["playing_interrupt_wakeups_per_s"] = round((i1 - i0) / 60, 1)
    m["playing_footprint_mb"] = round(footprint_mb([x.pid for x in tree(proc)]))
    m["playing_threads"] = busiest_threads(p.pid, seconds=5, top=8)
    m["end_state"] = state(d)
    return m


def paused_wakeups(d, p, settle):
    proc = psutil.Process(p.pid)
    start_playback(d)
    time.sleep(5)
    d.js("document.querySelector('video').pause()")
    time.sleep(settle)
    pids = [x.pid for x in tree(proc)]
    w0, i0, c0 = idle_wakeups(pids), interrupt_wakeups(pids), cpu_seconds(proc)
    time.sleep(30)
    w1, i1, c1 = idle_wakeups(pids), interrupt_wakeups(pids), cpu_seconds(proc)
    return {"idle_wakeups_per_s": round((w1 - w0) / 30, 1),
            "interrupt_wakeups_per_s": round((i1 - i0) / 30, 1),
            "cpu_pct": round((c1 - c0) / 30 * 100, 2),
            "threads": len(thread_names(p.pid)),
            "footprint_mb": round(footprint_mb([x.pid for x in tree(proc)]))}


RESULT = "ytd-video-renderer a#thumbnail, yt-lockup-view-model a[href*='/watch?v=']"


def from_search(d):
    """Search results render and a clicked result plays: the path a user takes. The results column
    used to stay hidden (no document.all, so YouTube's sanitizer hid it)."""
    r = {}
    d.get("https://www.youtube.com/results?search_query=big+buck+bunny")
    for _ in range(30):
        r["results_visible"] = d.js("const a=document.querySelector(\"" + RESULT + "\");"
                                    "return !!a && a.getBoundingClientRect().width > 0")
        if r["results_visible"]:
            break
        time.sleep(1)
    r["layout"] = d.js("return document.querySelector('ytd-video-renderer') ? 'ytd-video-renderer'"
                       " : document.querySelector('yt-lockup-view-model') ? 'yt-lockup-view-model' : 'none'")
    if not r["results_visible"]:
        return False, r
    r["clicked"] = click(d, RESULT)
    s = {}
    # Up to 60 s: under heavy machine load YouTube's player takes longer to start.
    for _ in range(60):
        time.sleep(1)
        s = state(d)
        if s.get("t", 0) > 3:
            break
    r["after_click"] = {k: s.get(k) for k in ("t", "rs", "paused", "error", "frames")}
    ok = r["clicked"] and s.get("t", 0) > 3 and not s.get("error") and s.get("frames", 0) > 60
    return ok, r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--measure", action="store_true")
    args = ap.parse_args()

    p, prof = launch()
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        ok, r = functional(d, p)
        print(json.dumps(r, indent=1))
        search_ok, sr = from_search(d)
        print("search:", json.dumps(sr))
        print(("PASS" if search_ok else "FAIL") + " search results render and a clicked result plays")
        ok = ok and search_ok
        if args.measure:
            d.get("about:blank")
            print(json.dumps({"1080p": measure(d, p)}, indent=1))
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)

    if args.measure:
        for label, prefs, settle in (("paused, decoders kept", ["media_decoder_release_timeout_ms=100000000"], 10),
                                     ("paused, decoders released", ["media_decoder_release_timeout_ms=2000"], 10)):
            p, prof = launch(prefs)
            try:
                d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
                print(label, json.dumps(paused_wakeups(d, p, settle)))
            finally:
                p.kill(); p.wait()
                shutil.rmtree(prof, ignore_errors=True)

    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
