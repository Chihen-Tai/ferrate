#!/usr/bin/env python3
"""E2E (network): YouTube keeps playing, audio included, while its window is minimized, and
plays on with frames after the window is restored. Occlusion tracking is forced on
(FERRATE_WINDOW_OCCLUSION=1). Run from bench/ (needs test_youtube.py, wd.py, bench.py)."""
import os, shutil, subprocess, sys, tempfile, time
import psutil
import wd
from bench import thread_names, tree
import test_youtube as yt

PORT = 7043 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))


def main():
    prof = tempfile.mkdtemp(prefix="yt-occl-")
    env = {"FERRATE_WINDOW_OCCLUSION": "1", **os.environ}
    p = subprocess.Popen([str(yt.SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--window-size=1600x1000",
                          "about:blank"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = psutil.Process(p.pid)
    r = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get("about:blank")
        for _ in range(300):
            if d.js("return document.visibilityState") == "visible":
                break
            time.sleep(0.1)
        else:
            print("INCONCLUSIVE: the test window is covered by another window")
            sys.exit(2)
        r["start"] = yt.start_playback(d)
        time.sleep(5)
        rect = d.cmd("GET", "/window/rect")
        a = yt.state(d)
        d.cmd("POST", "/window/minimize", {})
        for _ in range(80):
            if d.js("return document.visibilityState") == "hidden":
                break
            time.sleep(0.1)
        r["visibility_occluded"] = d.js("return document.visibilityState")
        o0 = yt.state(d)
        time.sleep(10)
        o1 = yt.state(d)
        r["occluded"] = {"advanced": round(o1.get("t", 0) - o0.get("t", 0), 2), "paused": o1.get("paused"),
                         "muted": o1.get("muted"), "error": o1.get("error"),
                         "audio_thread": any("audio" in n.lower() or "AUHAL" in n for n in thread_names(p.pid))}
        d.cmd("POST", "/window/rect", rect)
        for _ in range(50):
            if d.js("return document.visibilityState") == "visible":
                break
            time.sleep(0.1)
        time.sleep(1)
        b0 = yt.state(d)
        time.sleep(4)
        b1 = yt.state(d)
        r["restored"] = {"visibility": d.js("return document.visibilityState"),
                         "advanced": round(b1.get("t", 0) - b0.get("t", 0), 2),
                         "frames": b1.get("frames", -1) - b0.get("frames", -1)}
        r["before_occlusion_t"] = round(a.get("t", 0), 2)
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
    occ, res = r["occluded"], r["restored"]
    checks = {
        "plays before occlusion": r["start"].get("t", 0) > 0.5 and not r["start"].get("error"),
        "occluded tab is hidden": r["visibility_occluded"] == "hidden",
        "keeps playing audio while occluded": occ["advanced"] >= 8 and not occ["paused"] and not occ["muted"]
                                              and occ["audio_thread"] and not occ["error"],
        "plays with frames after restore": res["visibility"] == "visible" and res["advanced"] >= 3 and res["frames"] > 30,
    }
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
