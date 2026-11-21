#!/usr/bin/env python3
"""E2E: WebExtensions (ADR-0015). Installs the fixtures in bench/fixtures/extensions and checks
content scripts and their isolated world, messaging, storage, DNR and webRequest blocking,
extension origins and pages. Exits non-zero on failure.

  test_extensions.py           fixtures only
  test_extensions.py --real    also downloads uBO Lite, Dark Reader and Bitwarden (Chrome Web
                               Store) and uBlock Origin (AMO) into a temp dir and checks they work
"""
import base64, hashlib, http.server, json, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

HERE = Path(__file__).resolve().parent
SHELL = Path(os.environ.get("FERRATE_SHELL", HERE.parent / "servo/target/release/servoshell"))
PORT = 7030 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
FIXTURES = HERE / "fixtures/extensions"
CHROMIUM_LEVEL = "140.0.0.0"  # the prodversion Ferrate sends (ADR-0015)

PAGE = b"""<!doctype html><title>ext-test</title>
<script>window.r = {}; Array.prototype.ferratePoison = 1;</script>
<script>window.atob = () => { r.stolenAtob = true; return "page"; };
const realDispatch = EventTarget.prototype.dispatchEvent;
EventTarget.prototype.dispatchEvent = function (e) { r.stolenDispatch = true; return realDispatch.call(this, e); };</script>
<p id="cs-css-target">styled by a content script</p><p id="inserted-css">insertCSS target</p>
<iframe id="frame" src="/frame.html"></iframe>
<script src="/ok.js" onload="r.ok='loaded'" onerror="r.ok='blocked'"></script>
<script src="/ad-dnr.js" onload="r.dnr='loaded'" onerror="r.dnr='blocked'"></script>
<script src="/ad-wr.js" onload="r.wr='loaded'" onerror="r.wr='blocked'"></script>
"""
# A local stand-in for an ad-laden page: requests to well-known ad/tracker URLs (blocked by uBO
# Lite's static rulesets at the network level, so they never leave the browser).
AD_PAGE = b"""<!doctype html><title>ads</title><script>window.r = {}</script>
<p style="color: rgb(0, 0, 0); background: rgb(255, 255, 255)" id="text">Some text</p>
<script src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js" onload="r.ad=String(adsbygoogle.push).replace(/\\s/g,'')==='function(){;}'?'neutered':'loaded'" onerror="r.ad='blocked'"></script>
<script src="https://securepubads.g.doubleclick.net/tag/js/gpt.js" onload="r.gpt=googletag.getVersion()===''?'neutered':'loaded'" onerror="r.gpt='blocked'"></script>
<script src="https://connect.facebook.net/en_US/fbevents.js" onload="r.fb='loaded'" onerror="r.fb='blocked'"></script>
<script src="/ok.js" onload="r.ok='loaded'" onerror="r.ok='blocked'"></script>
<div class="ferrate-ad" id="cosmetic">hidden by a cosmetic filter</div>
"""


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/echo-headers":
            body = (self.headers.get("X-Ferrate-Ext") or "none").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)
            return
        body, kind = {
            "/page.html": (PAGE, "text/html"),
            "/excluded.html": (PAGE, "text/html"),
            "/wake.html": (b"<!doctype html><title>wake</title>", "text/html"),
            "/frame.html": (b"<!doctype html><title>frame</title><p>subframe", "text/html"),
            "/ads.html": (AD_PAGE, "text/html"),
            "/ok.js": (b"window.okRan = true;", "text/javascript"),
            "/ad-dnr.js": (b"window.dnrRan = true;", "text/javascript"),
            "/ad-wr.js": (b"window.wrRan = true;", "text/javascript"),
            "/redirect-me.txt": (b"original", "text/plain"),
        }.get(path, (b"not found", "text/plain"))
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def crx_id(key_b64):
    digest = hashlib.sha256(base64.b64decode(key_b64)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def wait_for(d, script, want=lambda v: v, timeout=15):
    deadline = time.time() + timeout
    value = None
    while time.time() < deadline:
        try:
            value = d.js(script)
        except Exception as e:  # page still loading
            value = repr(e)
        if want(value):
            return value
        time.sleep(0.3)
    return value


def launch(prof, extensions, extra=()):
    args = [str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", "--no-restore-session"]
    for ext in extensions:
        args += ["--install-extension", str(ext)]
    return subprocess.Popen(args + list(extra) + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def attrs(d):
    return d.js("""const a = {}; for (const x of document.documentElement.attributes) if (x.name.startsWith('data-')) a[x.name.slice(5)] = x.value; return a;""")


def check(results, name, got, want):
    ok = got == want
    results.append((name, ok, got, want))
    print(("PASS " if ok else "FAIL ") + f"{name}: {got!r}" + ("" if ok else f" (want {want!r})"))


def fixtures(base, results):
    prof = tempfile.mkdtemp(prefix="ext-")
    key = json.loads((FIXTURES / "basic/manifest.json").read_text())["key"]
    ext_id = crx_id(key)
    p = launch(prof, [FIXTURES / "basic", FIXTURES / "webrequest-mv2"])
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(2)
        d.get(f"{base}/page.html")
        a = wait_for(d, "return document.documentElement.getAttribute('data-cs-port') && document.documentElement.getAttribute('data-cs-idle') && document.documentElement.getAttribute('data-cs-war')") and attrs(d)
        a = a or attrs(d)
        print("content script marks:", a)
        check(results, "content script ran at document_start", a.get("cs-start"), "yes")
        check(results, "content script has chrome.runtime", a.get("cs-has-chrome"), "true")
        check(results, "content script has no privileged APIs (tabs)", a.get("cs-no-tabs-api"), "true")
        check(results, "document_end script ran while interactive", a.get("cs-end"), "interactive")
        check(results, "document_idle script ran", a.get("cs-idle"), "yes")
        check(results, "isolated world: own builtins", a.get("cs-builtins-isolated"), "true")
        check(results, "isolated world: shared DOM", a.get("cs-sees-dom"), "true")
        check(results, "isolated world: one global per extension", a.get("cs-shared-secret"), "string")
        check(results, "isolated world: no eval", a.get("cs-eval-blocked"), "yes")
        check(results, "runtime.sendMessage -> background reply", a.get("cs-reply"), "pong-tab")
        check(results, "storage.local set/get", a.get("cs-storage"), "stored")
        check(results, "runtime.connect port echo", a.get("cs-port"), "via-port")
        check(results, "i18n.getMessage with substitution", a.get("cs-i18n"), "Hello world")
        check(results, "runtime.getURL", a.get("cs-url"), f"chrome-extension://{ext_id}/x.txt")
        check(results, "content script fetches web-accessible resource", a.get("cs-war"), "war-content")
        idle = wait_for(d, "return document.documentElement.getAttribute('data-cs-source-is-window') && document.documentElement.getAttribute('data-cs-idle')")
        a = attrs(d)
        check(results, "isolation: page's window.atob override not seen", a.get("cs-atob-isolated"), "true")
        check(results, "isolation: page's EventTarget.prototype override not seen", a.get("cs-dispatch-isolated"), "true")
        check(results, "isolation: window is the content script's global (top, self, defaultView)", a.get("cs-window-is-global"), "true")
        check(results, "isolation: event.source === window", a.get("cs-source-is-window"), "true")
        frame = wait_for(d, "return document.getElementById('frame').contentDocument.documentElement.getAttribute('data-cs-frame-start')")
        check(results, "all_frames document_start script runs in a subframe", frame, "yes")
        page = d.js("""return {secret: typeof csSecret, windowProp: typeof window.csWindowProp, stolen: !!(r.stolenAtob || r.stolenDispatch), chrome: typeof chrome, browser: typeof browser,
            color: getComputedStyle(document.getElementById('cs-css-target')).color, r: window.r}""")
        print("page view:", page)
        check(results, "page cannot see content-script globals", page["secret"], "undefined")
        check(results, "isolation: window.foo = ... in a content script stays private", page["windowProp"], "undefined")
        check(results, "isolation: page overrides were never called by content scripts", page["stolen"], False)
        check(results, "page has no chrome.* API", page["chrome"], "undefined")
        check(results, "page has no browser.* API", page["browser"], "undefined")
        check(results, "content_scripts css applied", page["color"], "rgb(1, 2, 3)")
        check(results, "control script loads", page["r"].get("ok"), "loaded")
        check(results, "DNR static rule blocks script", page["r"].get("dnr"), "blocked")
        check(results, "MV2 webRequest blocking cancels script", page["r"].get("wr"), "blocked")
        d.js("""window.x = {}; fetch('/redirect-me.txt').then(r => r.text()).then(t => x.redirect = t.trim(), e => x.redirect = 'error');
            fetch('chrome-extension://%s/secret.txt').then(r => r.text()).then(t => x.secret = t.trim(), e => x.secret = 'denied');
            fetch('chrome-extension://%s/war.txt').then(r => r.text()).then(t => x.war = t.trim(), e => x.war = 'denied');""" % (ext_id, ext_id))
        d.js("fetch('/echo-headers').then(r => { x.seen = r.headers.get('X-Ferrate-Seen') || 'none'; return r.text(); }).then(t => x.headers = t, e => x.headers = 'error')")
        x = wait_for(d, "return window.x.redirect && window.x.secret && window.x.war && window.x.headers && window.x")
        check(results, "webRequest.onBeforeSendHeaders adds a request header", x.get("headers"), "added")
        check(results, "webRequest.onHeadersReceived adds a response header", x.get("seen"), "200")
        check(results, "DNR redirect to extensionPath", x.get("redirect"), "war-content")
        check(results, "page cannot read non-web-accessible resource", x.get("secret"), "denied")
        check(results, "page can read web_accessible_resources", x.get("war"), "war-content")
        excluded = f"{base}/excluded.html"
        d.get(excluded)
        time.sleep(1.5)
        ex = attrs(d)
        check(results, "exclude_matches honoured", (ex.get("cs-start"), ex.get("cs-idle")), ("yes", None))
        d.get(f"{base}/page.html")
        wait_for(d, "return document.documentElement.getAttribute('data-cs-idle')")

        # An extension page (the popup document) in its own tab.
        tab = d.handles()[0]
        d.new_tab()
        d.get(f"chrome-extension://{ext_id}/popup.html")
        title = wait_for(d, "return document.title", lambda t: isinstance(t, str) and t.startswith("popup:") and "installReason" in t)
        check(results, "extension page: messaging + storage + onInstalled", title, "popup:fromContent,installReason")
        out = d.js("return document.getElementById('out').textContent")
        check(results, "MV3 service worker globals (registration)", out.split("|")[-1], "object")
        origin = d.js("return location.origin")
        check(results, "extension origin is a tuple origin", origin, f"chrome-extension://{ext_id}")
        d.js("window.m = null; chrome.runtime.sendMessage({type: 'message-tab'}).then(r => window.m = r, e => window.m = {error: String(e)})")
        m = wait_for(d, "return window.m")
        print("background -> tab:", m)
        m = m or {}
        check(results, "tabs.sendMessage to content script", m.get("reply"), "tab-ack")
        check(results, "scripting.executeScript func+args", m.get("exec"), "ext-test!")
        check(results, "action.setBadgeText/getBadgeText", m.get("badge"), "7")
        # cookies API from an extension page, on the test server's cookie jar.
        d.js("""window.c = null; const url = '%s/';
            chrome.cookies.set({url, name: 'ext_cookie', value: 'from-ext'})
              .then(() => chrome.cookies.get({url, name: 'ext_cookie'}))
              .then(async (got) => { const all = await chrome.cookies.getAll({url}); window.c = {got: got && got.value, all: all.length}; })
              .catch(e => window.c = {error: String(e)})""" % base)
        c = wait_for(d, "return window.c") or {}
        check(results, "cookies.set/get", c.get("got"), "from-ext")
        check(results, "cookies.getAll", c.get("all", 0) >= 1, True)
        d.switch(tab)
        check(results, "cookie set by the extension reaches the page", "ext_cookie=from-ext" in d.js("return document.cookie"), True)
        d.switch(d.handles()[1])
        d.js("window.c = null; chrome.cookies.remove({url: '%s/', name: 'ext_cookie'}).then(() => chrome.cookies.get({url: '%s/', name: 'ext_cookie'})).then(g => window.c = {gone: g == null})" % (base, base))
        check(results, "cookies.remove", (wait_for(d, "return window.c") or {}).get("gone"), True)
        d.switch(tab)
        color = d.js("return getComputedStyle(document.getElementById('inserted-css')).color")
        check(results, "scripting.insertCSS", color, "rgb(4, 5, 6)")

        # about:addons lists both fixtures and can disable and re-enable one.
        d.get("servo:addons")
        names = wait_for(d, "return [...document.querySelectorAll('.card h3')].map(h => h.textContent).sort()", lambda v: isinstance(v, list) and len(v) == 2)
        check(results, "about:addons lists installed extensions", names, ["Ferrate Fixture", "Ferrate webRequest fixture"])
        check(results, "about:addons gets the add-ons API", d.js("return typeof ferrateAddons"), "object")
        d.js("window.done = null; ferrateAddons.request('disable', ['webrequest-fixture@ferrate.test']).then(() => ferrateAddons.request('list')).then(l => window.done = l.find(a => a.id.startsWith('webrequest')).enabled)")
        check(results, "about:addons disables an extension", wait_for(d, "return window.done", lambda v: v is not None), False)
        d.get(f"{base}/page.html")
        r = wait_for(d, "return window.r.wr && window.r")
        check(results, "disabled extension's webRequest listener is gone", r.get("wr"), "loaded")
        d.get("servo:addons")
        wait_for(d, "return document.querySelectorAll('.card').length", lambda v: v == 2)
        d.js("window.done = null; ferrateAddons.request('enable', ['webrequest-fixture@ferrate.test']).then(() => window.done = true)")
        wait_for(d, "return window.done")
        d.get(f"{base}/page.html")
        check(results, "web page has no add-ons API", d.js("return typeof ferrateAddons"), "undefined")

        # The MV3 service worker is suspended after ~30 s idle (no open ports: the page that held
        # one is gone) and wakes for a message.
        d.get("about:blank")
        time.sleep(36)
        # A tab event wakes it first (wake.html has no content script to send a message).
        d.get(f"{base}/wake.html")
        time.sleep(3)
        d.get(f"{base}/page.html")
        a = wait_for(d, "return document.documentElement.getAttribute('data-cs-reply')", timeout=20)
        check(results, "suspended service worker wakes for runtime.sendMessage", a, "pong-tab")
        check(results, "service worker was suspended and restarted", d.js("return document.documentElement.getAttribute('data-cs-starts')"), "2")
        check(results, "suspended service worker wakes for tabs.onUpdated", d.js("return document.documentElement.getAttribute('data-cs-woke')"), "tabs.onUpdated")
        check(results, "tabs.onCreated fires", d.js("return document.documentElement.getAttribute('data-cs-created')"), "number")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)


def download(url, dest):
    subprocess.run(["curl", "-sSfL", "--max-time", "120", "-o", str(dest), url], check=True)


def real(base, results):
    tmp = Path(tempfile.mkdtemp(prefix="ext-real-"))
    prof = tempfile.mkdtemp(prefix="ext-")
    store = "https://clients2.google.com/service/update2/crx?response=redirect&prodversion=%s&acceptformat=crx2,crx3&x=id%%3D%s%%26uc"
    pkgs = {
        "ubol": (store % (CHROMIUM_LEVEL, "ddkjiahejlhfcafbddmgiahcphecmpfh"), "ubol.crx"),
        "darkreader": (store % (CHROMIUM_LEVEL, "eimadpbcbfnmbkopoojfekhnkhdbieeh"), "darkreader.crx"),
    }
    for name, (url, file) in pkgs.items():
        download(url, tmp / file)
    p = launch(prof, [tmp / f for _, f in pkgs.values()], ["--pref", "network_content_blocking_enabled=false"])
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(4)
        d.get(f"{base}/ads.html")
        r = wait_for(d, "return window.r.ok && window.r.ad && window.r.gpt && window.r.fb && window.r", timeout=20)
        print("ad page:", r)
        r = r if isinstance(r, dict) else {}
        check(results, "uBO Lite: control script loads", r.get("ok"), "loaded")
        # uBO Lite redirects these two to its own inert stand-ins (web_accessible_resources).
        check(results, "uBO Lite: adsbygoogle replaced by uBO's stub", r.get("ad"), "neutered")
        check(results, "uBO Lite: gpt replaced by uBO's stub", r.get("gpt"), "neutered")
        check(results, "uBO Lite: fbevents blocked", r.get("fb"), "blocked")
        bg = wait_for(d, "return getComputedStyle(document.body).backgroundColor", lambda c: c not in (None, "rgba(0, 0, 0, 0)", "rgb(255, 255, 255)"), timeout=20)
        style = d.js("return [...document.querySelectorAll('style')].filter(s => s.className.includes('darkreader')).length")
        print("Dark Reader: body background", bg, "darkreader styles", style)
        check(results, "Dark Reader: injected its styles", style > 0, True)
        check(results, "Dark Reader: page colours changed", bg not in (None, "rgba(0, 0, 0, 0)", "rgb(255, 255, 255)"), True)
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    ubo(base, results)
    bitwarden(results)


def ubo(base, results):
    """uBlock Origin, the MV2 XPI from AMO: blocking webRequest, redirects to its stubs,
    cosmetic filters (a user filter, since EasyList turns generic hiding off on 127.0.0.1)."""
    tmp = Path(tempfile.mkdtemp(prefix="ext-real-"))
    prof = tempfile.mkdtemp(prefix="ext-")
    download("https://addons.mozilla.org/firefox/downloads/latest/ublock-origin/latest.xpi", tmp / "ubo.xpi")
    p = launch(prof, [tmp / "ubo.xpi"], ["--pref", "network_content_blocking_enabled=false"])
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        host = json.loads((Path(prof) / "extensions/index.json").read_text())[0]["host"]
        time.sleep(8)
        d.get(f"moz-extension://{host}/1p-filters.html")
        d.js("""window.done = null; vAPI.messaging.send('dashboard', {what: 'writeUserFilters', content: '127.0.0.1##.ferrate-ad', enabled: true})
            .then(() => vAPI.messaging.send('dashboard', {what: 'reloadAllFilters'})).then(() => window.done = true, e => window.done = String(e))""")
        check(results, "uBO: user filter saved", wait_for(d, "return window.done", timeout=30), True)
        d.get(f"{base}/ads.html")
        r = wait_for(d, "return window.r.ok && window.r.ad && window.r.gpt && window.r.fb && window.r", timeout=20)
        print("uBO ad page:", r)
        r = r if isinstance(r, dict) else {}
        check(results, "uBO: page and control script load", r.get("ok"), "loaded")
        check(results, "uBO: adsbygoogle replaced by uBO's stub", r.get("ad"), "neutered")
        check(results, "uBO: gpt blocked or replaced", r.get("gpt") in ("blocked", "neutered"), True)
        check(results, "uBO: fbevents blocked", r.get("fb"), "blocked")
        hidden = wait_for(d, "return getComputedStyle(document.getElementById('cosmetic')).display", lambda v: v == "none", timeout=10)
        check(results, "uBO: cosmetic filter hides the element", hidden, "none")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)


def bitwarden(results):
    """Bitwarden (Chrome Web Store, MV3, Angular popup): the popup renders and reaches the
    login screen. Logging in needs an account and is not tested."""
    tmp = Path(tempfile.mkdtemp(prefix="ext-real-"))
    prof = tempfile.mkdtemp(prefix="ext-")
    bw_id = "nngceckbapebfimnlniiiahkandclblb"
    download("https://clients2.google.com/service/update2/crx?response=redirect&prodversion=%s&acceptformat=crx2,crx3&x=id%%3D%s%%26uc" % (CHROMIUM_LEVEL, bw_id), tmp / "bw.crx")
    p = launch(prof, [tmp / "bw.crx"])
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        time.sleep(5)
        d.get(f"chrome-extension://{bw_id}/popup/index.html")
        size = wait_for(d, "return document.querySelector('app-root').innerHTML.length", lambda v: isinstance(v, int) and v > 2000, timeout=40)
        check(results, "Bitwarden: popup renders (Angular bootstrapped)", isinstance(size, int) and size > 2000, True)
        # First run: "make Bitwarden your default password manager" (Skip), then the intro (Log in).
        email = wait_for(d, """if (document.querySelector('input[type=email]')) return location.hash;
            const b = [...document.querySelectorAll('a,button')].find(b => ['Skip', 'Log in'].includes(b.textContent.trim()));
            if (b) b.click(); return null;""", timeout=40)
        check(results, "Bitwarden: login screen with an email field", email, "#/login")
    finally:
        p.kill(); p.wait()
        shutil.rmtree(prof, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    results = []
    fixtures(base, results)
    if "--real" in sys.argv:
        real(base, results)
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    if failed:
        print("FAIL")
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
