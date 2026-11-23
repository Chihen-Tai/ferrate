#!/usr/bin/env python3
"""Energy of a browser's process tree, without root (no powermetrics).

Scenarios:
  youtube  YouTube 1080p playback for --duration seconds (default 600; the spec's hour is 3600).
  browse   load N sites in one tab and scroll each for an equal share of M minutes.

Per process (summed over the browser's tree, processes that come and go included):
  cpu_energy_j   proc_pid_rusage(RUSAGE_INFO_V6).ri_energy_nj: the kernel's CPU energy estimate.
  billed_energy  ri_billed_energy: energy other tasks spent on this one's behalf (vouchers), kernel units.
  cpu_pct, interrupt and package-idle wakeups/s, mean footprint.
System-wide: IOReport "Energy Model" / "GPU Energy" (nJ), with a no-browser baseline measured first.
The other Energy Model channels (CPU, VDEC, DRAM, display) read 0 without root on this macOS, so video
decode on the media engine and WindowServer compositing are not counted per browser.

Usage: power.py youtube --browser ferrate firefox chrome [--duration 600] [--rounds 1] [--json out.json]
"""
import argparse, base64, ctypes, json, os, shutil, socket, statistics, struct, subprocess, tempfile, time, urllib.request
from pathlib import Path
import psutil
import wd
from bench import FIREFOX_PREFS, launch_bundle, tree

ROOT = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERRATE_SHELL", ROOT.parent / "servo/target/release/servoshell"))
OFF = int(os.environ.get("FERRATE_PORT_OFFSET", 0))
YT = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
SITES = [
    "https://en.wikipedia.org/wiki/Rust_(programming_language)", "https://www.bbc.com/news", "https://github.com/servo/servo",
    "https://news.ycombinator.com/", "https://www.theguardian.com/international", "https://developer.mozilla.org/en-US/",
    "https://www.nytimes.com/", "https://www.amazon.com/", "https://www.npr.org/", "https://www.imdb.com/",
    "https://stackoverflow.com/questions", "https://www.espn.com/",
]
W, H = 1600, 1000

_libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
_libc = ctypes.CDLL(None)
_tb = (ctypes.c_uint32 * 2)()
_libc.mach_timebase_info(_tb)
TICK_NS = _tb[0] / _tb[1]


def proc_counters(pid):
    buf = (ctypes.c_uint64 * 64)()
    if _libproc.proc_pid_rusage(int(pid), 6, ctypes.byref(buf)) != 0:
        return None
    c = {"cpu_s": (buf[2] + buf[3]) * TICK_NS / 1e9, "idle_wakeups": buf[4], "interrupt_wakeups": buf[5],
         "cpu_energy_j": buf[42] / 1e9, "billed_energy": buf[33]}
    # TASK_POWER_INFO_V2 (task_name_for_pid works for same-user processes) has a per-task GPU
    # time, but it reads 0 for every process on Apple Silicon, so it is not collected.
    return c


