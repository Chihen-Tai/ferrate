#!/usr/bin/env python3
"""Idle wakeups/s caused by each site alone, loaded then hidden behind a blank tab."""
import os, json, subprocess, sys, tempfile, time
import wd
from bench import idle_wakeups, busiest_threads
from tabs import SITES, SHELL, PORT

out = {}
for url in SITES:
    p = subprocess.Popen([str(SHELL), "--config-dir", tempfile.mkdtemp(), f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.timeouts(30000)
        try:
            d.get(url)
        except Exception:
            pass
        d.new_tab(); d.get("about:blank")
        time.sleep(20)
        w = idle_wakeups([p.pid]); time.sleep(15)
        rate = (idle_wakeups([p.pid]) - w) / 15
        out[url] = {"wakeups_per_s": round(rate, 1), "threads": busiest_threads(p.pid, 5)[:4]}
        print(f"{rate:7.1f}/s  {url}  {out[url]['threads']}", flush=True)
    finally:
        p.kill(); p.wait()
json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else "/dev/null", "w"), indent=1)
