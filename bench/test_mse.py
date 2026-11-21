#!/usr/bin/env python3
"""E2E (offline): Media Source Extensions playback from local fragmented MP4 and WebM.

Checks isTypeSupported, two source buffers (video + audio), appends split across box
boundaries, buffered ranges, playback, a quality switch (new init segment at 160x120),
seeking, remove(), endOfStream/ended, and that a paused player frees its decoders after
`media_decoder_release_timeout_ms` (threads go away) and resumes from where it was.

Fixtures (bench/fixtures/mse_*), 6 s each, made with the conda env's ffmpeg:
  testsrc 320x240 / 160x120 @25, libx264 main -bf 2 -g 25,
    -movflags frag_keyframe+empty_moov+default_base_moof      -> mse_v240.mp4, mse_v120.mp4
  sine 440 Hz, aac 64k, same movflags, -frag_duration 1000000   -> mse_a.mp4
  testsrc 320x240 libvpx-vp9 -g 25 -dash 1                    -> mse_v240.webm
  sine 440 Hz libopus 48k -dash 1                               -> mse_a.webm
"""
import functools, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil
import wd
from bench import thread_names

ROOT = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERROUS_SHELL", ROOT.parent / "servo/target/release/servoshell"))
PORT = 7031 + int(os.environ.get("FERROUS_PORT_OFFSET", 0))

PAGE = r"""<!doctype html><body><script>
const sleep = ms => new Promise(r => setTimeout(r, ms));
const get = async u => new Uint8Array(await (await fetch(u)).arrayBuffer());
const append = (sb, data) => new Promise((res, rej) => {
  sb.addEventListener('updateend', res, {once: true});
  sb.addEventListener('error', () => rej('append error'), {once: true});
  sb.appendBuffer(data);
});
const ranges = r => Array.from({length: r.length}, (_, i) => [+r.start(i).toFixed(2), +r.end(i).toFixed(2)]);
// Top level ISO BMFF boxes: [init (ftyp+moov), segment (moof+mdat)...].
function segments(d) {
  const out = []; let p = 0, init = null, cur = null;
  while (p < d.length) {
    const size = new DataView(d.buffer, d.byteOffset + p).getUint32(0);
    const type = String.fromCharCode(...d.subarray(p + 4, p + 8));
    if (type === 'moov') init = d.subarray(0, p + size);
    if (type === 'moof') cur = p;
    if (type === 'mdat' && cur !== null) { out.push(d.subarray(cur, p + size)); cur = null; }
    p += size;
  }
  return [init, out];
}
async function until(f, ms) {
  const t = performance.now();
  while (!f()) { if (performance.now() - t > ms) return false; await sleep(50); }
  return true;
}
async function run(kind) {
  const r = {};
  const mp4 = kind === 'mp4';
  const vt = mp4 ? 'video/mp4; codecs="avc1.4d401e"' : 'video/webm; codecs="vp9"';
  const at = mp4 ? 'audio/mp4; codecs="mp4a.40.2"' : 'audio/webm; codecs="opus"';
  r.supported = [vt, at].map(t => MediaSource.isTypeSupported(t));
  r.unsupported = ['video/mp4; codecs="mp4v.20.8"', 'video/x-fake', 'audio/webm; codecs="vorbis"',
                   'video/webm; codecs="vp09.02.10.10"; eotf=smpte2084']
                   .map(t => MediaSource.isTypeSupported(t));
  const v = document.createElement('video');
  v.muted = true;
  document.body.appendChild(v);
  const ms = new MediaSource();
  v.src = URL.createObjectURL(ms);
  await new Promise(res => ms.addEventListener('sourceopen', res, {once: true}));
  const vb = ms.addSourceBuffer(vt), ab = ms.addSourceBuffer(at);
  const video = await get(`/fixtures/mse_v240.${kind}`), audio = await get(`/fixtures/mse_a.${kind}`);
  if (mp4) {
    const [init, segs] = segments(video);
    // The init segment and first segment are split mid-box across two appends.
    const head = new Uint8Array([...init, ...segs[0]]);
    await append(vb, head.subarray(0, init.length + 100));
    await append(vb, head.subarray(init.length + 100));
    for (const s of segs.slice(1, 3)) await append(vb, s);
  } else {
    await append(vb, video);
  }
  await append(ab, audio);
  r.readyStateAfterInit = v.readyState;
  r.videoBuffered = ranges(vb.buffered);
  r.audioBuffered = ranges(ab.buffered);
  r.duration = ms.duration;
  v.play();
  r.played = await until(() => v.currentTime > 1, 8000);
  r.readyState = v.readyState;
  r.width1 = v.videoWidth;
  if (mp4) {
    // Quality switch: the 160x120 representation from 3 s on.
    const [init, segs] = segments(await get('/fixtures/mse_v120.mp4'));
    await append(vb, init);
    for (const s of segs.slice(3)) await append(vb, s);
    r.switched = await until(() => v.currentTime > 3.6 && v.videoWidth === 160, 8000);
    r.width2 = v.videoWidth;
  }
  v.currentTime = 1.0;
  const seeked = await until(() => !v.seeking, 5000);
  const t0 = v.currentTime;
  await sleep(1500);
  r.seek = [seeked, +t0.toFixed(2), +v.currentTime.toFixed(2)];
  vb.remove(0, 0.5);
  await new Promise(res => vb.addEventListener('updateend', res, {once: true}));
  r.afterRemove = ranges(vb.buffered);
  ms.endOfStream();
  r.durationAfterEnd = +ms.duration.toFixed(2);
  r.ended = await until(() => v.ended, 15000);
  r.error = v.error && v.error.code;
  return r;
}
async function release() {
  const r = {};
  const v = document.querySelector('video');
  v.currentTime = 2;
  await until(() => !v.seeking, 5000);
  v.play();
  await until(() => v.currentTime > 2.5, 5000);
  v.pause();
  r.pausedAt = v.currentTime;
  return r;
}
window.go = (kind) => { window.result = null; run(kind).then(r => window.result = r, e => window.result = {exc: String(e)}); };
window.rel = () => { window.result = null; release().then(r => window.result = r, e => window.result = {exc: String(e)}); };
</script>"""


