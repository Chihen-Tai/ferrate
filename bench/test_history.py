#!/usr/bin/env python3
"""E2E: history ("places"). Visits to web pages land in places.sqlite with titles, visit counts
and frecency; browser pages and data: URLs are skipped; the new tab page shows top sites, which
web pages cannot read; private windows record nothing and show no top sites."""
import http.server, os, shutil, signal, sqlite3, struct, subprocess, sys, tempfile, threading, time, zlib
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERROUS_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7031 + int(os.environ.get("FERROUS_PORT_OFFSET", 0))


def png(size=16, rgb=(200, 30, 30)):
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + \
        struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + bytes(rgb) * size for _ in range(size))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip("/").split("?")[0] or "index"
        self.send_response(200)
        if name == "icon.png":
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(png())
            return
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        icon = '<link rel="icon" href="/icon.png">' if name == "a" else ""
        self.wfile.write(f"<!doctype html><title>Page {name.upper()}</title>{icon}<p>{name}".encode())

    def log_message(self, *a):
        pass


def server(host):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://{host}:{srv.server_port}"


def launch(prof, *args):
    return subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", *args, "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def terminate(p):
    p.send_signal(signal.SIGTERM)
    try:
        return p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill(); p.wait()
        return "timeout"


def tiles(d):
    d.get("servo:newtab")
    return d.js("""return [...document.querySelectorAll('.top-sites a')].map(a =>
        [a.href, a.querySelector('.title').textContent, a.querySelector('img') ? 'icon' : a.querySelector('.tile').textContent])""")


def places(prof):
    db = sqlite3.connect(Path(prof, "places.sqlite"))
    rows = {url: (title, count, frecency) for url, title, count, frecency in
            db.execute("SELECT url, title, visit_count, frecency FROM moz_places")}
    visits = db.execute("SELECT COUNT(*) FROM moz_historyvisits").fetchone()[0]
    db.close()
    return rows, visits


def main():
    # Two sites; favicons are kept per host, so they need different host names.
    one, two = server("127.0.0.1"), server("localhost")
    prof = tempfile.mkdtemp(prefix="history-")
    checks = {}

    p = launch(prof)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        for url in [f"{one}/a", f"{one}/b", f"{one}/a", f"{two}/c", f"{one}/a", "data:text/html,<title>data</title>",
                    "about:blank", f"{two}/c"]:
            d.get(url)
        time.sleep(1)
        shown = tiles(d)
        print("top sites:", shown)
        checks["new tab page shows one tile per site, most frecent first"] = \
            [href for href, _, _ in shown] == [f"{one}/a", f"{two}/c"] and shown[0][1] == "Page A"
        checks["tiles show the favicon, or the first letter"] = [tile for _, _, tile in shown] == ["icon", "L"]
        # A page that is not a secure context (opaque origin), so mixed-content blocking does
        # not apply and only the new tab handler stands between it and the history.
        d.get("data:text/html,<title>reader</title>")
        seen = d.js("""return fetch('servo:newtab').then(r => r.text()).then(
            t => t.includes('top-sites') ? 'top sites' : 'page without top sites', e => 'fetch failed: ' + e)""")
        print("a web page fetching servo:newtab gets:", seen)
        checks["web pages cannot read top sites"] = seen == "page without top sites"
        checks["exits on SIGTERM"] = terminate(p) == 0
    finally:
        if p.poll() is None:
            p.kill(); p.wait()

    rows, visits = places(prof)
    for url, row in sorted(rows.items()):
        print(f"  {url}: {row}")
    a, b, c = rows.get(f"{one}/a"), rows.get(f"{one}/b"), rows.get(f"{two}/c")
    checks["visits recorded with titles and counts"] = \
        a is not None and a[:2] == ("Page A", 3) and b[:2] == ("Page B", 1) and c[:2] == ("Page C", 2)
    checks["frecency follows visit count"] = a[2] > c[2] > b[2] > 0
    checks["browser pages and data: URLs not recorded"] = \
        not any(url.startswith(("data:", "about:", "servo:")) for url in rows)

    # Private window: records nothing and shows no top sites, while a normal window opened
    # from it still records.
    p = launch(prof, "--private-window")
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        private = d.handles()[0]
        d.get(f"{one}/private")
        private_tiles = tiles(d)
        print("private top sites:", private_tiles)
        checks["private new tab page shows no top sites"] = private_tiles == []
        normal = d.cmd("POST", "/window/new", {"type": "window"})["handle"]
        d.switch(normal)
        d.get(f"{one}/normal")
        d.switch(private)
        d.get(f"{two}/private2")
        time.sleep(1)
        checks["exits on SIGTERM (private run)"] = terminate(p) == 0
    finally:
        if p.poll() is None:
            p.kill(); p.wait()

    rows_after, visits_after = places(prof)
    checks["private window records nothing"] = not any("private" in url for url in rows_after)
    checks["normal window next to a private one records"] = f"{one}/normal" in rows_after and \
        visits_after == visits + 1

    shutil.rmtree(prof, ignore_errors=True)
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