class GpuEnergy:
    """System-wide GPU energy (IOReport Energy Model, readable without root)."""

    def __init__(self):
        V = ctypes.c_void_p
        cf = self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        io = self.io = ctypes.CDLL("/usr/lib/libIOReport.dylib")
        cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = V, [V, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFDictionaryGetValue.restype, cf.CFDictionaryGetValue.argtypes = V, [V, V]
        cf.CFArrayGetCount.restype, cf.CFArrayGetCount.argtypes = ctypes.c_long, [V]
        cf.CFArrayGetValueAtIndex.restype, cf.CFArrayGetValueAtIndex.argtypes = V, [V, ctypes.c_long]
        cf.CFStringGetCString.argtypes = [V, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFRelease.argtypes = [V]
        io.IOReportCopyChannelsInGroup.restype = V
        io.IOReportCopyChannelsInGroup.argtypes = [V, V, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64]
        io.IOReportCreateSubscription.restype = V
        io.IOReportCreateSubscription.argtypes = [V, V, ctypes.POINTER(V), ctypes.c_uint64, V]
        io.IOReportCreateSamples.restype, io.IOReportCreateSamples.argtypes = V, [V, V, V]
        io.IOReportCreateSamplesDelta.restype, io.IOReportCreateSamplesDelta.argtypes = V, [V, V, V]
        io.IOReportChannelGetChannelName.restype, io.IOReportChannelGetChannelName.argtypes = V, [V]
        io.IOReportSimpleGetIntegerValue.restype, io.IOReportSimpleGetIntegerValue.argtypes = ctypes.c_int64, [V, V]
        self.s = lambda x: cf.CFStringCreateWithCString(None, x.encode(), 0x08000100)
        chans = io.IOReportCopyChannelsInGroup(self.s("Energy Model"), None, 0, 0, 0)
        self.sub_ch = V()
        self.sub = io.IOReportCreateSubscription(None, chans, ctypes.byref(self.sub_ch), 0, None)

    def sample(self):
        return self.io.IOReportCreateSamples(self.sub, self.sub_ch, None)

    def joules(self, a, b):
        d = self.io.IOReportCreateSamplesDelta(a, b, None)
        arr = self.cf.CFDictionaryGetValue(d, self.s("IOReportChannels"))
        buf = ctypes.create_string_buffer(64)
        for i in range(self.cf.CFArrayGetCount(arr)):
            ch = self.cf.CFArrayGetValueAtIndex(arr, i)
            self.cf.CFStringGetCString(self.io.IOReportChannelGetChannelName(ch), buf, 64, 0x08000100)
            if buf.value == b"GPU Energy":
                return self.io.IOReportSimpleGetIntegerValue(ch, None) / 1e9
        return float("nan")


class Meter:
    """Counters over a process tree; a process that starts mid-run counts from zero."""

    def __init__(self, root, gpu):
        self.root, self.gpu = root, gpu
        self.first, self.last, self.fp = {}, {}, []
        self.t0, self.g0 = time.time(), gpu.sample()
        self.poll(initial=True)

    def poll(self, initial=False):
        from bench import footprint_mb
        pids = [p.pid for p in tree(self.root)]
        for pid in pids:
            c = proc_counters(pid)
            if c is None:
                continue
            if pid not in self.first:
                self.first[pid] = c if initial else dict.fromkeys(c, 0)
            self.last[pid] = c
        self.fp.append(footprint_mb(pids))

    def result(self):
        self.poll()
        dt = time.time() - self.t0
        tot = {k: sum(self.last[p][k] - self.first[p][k] for p in self.last) for k in next(iter(self.last.values()))}
        return {"seconds": round(dt, 1), "cpu_energy_j": round(tot["cpu_energy_j"], 1),
                "cpu_power_w": round(tot["cpu_energy_j"] / dt, 3), "billed_energy": tot["billed_energy"],
                "system_gpu_energy_j": round(self.gpu.joules(self.g0, self.gpu.sample()), 1),
                "cpu_pct": round(tot["cpu_s"] / dt * 100, 1),
                "interrupt_wakeups_per_s": round(tot["interrupt_wakeups"] / dt, 1),
                "idle_wakeups_per_s": round(tot["idle_wakeups"] / dt, 1),
                "footprint_mean_mb": round(statistics.mean(self.fp)), "procs_seen": len(self.last),
                "load": round(os.getloadavg()[0], 1)}


class CDP:
    """Just enough Chrome DevTools Protocol over a hand-rolled WebSocket (stdlib only)."""

    def __init__(self, port, timeout=30):
        deadline = time.time() + timeout
        while True:
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                ws = next(p["webSocketDebuggerUrl"] for p in pages if p["type"] == "page")
                break
            except (OSError, StopIteration):
                if time.time() > deadline:
                    raise
                time.sleep(0.3)
        host, path = ws[len("ws://"):].split("/", 1)
        h, p = host.split(":")
        self.sock = socket.create_connection((h, int(p)))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        self.f = self.sock.makefile("rb")
        while self.f.readline() not in (b"\r\n", b""):
            pass
        self.id = 0

    def _send(self, text):
        data, mask = text.encode(), os.urandom(4)
        n = len(data)
        hdr = struct.pack("!BB", 0x81, 0x80 | n) if n < 126 else (
            struct.pack("!BBH", 0x81, 0x80 | 126, n) if n < 65536 else struct.pack("!BBQ", 0x81, 0x80 | 127, n))
        self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self):
        b0, b1 = self.f.read(2)
        n = b1 & 0x7F
        n = struct.unpack("!H", self.f.read(2))[0] if n == 126 else struct.unpack("!Q", self.f.read(8))[0] if n == 127 else n
        return json.loads(self.f.read(n))

    def cmd(self, method, params=None):
        self.id += 1
        self._send(json.dumps({"id": self.id, "method": method, "params": params or {}}))
        while True:
            m = self._recv()
            if m.get("id") == self.id:
                return m.get("result", {})

    def get(self, url):
        self.cmd("Page.navigate", {"url": url})
        for _ in range(60):
            time.sleep(0.5)
            if self.js("return document.readyState") == "complete":
                break

    def js(self, body):
        r = self.cmd("Runtime.evaluate", {"expression": f"(function(){{{body}}})()", "returnByValue": True})
        return r.get("result", {}).get("value")


def launch(browser, prof):
    """Start a browser with autoplay allowed and a WxH window; returns (psutil.Process, driver)."""
    if browser == "ferrate":
        port = 7041 + OFF
        args = ["--config-dir", prof, f"--webdriver={port}", f"--window-size={W}x{H}",
                "--pref", "media_autoplay_audible_requires_user_activation=false", "about:blank"]
        proc = launch_bundle(SHELL, args)
        d = wd.WebDriver(f"http://127.0.0.1:{port}")
        d.timeouts(30000)
        return proc, d
    if browser == "firefox":
        import compat
        compat.W, compat.H = W, H
        Path(prof, "user.js").write_text(FIREFOX_PREFS + 'user_pref("marionette.port", 0);\n'
                                         'user_pref("media.autoplay.default", 0);\n'
                                         'user_pref("media.suspend-background-video.enabled", false);\n')
        # Render even when macOS reports the window occluded (screen locked, other windows on top);
        # Ferrate has no occlusion tracking, so this keeps the comparison like for like.
        p = subprocess.Popen(["/Applications/Firefox.app/Contents/MacOS/firefox", "--marionette", "-no-remote",
                              "-profile", prof, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={**os.environ, "MOZ_WINDOW_OCCLUSION": "0"})
        d = compat.Marionette(prof)
        d.timeouts(30000)
        return psutil.Process(p.pid), d
    port = 9300 + OFF
    p = subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", f"--user-data-dir={prof}",
                          "--no-first-run", "--no-default-browser-check", f"--remote-debugging-port={port}",
                          f"--window-size={W},{H}", "--autoplay-policy=no-user-gesture-required",
                          "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                          "--disable-background-media-suspend", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return psutil.Process(p.pid), CDP(port)


def kill(proc):
    for c in reversed(tree(proc)):
        try:
            c.kill()
        except psutil.NoSuchProcess:
            pass


YT_STATE = """
const v = document.querySelector('video.html5-main-video') || document.querySelector('video');
const p = document.getElementById('movie_player');
let st = null; try { st = p && p.getStatsForNerds && p.getStatsForNerds(); } catch (e) {}
const q = v && v.getVideoPlaybackQuality ? v.getVideoPlaybackQuality() : null;
return v ? {t: v.currentTime, paused: v.paused, ended: v.ended, d: v.duration, h: v.videoHeight,
  frames: q ? q.totalVideoFrames : -1, dropped: q ? q.droppedVideoFrames : -1,
  ad: !!document.querySelector('.ad-showing'), codecs: st && st.codecs, res: st && st.resolution} : null;
"""
YT_PLAY = """
const v = document.querySelector('video.html5-main-video') || document.querySelector('video');
const p = document.getElementById('movie_player');
if (p && p.setPlaybackQualityRange) p.setPlaybackQualityRange('hd1080', 'hd1080');
if (v && v.paused) v.play();
"""


def youtube(d, meter, duration):
    """Returns the playback stats; `meter` starts after the video plays at 1080p."""
    d.get(YT)
    st = None
    for _ in range(90):  # ads and buffering
        d.js(YT_PLAY)
        st = d.js(YT_STATE)
        if st and st["t"] > 1 and not st["paused"] and not st["ad"] and st["h"] >= 1080:
            break
        time.sleep(2)
    time.sleep(10)
    first = d.js(YT_STATE) or {}
    m = meter()
    end = time.time() + duration
    last_t, stalled = first.get("t", 0), 0
    while time.time() < end:
        time.sleep(min(10, max(0, end - time.time())))
        m.poll()
        st = d.js(YT_STATE) or {}
        if not st.get("t") or st["t"] == last_t or st.get("ad"):
            stalled += 1  # polls (10 s) without playback progress: the run is suspect if > 0
        last_t = st.get("t")
        # Loop well before the end: at the end YouTube autoplays the next video. The video is ~10.5 min.
        if st.get("ended") or (st.get("d") and st["t"] > st["d"] - 60):
            d.js("document.getElementById('movie_player').seekTo(0)")
        d.js(YT_PLAY)
    r = m.result()
    r["stalled_polls"] = stalled
    if len(m.last) == 1:  # single-process Ferrate: name the threads that burn the CPU
        from bench import busiest_threads
        r["busiest_threads"] = busiest_threads(m.root.pid, seconds=5, top=10)
    last = d.js(YT_STATE) or {}
    r.update(video_height=last.get("h"), codecs=first.get("codecs"), resolution=first.get("res"),
             frames=last.get("frames", 0) - first.get("frames", 0), dropped=last.get("dropped", 0) - first.get("dropped", 0))
    return r


def browse(d, meter, duration, n):
    """Load n sites one after another in one tab, scrolling each (300 px/s, back to top at the end)."""
    m = meter()
    slot = duration / n
    loaded = 0
    for url in (SITES * 4)[:n]:
        end = time.time() + slot
        try:
            d.get(url)
            loaded += 1
        except Exception as e:
            print("load failed", url, str(e)[:80], flush=True)
        while time.time() < end:
            time.sleep(1)
            try:
                d.js("if (innerHeight + scrollY >= document.documentElement.scrollHeight - 2) scrollTo(0, 0);"
                     "else scrollBy(0, 300);")
            except Exception:
                pass
            m.poll()
    r = m.result()
    r["sites_loaded"] = loaded
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=["youtube", "browse", "idle"])
    ap.add_argument("--browser", nargs="+", default=["ferrate", "firefox"], choices=["ferrate", "firefox", "chrome"])
    ap.add_argument("--duration", type=float, default=600, help="seconds measured (spec: 3600)")
    ap.add_argument("--sites", type=int, default=10, help="browse: number of sites")
    ap.add_argument("--rounds", type=int, default=1, help="browsers are interleaved per round")
    ap.add_argument("--baseline", type=float, default=30, help="seconds of no-browser system GPU baseline")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    gpu = GpuEnergy()
    rows = []
    for rnd in range(a.rounds):
        for b in a.browser:
            g0 = gpu.sample()
            time.sleep(a.baseline)
            base_w = gpu.joules(g0, gpu.sample()) / a.baseline if a.baseline else 0
            prof = tempfile.mkdtemp(prefix=f"power-{b}-")
            proc, d = launch(b, prof)
            try:
                time.sleep(5)
                meter = lambda: Meter(proc, gpu)
                if a.scenario == "youtube":
                    r = youtube(d, meter, a.duration)
                elif a.scenario == "browse":
                    r = browse(d, meter, a.duration, a.sites)
                else:
                    m = meter()
                    time.sleep(a.duration)
                    r = m.result()
            finally:
                kill(proc)
                shutil.rmtree(prof, ignore_errors=True)
            r.update(browser=b, round=rnd, scenario=a.scenario,
                     system_gpu_baseline_w=round(base_w, 3),
                     system_gpu_over_baseline_j=round(r["system_gpu_energy_j"] - base_w * r["seconds"], 1))
            print(json.dumps(r), flush=True)
            rows.append(r)
            time.sleep(10)
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