class H(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE.encode())
        else:
            super().do_GET()

    def log_message(self, *a):
        pass


def wait_result(d, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        r = d.js("return window.result")
        if r:
            return r
        time.sleep(0.5)
    return {"exc": "timeout"}


def check(kind, r):
    ok = (r.get("supported") == [True, True] and r.get("unsupported") == [False] * 4
          and r.get("played") and r.get("readyState", 0) >= 3 and r.get("width1") in (320, 0)
          and r.get("videoBuffered", [[9]])[0][0] <= 0.1 and r.get("videoBuffered")[-1][1] >= 2.9
          and r.get("audioBuffered", [[0, 0]])[-1][1] >= 5.9
          and r.get("seek", [0])[0] and 0.9 <= r["seek"][1] <= 1.3 and r["seek"][2] > r["seek"][1] + 0.5
          and r.get("afterRemove", [[0]])[0][0] >= 0.4
          and r.get("durationAfterEnd", 0) >= 5.9 and r.get("ended") and not r.get("error"))
    if kind == "mp4":
        ok = ok and r.get("switched") and r.get("width2") == 160
    return ok


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prof = tempfile.mkdtemp(prefix="mse-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}",
                          "--pref", "media_decoder_release_timeout_ms=3000", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=open(os.environ.get("MSE_LOG", os.devnull), "w"))
    passed = True
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        for kind in ("mp4", "webm"):
            d.get(f"http://127.0.0.1:{srv.server_port}/")
            d.js(f"go('{kind}')")
            r = wait_result(d)
            ok = check(kind, r)
            passed &= bool(ok)
            print(kind, "PASS" if ok else "FAIL", json.dumps(r))

        # Decoder release: reuse the ended WebM player.
        d.js("rel()")
        r = wait_result(d)
        playing_threads = len(thread_names(p.pid))
        time.sleep(5)
        released_threads = len(thread_names(p.pid))
        t0 = d.js("const v = document.querySelector('video'); v.play(); return v.currentTime")
        time.sleep(1.5)
        t1 = d.js("return document.querySelector('video').currentTime")
        ok = (not r.get("exc") and released_threads < playing_threads
              and abs(t0 - r["pausedAt"]) < 0.3 and t1 > t0 + 0.5)
        passed &= bool(ok)
        print("release", "PASS" if ok else "FAIL",
              f"threads paused={playing_threads} released={released_threads} "
              f"pausedAt={r.get('pausedAt')} resume {t0:.2f}->{t1:.2f}")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    print("PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
