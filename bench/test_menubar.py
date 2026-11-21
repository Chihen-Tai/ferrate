#!/usr/bin/env python3
"""E2E: the macOS menu bar's key equivalents. FERRATE_MENUBAR_SELFTEST makes the shell post key
presses to its own NSApplication event queue, so they go through sendEvent:, the menu bar's key
equivalents and then the window, like typed keys (no OS key injection needed).
- Cmd+C and Cmd+A match Edit menu items; the page must still see each keydown exactly once.
- Cmd+T matches File > New Tab and is handled by the window's existing binding: exactly one tab.
- Cmd+N twice, then Shift+Cmd+W (File > Close Window, handled by the menu's own shortcut
  fallback): one window more than before.
Also checks that the menu bar is built (FERRATE_DUMP_MENUBAR), and, with real key presses from
System Events (needs the Accessibility permission; skipped without it), that Cmd+V pastes once
into a page and Cmd+L then Cmd+C copies the address from the address bar."""
import os, http.server, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7031 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
PAGE = b"""<!doctype html><title>keys</title><body><textarea id=t autofocus></textarea><script>
window.keys = [];
addEventListener('keydown', e => keys.push((e.metaKey ? 'cmd+' : '') + e.key.toLowerCase()));
</script>"""


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def run(base, chords, port):
    prof = tempfile.mkdtemp(prefix="menubar-")
    log = tempfile.NamedTemporaryFile(prefix="menubar-", suffix=".log", delete=False)
    env = dict(os.environ, FERRATE_MENUBAR_SELFTEST=f"6:{chords}", FERRATE_DUMP_MENUBAR="1")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={port}", base + "/"],
                         stdout=subprocess.DEVNULL, stderr=log, env=env)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{port}")
        before = len(d.handles())
        # The posted keys go to the key window, so the shell must be the active app.
        osa(f'tell application "System Events" to set frontmost of (first process whose unix id is {p.pid}) to true')
        time.sleep(6 + chords.count(",") + 3)
        after = d.handles()
        keys = d.js("return window.keys") if after else None
        alive = p.poll() is None
        d.quit()
        return before, after, keys, alive, Path(log.name).read_text(errors="replace")
    finally:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def osa(script):
    return subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20)


def press(pid, key, *modifiers):
    using = f" using {{{', '.join(m + ' down' for m in modifiers)}}}" if modifiers else ""
    osa(f'tell application "System Events"\nset frontmost of (first process whose unix id is {pid}) to true\n'
        f'key code {key}{using}\nend tell')
    time.sleep(1.5)


def real_keys(base, port, checks):
    V, L, C = 9, 37, 8
    saved = subprocess.run(["pbpaste"], capture_output=True).stdout
    prof = tempfile.mkdtemp(prefix="menubar-")
    p = subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={port}", base + "/"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{port}")
        time.sleep(2)
        if osa('tell application "System Events" to get name of first process').returncode != 0:
            print("SKIP real key presses: no System Events access")
            return
        subprocess.run(["pbcopy"], input=b"menubar-paste-42")
        d.js("document.getElementById('t').focus()")
        press(p.pid, V, "command")
        value = d.js("return document.getElementById('t').value")
        keys = d.js("return window.keys")
        print("textarea after Cmd+V:", repr(value), "page saw:", keys)
        checks["real Cmd+V reaches the page once"] = len(keys) == 1 and keys[0].startswith("cmd+")
        if keys == ["cmd+v"]:
            # Servo's editing shortcuts match the typed character, so they only paste with a
            # Latin keyboard layout.
            checks["real Cmd+V pastes into the page once"] = value == "menubar-paste-42"
        press(p.pid, L, "command")
        press(p.pid, C, "command")
        copied = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
        print("clipboard after Cmd+L, Cmd+C:", repr(copied))
        checks["real Cmd+L then Cmd+C copies the address from the address bar"] = copied == base + "/"
        d.quit()
    finally:
        subprocess.run(["pbcopy"], input=saved)
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    checks = {}

    before, after, keys, alive, log = run(base, "cmd+c,cmd+a,cmd+t", PORT)
    menus = [line for line in log.splitlines() if line and not line.startswith((" ", "[", "menubar"))]
    checks["menu bar built (File, Edit, View, History, Bookmarks, Tools, Window, Help)"] = \
        all(m in menus for m in ["File", "Edit", "View", "History", "Bookmarks", "Tools", "Window", "Help"])
    checks["self-test keys were posted"] = log.count("menubar self-test: posted") == 3
    print("page saw:", keys, " tabs:", before, "->", len(after),
          [line for line in log.splitlines() if "self-test" in line])
    checks["Cmd+C reaches the page once"] = keys is not None and keys.count("cmd+c") == 1
    checks["Cmd+A reaches the page once"] = keys is not None and keys.count("cmd+a") == 1
    checks["Cmd+T (File > New Tab) opens exactly one tab"] = len(after) == before + 1

    before, after, _, alive, log = run(base, "cmd+n,cmd+n,cmd+shift+w", PORT + 1)
    print("windows test: tabs", before, "->", len(after), "alive", alive,
          [line for line in log.splitlines() if "self-test" in line])
    checks["Cmd+N twice then Shift+Cmd+W (File > Close Window) leaves one more window"] = \
        alive and len(after) == before + 1

    real_keys(base, PORT + 2, checks)

    for name, ok in checks.items():
        print(("PASS " if ok else "FAIL ") + name)
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
