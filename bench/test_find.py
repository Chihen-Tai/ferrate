#!/usr/bin/env python3
"""E2E: find in page through the non-standard window.find(), which shares the engine code with the
find bar. Checks selection, wrapping, case, whole words, inline spans, hidden text, scrolling,
and times a search through 1 MB of text."""
import http.server, json, os, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7030 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))

PAGE = b"""<!doctype html><title>find</title>
<p>Alpha beta gamma.</p>
<p>The <b>quick</b> brown fox. Then the Quick Brown fox.</p>
<p>cat concat cats</p>
<div style="display:none">hidden needle</div>
<p style="visibility:hidden">invisible needle</p>
<div style="height:6000px"></div>
<p id=far>farneedle at the bottom</p>
"""
WORDS = "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor ".split()
BIG = ("<!doctype html><title>big</title>" + "".join(
    f"<p>{' '.join(WORDS[(i + j) % len(WORDS)] for j in range(14))}</p>" for i in range(11000)
) + "<p>zzneedle</p>").encode()


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = BIG if self.path == "/big" else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    prof = tempfile.mkdtemp(prefix="find-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "about:blank"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    checks = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(base + "/")

        def find(*args):
            return d.js(f"""
                const found = window.find(...{json.dumps(args)});
                const s = getSelection();
                return [found, s.toString(), s.anchorNode && s.anchorNode.parentNode.tagName, scrollY];""")

        def reset():
            d.js("getSelection().removeAllRanges(); scrollTo(0, 0)")

        T, F = True, False
        r1 = find("quick")
        r2 = find("quick")
        r3 = find("quick", F, F, F)
        r4 = find("quick", F, F, T)
        print("quick x4:", r1, r2, r3, r4)
        checks["selects first match, case-insensitive"] = r1[:3] == [True, "quick", "B"]
        checks["repeating moves to next match"] = r2[:3] == [True, "Quick", "P"]
        checks["no wrap at the end without wrapAround"] = r3[0] is False and r3[1] == "Quick"
        checks["wraps to the first match with wrapAround"] = r4[:3] == [True, "quick", "B"]

        reset()
        r = find("Quick", T)
        checks["case-sensitive skips other case"] = r[:3] == [True, "Quick", "P"]
        reset()
        r = find("quick brown")
        print("span:", r)
        checks["match spans inline elements"] = r[:2] == [True, "quick brown"]
        reset()
        r = find("fox", F, T, T)
        checks["backwards from the top wraps to the last match"] = r[:2] == [True, "fox"] and \
            d.js("return getSelection().anchorOffset") > 20

        reset()
        whole = [find("cat", F, F, F, T)[0], find("cat", F, F, F, T)[0]]
        reset()
        part = [find("cat", F, F, F)[0] for _ in range(4)]
        print("whole word:", whole, "substring:", part)
        checks["whole word skips concat/cats"] = whole == [True, False]
        checks["substring finds all three"] = part == [True, True, True, False]

        reset()
        checks["display:none text is not found"] = find("hidden needle")[0] is False
        checks["visibility:hidden text is not found"] = find("invisible needle")[0] is False
        checks["empty string is not found"] = find("")[0] is False

        reset()
        r = find("farneedle")
        print("far:", r)
        checks["far match scrolls into view"] = r[0] is True and r[3] > 4000

        d.get(base + "/big")
        chars = d.js("return document.body.textContent.length")
        times = d.js("""
            const t = [];
            let found = true;
            for (let i = 0; i < 5; i++) {
                getSelection().removeAllRanges();
                const t0 = performance.now(); found &&= window.find('zzneedle'); t.push(performance.now() - t0);
            }
            t.push(found);
            getSelection().removeAllRanges();
            const t0 = performance.now(); window.find('dolor'); t.push(performance.now() - t0);
            return t;""")
        found_end = times.pop(5)
        print(f"1 MB page: {chars} chars; find last word: {[round(t, 1) for t in times[:5]]} ms; "
              f"common word: {times[5]:.1f} ms")
        checks["finds the needle at the end of 1 MB"] = found_end is True and min(times[:5]) < 1000
    finally:
        p.kill()
        p.wait()
        shutil.rmtree(prof, ignore_errors=True)
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
