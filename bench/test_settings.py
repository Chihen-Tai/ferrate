#!/usr/bin/env python3
"""E2E: the settings page (servo:preferences) changes real settings, and they survive a restart.
Each setting is changed through the page's own controls, then its effect is checked:
search engine (persisted pref, new tab page search), tracking protection off/standard/strict
(tracker script loads or is blocked), Global Privacy Control (Sec-GPC header), default zoom,
clearing cookies and site data, and HTTPS-Only Mode (interstitial, then continue over http).
Needs network on the first run to download the content-blocking lists. Exits non-zero on failure."""
import json, os, http.server, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRULE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7037 + int(os.environ.get("FERRULE_PORT_OFFSET", 0))
GOOGLE = "https://www.google.com/search?q=%s"
TRACKERS = {
    "ad": "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js",
    "social": "https://connect.facebook.net/en_US/sdk.js",
}
GPC = []


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        GPC.append(self.headers.get("Sec-GPC"))
        if self.path.startswith("/trackers"):
            body = "<!doctype html><title>trackers</title><script>window.r={}</script>" + "".join(
                f'<script src="{url}" onload="r.{k}=\'loaded\'" onerror="r.{k}=\'blocked\'"></script>'
                for k, url in TRACKERS.items())
        else:
            body = "<!doctype html><title>plain page</title><p>hello"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


def launch(prof, hosts):
    return subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--host-file", hosts,
                             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_for(predicate, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = predicate()
        except Exception:
            value = None
        if value:
            return value
        time.sleep(0.3)
    return None


def open_settings(d):
    d.get("servo:preferences")
    return wait_for(lambda: d.js("return document.title == 'Settings' && !!navigator.servo"))


def select(d, element_id, value):
    """Pick an option the way a user does: the control's change handler sets the pref."""
    d.js("const e = document.getElementById(arguments[0]); e.value = arguments[1];"
         "e.dispatchEvent(new Event('change'));", element_id, value)


def click(d, selector):
    d.js("document.querySelector(arguments[0]).click()", selector)


def trackers(d, base):
    d.get(base + "/trackers")
    time.sleep(4)
    return d.js("return window.r")


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    prof = tempfile.mkdtemp(prefix="settings-")
    hosts = Path(prof, "hosts")
    hosts.write_text("127.0.0.1 httponly.test\n")
    checks = {}
    p = None
    try:
        # First run downloads the lists and builds the engine.
        p = launch(prof, str(hosts))
        wait_for(lambda: list(Path(prof, "content-blocking").glob("engine-*.dat")), timeout=120)
        p.kill(); p.wait()

        p = launch(prof, str(hosts))
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(2)
        checks["strict blocks ad and social trackers"] = trackers(d, base) == {"ad": "blocked", "social": "blocked"}
        dpr = d.js("return window.devicePixelRatio")

        checks["settings page opens with navigator.servo"] = bool(open_settings(d))
        checks["four categories"] = d.js("return document.querySelectorAll('#categories .category').length") == 4
        d.js("location.hash = '#privacy'")
        checks["category switch shows privacy groups only"] = wait_for(lambda: d.js(
            "return [...document.querySelectorAll('.group')].filter(g => !g.hidden)"
            ".every(g => g.dataset.category == 'privacy')"))
        d.get("servo:preferences#search")
        checks["servo:preferences#search loads the search pane"] = wait_for(lambda: d.js(
            "return !!navigator.servo && document.querySelector('.category.selected').dataset.category"
            " == 'search' && !document.getElementById('defaultEngine').closest('.group').hidden"))
        d.js("const s = document.getElementById('searchInput'); s.value = 'zoom';"
             "s.dispatchEvent(new Event('input'))")
        checks["search finds the zoom group"] = d.js(
            "return [...document.querySelectorAll('.group')].filter(g => !g.hidden)"
            ".map(g => g.querySelector('h2').textContent).join()") == "Zoom"

        select(d, "defaultEngine", GOOGLE)
        select(d, "defaultZoom", "150")
        click(d, "#gpc")
        click(d, "input[name=etp][value=standard]")
        checks["standard lets ads load, blocks social trackers"] = wait_for(
            lambda: trackers(d, base) == {"ad": "loaded", "social": "blocked"}, timeout=40)
        GPC.clear()
        d.get(base + "/plain")
        checks["Sec-GPC header sent"] = "1" in GPC
        checks["navigator.globalPrivacyControl"] = d.js("return navigator.globalPrivacyControl") is True

        open_settings(d)
        click(d, "input[name=etp][value=off]")
        checks["ETP off lets trackers load"] = trackers(d, base) == {"ad": "loaded", "social": "loaded"}

        # Cookies and site data.
        d.get(base + "/plain")
        d.js("document.cookie = 'k=v; max-age=3600'; localStorage.setItem('k', 'v')")
        open_settings(d)
        d.js("window.confirm = () => true")
        click(d, "#clearSiteData")
        d.get(base + "/plain")
        checks["site data cleared"] = d.js("return document.cookie == '' && localStorage.getItem('k') === null")

        # HTTPS-Only Mode: httponly.test serves http only, so the upgrade fails.
        open_settings(d)
        click(d, "input[name=httpsOnly][value=true]")
        plain = f"http://httponly.test:{srv.server_port}/plain"
        d.get(plain)
        checks["HTTPS-Only interstitial"] = wait_for(lambda: d.js(
            "return document.title == 'Secure Site Not Available' && location.href") == plain)
        click(d, "#continue")
        checks["continue loads the http site"] = wait_for(lambda: d.js(
            "return document.title == 'plain page' && location.href") == plain)
        d.get(plain)
        checks["host stays exempt"] = wait_for(lambda: d.js("return document.title") == "plain page")

        prefs = json.loads(Path(prof, "prefs.json").read_text())
        print("prefs.json:", json.dumps(prefs))
        checks["prefs.json holds the changes"] = prefs == {
            "shell_searchpage": GOOGLE, "shell_default_zoom_percent": 150,
            "network_global_privacy_control": True, "network_content_blocking_strict": False,
            "network_content_blocking_enabled": False, "network_https_only_enabled": True}
        p.kill(); p.wait()

        # Restart: everything above must still apply.
        p = launch(prof, str(hosts))
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(2)
        checks["default zoom applies to new tabs after restart"] = abs(
            d.js("return window.devicePixelRatio") / dpr - 1.5) < 0.01
        checks["ETP stays off after restart"] = trackers(d, base) == {"ad": "loaded", "social": "loaded"}
        open_settings(d)
        checks["search engine persisted"] = d.js(
            "return document.getElementById('defaultEngine').value") == GOOGLE
        checks["urlbar searchpage is the new engine"] = d.js(
            "return navigator.servo.getStringPreference('shell_searchpage')") == GOOGLE
        checks["privacy controls persisted"] = d.js(
            "return document.querySelector('input[name=etp][value=off]').checked &&"
            " document.getElementById('gpc').checked &&"
            " document.querySelector('input[name=httpsOnly][value=true]').checked")
        d.get("servo:newtab")
        d.js("const f = document.querySelector('form'); f.q.value = 'ferrule test';"
             "f.dispatchEvent(new Event('submit', {cancelable: true}))")
        checks["new tab page searches with the new engine"] = wait_for(lambda: d.js(
            "return location.href").startswith("https://www.google.com/search?q=ferrule%20test"))
    finally:
        if p:
            p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)

    failed = [name for name, ok in checks.items() if not ok]
    for name, ok in checks.items():
        print(("ok   " if ok else "FAIL ") + name)
    if failed:
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
