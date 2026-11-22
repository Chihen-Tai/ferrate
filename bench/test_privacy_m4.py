#!/usr/bin/env python3
"""E2E for the M4 privacy and network features (ADR-0022):

1. Total Cookie Protection: a third-party frame gets a cookie jar, Web Storage and HTTP cache per
   top-level site, apart from its first-party data.
2. Storage Access API: hasStorageAccess()/requestStorageAccess() (prompt answered by a testing pref),
   after which the frame uses its first-party cookies; the opener heuristic grants access too.
3. Containers: tabs restored in the Work and Shopping containers have their own cookies and
   storage, popups stay in their opener's container, and container cookies persist.
4. Clearing data covers every container: "Delete cookies and site data" and "Clear cache" on
   the settings page reach running containers and delete the files of stopped ones; the
   extension cookies API reads and writes each container's store (storeId); storage events
   stay within their container and partition.
5. DNS over HTTPS: names resolve through a local DoH server in "max protection" (strict) mode,
   failing when it has no answer; mode 0 never asks it.

Sites are a.test, b.test, c.test (HOST_FILE → 127.0.0.1) on one local server.
"""
import http.server, json, os, shutil, signal, socketserver, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7040 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
ELEMENT = "element-6066-11e4-a52e-4f735466cecf"
LOG = []  # (host, path, Cookie header)
HITS = {}

PAGES = {
    # First-party visit to b.test: an HTTP cookie and a script cookie and localStorage.
    "/first": ("first=1; Max-Age=3600", "<script>document.cookie='firstjs=1; max-age=3600';"
               "localStorage.setItem('who','first-party')</script>first"),
    # The page embedding b.test.
    "/embed": (None, "<iframe id=f src='http://b.test:{port}/frame' width=300 height=200></iframe>"
               "<img src='http://b.test:{port}/cached.png'>"),
    # The third-party frame: sets an HTTP cookie (in whichever jar it is loaded), and offers a button asking for storage access.
    "/frame": ("third=1; Max-Age=3600", "<button id=ask onclick=\"window.result='pending';"
               "document.requestStorageAccess().then(()=>window.result='granted',"
               "e=>window.result='denied:'+e.name)\">ask</button>"
               "<button id=pop onclick=\"window.open('http://b.test:{port}/popup')\">pop</button>"),
    "/popup": (None, "popup"),
    "/check": (None, "check"),
    # A third-party frame (localhost) under 127.0.0.1, and a cacheable image.
    "/embedlocal": (None, "<iframe src='http://localhost:{port}/frame'></iframe>"),
    "/img": (None, "<img src='/cached.png'>"),
    "/embedip": (None, "<iframe src='http://127.0.0.1:{port}/check'></iframe>"),
    # Records the storage events it receives.
    "/listen": (None, "<script>window.events=[];addEventListener('storage',"
                "e=>window.events.push(e.key+'='+e.newValue))</script>listen"),
    "/opener": (None, "<button id=pop onclick=\"window.open('/popup')\">pop</button>"),
}


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        host = self.headers.get("Host", "").split(":")[0]
        path = self.path.split("?")[0]
        LOG.append((host, path, self.headers.get("Cookie", "")))
        HITS[(host, path)] = HITS.get((host, path), 0) + 1
        if path == "/cached.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/gif")
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            self.wfile.write(b"GIF89a\x01\x00\x01\x00\x00\x00\x00;")
            return
        cookie, body = PAGES.get(path, (None, "page"))
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(("<!doctype html><title>" + path + "</title>" +
                          body.format(port=self.server.server_port)).encode())

    def log_message(self, *a):
        pass


def cookies_sent(host, path):
    return [c for h, p, c in LOG if h == host and p == path]


def wait_for(fn, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = fn()
            if value:
                return value
        except Exception:
            pass
        time.sleep(0.2)
    return None


def launch(prof, *extra, env=None):
    return subprocess.Popen([str(SHELL), "--config-dir", prof, f"--webdriver={PORT}", *extra],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)


def stop(p):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=20)
        except subprocess.TimeoutExpired:
            p.kill(); p.wait()


def click_in_frame(d, selector):
    d.cmd("POST", "/frame", {"id": 0})
    el = d.cmd("POST", "/element", {"using": "css selector", "value": selector})[ELEMENT]
    d.cmd("POST", f"/element/{el}/click", {})


# ---------------------------------------------------------------- 1-2: partitioning, storage access
def partitioning(base_port, checks):
    hosts = tempfile.NamedTemporaryFile("w", suffix=".hosts", delete=False)
    hosts.write("127.0.0.1 a.test b.test c.test\n")
    hosts.close()
    env = dict(os.environ, HOST_FILE=hosts.name)
    prof = tempfile.mkdtemp(prefix="m4-tcp-")
    p = launch(prof, "--pref", "dom_storage_access_testing_auto_allow=true", "about:blank", env=env)
    site = lambda host, path: f"http://{host}:{base_port}{path}"
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.get(site("b.test", "/first"))
        first_cookie = d.js("return document.cookie")

        # Embedded under a.test: no first-party cookies or storage.
        d.get(site("a.test", "/embed"))
        wait_for(lambda: cookies_sent("b.test", "/frame"))
        d.cmd("POST", "/frame", {"id": 0})
        frame_a = d.js("return [document.cookie, localStorage.getItem('who')]")
        d.js("document.cookie='thirdjs=1; max-age=3600'; localStorage.setItem('who','third-party-a')")
        has_access = d.js("return document.hasStorageAccess()")
        d.cmd("POST", "/frame/parent", {})

        # Embedded under c.test: a different partition.
        d.get(site("c.test", "/embed"))
        wait_for(lambda: len(cookies_sent("b.test", "/frame")) >= 2)
        d.cmd("POST", "/frame", {"id": 0})
        frame_c = d.js("return [document.cookie, localStorage.getItem('who')]")
        d.cmd("POST", "/frame/parent", {})

        # First party again: untouched by the third-party writes.
        d.get(site("b.test", "/check"))
        top_again = d.js("return [document.cookie, localStorage.getItem('who')]")

        # Back under a.test: the a.test partition kept its cookies.
        d.get(site("a.test", "/embed"))
        wait_for(lambda: len(cookies_sent("b.test", "/frame")) >= 3)
        d.cmd("POST", "/frame", {"id": 0})
        frame_a2 = d.js("return [document.cookie, localStorage.getItem('who')]")
        no_gesture = d.js("return document.requestStorageAccess().then(()=>'granted', e=>e.name)")
        d.cmd("POST", "/frame/parent", {})
        click_in_frame(d, "#ask")
        granted = wait_for(lambda: (d.js("return window.result") or "pending") != "pending" and
                           d.js("return window.result"))
        after_grant = d.js("return [document.cookie, localStorage.getItem('who')]")
        has_access_after = d.js("return document.hasStorageAccess()")
        d.cmd("POST", "/frame/parent", {})
        d.get(site("a.test", "/embed"))
        wait_for(lambda: len(cookies_sent("b.test", "/frame")) >= 4)

        # Opener heuristic: under c.test, a click that opens b.test in a window grants access.
        d.get(site("c.test", "/embed"))
        wait_for(lambda: len(cookies_sent("b.test", "/frame")) >= 5)
        click_in_frame(d, "#pop")
        wait_for(lambda: cookies_sent("b.test", "/popup"))
        d.cmd("POST", "/frame/parent", {})
        d.get(site("c.test", "/embed"))
        wait_for(lambda: len(cookies_sent("b.test", "/frame")) >= 6)

        # HTTP cache: the image is cached per top-level site.
        img_hits = HITS.get(("b.test", "/cached.png"), 0)
    finally:
        stop(p)
    jars = Path(prof, "cookie_jar_partitioned.json")
    partitioned_saved = jars.read_text() if jars.exists() else ""
    shutil.rmtree(prof, ignore_errors=True)
    os.unlink(hosts.name)

    frames = cookies_sent("b.test", "/frame")
    print("first-party cookie", repr(first_cookie), "| frame under a", frame_a, "| under c", frame_c,
          "| first party again", top_again, "| under a again", frame_a2)
    print("Cookie headers of /frame:", frames, "| /check:", cookies_sent("b.test", "/check"))
    print("storage access: before", has_access, "without gesture", no_gesture, "click", granted,
          "after", after_grant, has_access_after, "| image fetches", img_hits)
    checks["TCP: first-party cookies set"] = sorted(first_cookie.split("; ")) == ["first=1", "firstjs=1"]
    checks["TCP: third-party frame sends no first-party cookie"] = frames[0] == ""
    checks["TCP: third-party frame sees no first-party cookie or storage"] = frame_a == ["third=1", None]
    checks["TCP: partition per top-level site (c.test sees nothing of a.test's)"] = \
        frames[1] == "" and frame_c == ["third=1", None]
    checks["TCP: first party unaffected by third-party writes"] = \
        sorted(top_again[0].split("; ")) == ["first=1", "firstjs=1"] and top_again[1] == "first-party" and \
        cookies_sent("b.test", "/check")[0] in ("first=1; firstjs=1", "firstjs=1; first=1")
    checks["TCP: partition keeps its cookies and storage"] = \
        sorted(frames[2].split("; ")) == ["third=1", "thirdjs=1"] and \
        sorted(frame_a2[0].split("; ")) == ["third=1", "thirdjs=1"] and frame_a2[1] == "third-party-a"
    checks["TCP: partitioned cookies persist"] = "thirdjs" in partitioned_saved and "http://a.test" in partitioned_saved
    checks["HTTP cache partitioned by top-level site"] = img_hits == 2
    checks["SAA: hasStorageAccess() false in a third-party frame"] = has_access is False
    checks["SAA: requestStorageAccess() needs a user gesture"] = no_gesture == "NotAllowedError"
    checks["SAA: requestStorageAccess() after a click is granted"] = granted == "granted" and has_access_after is True
    checks["SAA: granted frame uses first-party cookies and storage"] = \
        sorted(after_grant[0].split("; ")) == ["first=1", "firstjs=1"] and after_grant[1] == "first-party"
    checks["SAA: grant applies to the next load"] = "first=1" in frames[3]
    checks["SAA: opener heuristic grants access"] = "first=1" not in frames[4] and "first=1" in frames[5]


# ---------------------------------------------------------------- 3: containers
def containers(base_port, checks):
    prof = tempfile.mkdtemp(prefix="m4-containers-")
    url = f"http://127.0.0.1:{base_port}"
    tab = lambda path, container: {"url": url + path, "title": path, "container": container}
    session = {"windows": [{"tabs": [tab("/default", 0)], "active": 0},
                           {"tabs": [tab("/work", 2)], "active": 0},
                           {"tabs": [tab("/shopping", 4)], "active": 0}]}
    Path(prof, "session.json").write_text(json.dumps(session))
    p = launch(prof, "--restore-session", "about:blank")
    seen = {}
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        handles = wait_for(lambda: len(d.handles()) >= 3 and d.handles())
        by_path = {}
        for h in handles:
            d.switch(h)
            path = wait_for(lambda: d.js("return location.pathname") not in (None, "blank") and
                            d.js("return location.pathname"))
            by_path[path] = h
        print("restored tabs:", sorted(by_path))
        for path, value in (("/default", "default"), ("/work", "work"), ("/shopping", "shopping")):
            d.switch(by_path[path])
            d.js(f"document.cookie='who={value}; max-age=3600'; localStorage.setItem('who','{value}')")
        for path in ("/default", "/work", "/shopping"):
            d.switch(by_path[path])
            d.get(url + path + "-again")
            seen[path] = d.js("return [document.cookie, localStorage.getItem('who')]")
        # A popup opened from the Work tab shares the Work container.
        d.switch(by_path["/work"])
        d.get(url + "/opener")
        before = set(d.handles())
        el = d.cmd("POST", "/element", {"using": "css selector", "value": "#pop"})[ELEMENT]
        d.cmd("POST", f"/element/{el}/click", {})
        popup = wait_for(lambda: list(set(d.handles()) - before))
        if popup:
            d.switch(popup[0])
            wait_for(lambda: d.js("return document.readyState") == "complete")
            seen["popup"] = d.js("return [document.cookie, localStorage.getItem('who')]")
        time.sleep(1)
    finally:
        stop(p)
    work_jar = Path(prof, "containers", "2", "cookie_jar.json")
    main_jar = Path(prof, "cookie_jar.json")
    work_saved = work_jar.read_text() if work_jar.exists() else ""
    main_saved = main_jar.read_text() if main_jar.exists() else ""
    saved_session = Path(prof, "session.json").read_text() if Path(prof, "session.json").exists() else ""
    shutil.rmtree(prof, ignore_errors=True)
    print("containers saw", seen)
    sent = {path: cookies_sent("127.0.0.1", path + "-again") for path in ("/default", "/work", "/shopping")}
    print("Cookie headers:", sent)
    checks["containers: each container sees only its own cookie"] = \
        seen.get("/default", [None])[0] == "who=default" and seen.get("/work", [None])[0] == "who=work" and \
        seen.get("/shopping", [None])[0] == "who=shopping"
    checks["containers: each container has its own localStorage"] = \
        [seen.get(k, [0, 0])[1] for k in ("/default", "/work", "/shopping")] == ["default", "work", "shopping"]
    checks["containers: HTTP cookies sent per container"] = \
        sent["/default"] == ["who=default"] and sent["/work"] == ["who=work"] and sent["/shopping"] == ["who=shopping"]
    checks["containers: popup stays in its opener's container"] = seen.get("popup") == ["who=work", "work"]
    checks["containers: container cookies persist apart from the default jar"] = \
        "work" in work_saved and "work" not in main_saved and "default" in main_saved
    checks["containers: session keeps the container of each tab"] = \
        '"container":2' in saved_session.replace(" ", "") and '"container":4' in saved_session.replace(" ", "")


# ---------------------------------------------------------------- 4: DNS over HTTPS
DOH_QUERIES = []


def dns_name(message, at):
    labels = []
    while message[at]:
        labels.append(message[at + 1: at + 1 + message[at]].decode())
        at += 1 + message[at]
    return ".".join(labels), at + 1


class Doh(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        query = self.rfile.read(int(self.headers["Content-Length"]))
        name, end = dns_name(query, 12)
        qtype = struct.unpack(">H", query[end:end + 2])[0]
        DOH_QUERIES.append((name, qtype))
        header = bytearray(query[:12])
        header[2] = 0x81
        if name == "doh-only.test" and qtype == 1:
            header[3] = 0x80
            header[6:8] = b"\x00\x01"
            answer = b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04\x7f\x00\x00\x01"
        else:
            header[3] = 0x83 if name != "doh-only.test" else 0x80  # NXDOMAIN, or no AAAA
            answer = b""
        body = bytes(header) + query[12:] + answer
        self.send_response(200)
        self.send_header("Content-Type", "application/dns-message")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def doh(base_port, checks):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Doh)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    uri = f"http://127.0.0.1:{srv.server_port}/dns-query"
    prof = tempfile.mkdtemp(prefix="m4-doh-")
    p = launch(prof, "--pref", "network_trr_mode=3", "--pref", f"network_trr_uri={uri}", "about:blank")
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.timeouts(15000)
        d.get(f"http://doh-only.test:{base_port}/check")
        resolved = d.js("return document.title")
        try:
            d.get(f"http://unknown-name.test:{base_port}/check")
        except Exception:
            pass
        unknown = d.js("return document.title")
        # Mode 0 (the default): the DoH server is never asked.
        d.get("servo:preferences")
        wait_for(lambda: d.js("return !!navigator.servo"))
        d.js("navigator.servo.setIntPreference('network_trr_mode', 0)")
        asked = len(DOH_QUERIES)
        try:
            d.get(f"http://other-name.test:{base_port}/check")
        except Exception:
            pass
        off_title = d.js("return document.title")
        asked_when_off = len(DOH_QUERIES) - asked
    finally:
        stop(p)
        srv.shutdown()
    shutil.rmtree(prof, ignore_errors=True)
    print("DoH queries:", DOH_QUERIES, "| titles", resolved, unknown, off_title)
    checks["DoH: strict mode resolves through the DoH server"] = resolved == "/check" and \
        ("doh-only.test", 1) in DOH_QUERIES and cookies_sent("doh-only.test", "/check")
    checks["DoH: strict mode fails a name the server cannot resolve"] = unknown != "/check" and \
        ("unknown-name.test", 1) in DOH_QUERIES
    checks["DoH: off mode does not ask the DoH server"] = asked_when_off == 0 and off_title != "/check"


# ---------------------------------------------------------------- 4: clearing all containers
EXT_KEY = json.loads((Path(__file__).resolve().parent / "fixtures/extensions/basic/manifest.json").read_text())["key"]


def crx_id(key_b64):
    import base64, hashlib
    digest = hashlib.sha256(base64.b64decode(key_b64)).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def clearing(base_port, checks):
    prof = tempfile.mkdtemp(prefix="m4-clear-")
    ext = Path(tempfile.mkdtemp(prefix="m4-ext-"))
    (ext / "manifest.json").write_text(json.dumps({
        "manifest_version": 3, "name": "cookie stores", "version": "1", "key": EXT_KEY,
        "permissions": ["cookies"], "host_permissions": ["<all_urls>"]}))
    (ext / "page.html").write_text("<!doctype html><title>ext</title>")
    ext_page = f"chrome-extension://{crx_id(EXT_KEY)}/page.html"
    url = f"http://127.0.0.1:{base_port}"
    tab = lambda path, container: {"url": url + path, "title": path, "container": container}

    def restore(tabs):
        Path(prof, "session.json").write_text(json.dumps(
            {"windows": [{"tabs": [t], "active": 0} for t in tabs]}))
        p = launch(prof, "--restore-session", "--install-extension", str(ext), "about:blank")
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        handles = wait_for(lambda: len(d.handles()) >= len(tabs) and d.handles())
        by_path = {}
        for h in handles:
            d.switch(h)
            path = wait_for(lambda: d.js("return location.pathname") not in (None, "blank") and
                            d.js("return location.pathname"))
            by_path[path] = h
        return p, d, by_path

    state = lambda d: d.js("return [document.cookie, localStorage.getItem('who')]")
    seen = {}
    p = None
    try:
        # First run: data in the default store (with a partitioned cookie), Work and Banking.
        p, d, tabs = restore([tab("/c-default", 0), tab("/c-work", 2), tab("/c-banking", 3)])
        for path, who in (("/c-default", "default"), ("/c-work", "work"), ("/c-banking", "banking")):
            d.switch(tabs[path])
            d.js(f"document.cookie='who={who}; max-age=3600'; localStorage.setItem('who','{who}')")
        d.switch(tabs["/c-default"])
        d.get(url + "/embedlocal")
        wait_for(lambda: cookies_sent("localhost", "/frame"))

        # Storage events: the default-container listener hears its own container only.
        d.get(url + "/listen")
        listener = tabs["/c-default"]
        d.switch(tabs["/c-work"])
        d.get(url + "/listen")
        d.js("localStorage.setItem('from','work')")
        other = d.cmd("POST", "/window/new", {"type": "window"})["handle"]
        d.switch(other)
        d.get(url + "/embedlocal")
        wait_for(lambda: len(cookies_sent("localhost", "/frame")) >= 2)
        # 127.0.0.1 framed under localhost: same origin as the listener, other partition.
        d.get(f"http://localhost:{base_port}/embedip")
        wait_for(lambda: len(cookies_sent("127.0.0.1", "/check")) >= 1)
        d.cmd("POST", "/frame", {"id": 0})
        d.js("localStorage.setItem('from','partitioned-frame')")
        d.cmd("POST", "/frame/parent", {})
        d.get(url + "/check")
        d.js("localStorage.setItem('from','default')")
        d.switch(listener)
        seen["events"] = wait_for(lambda: d.js("return window.events").__contains__("from=default") and
                                  d.js("return window.events"), timeout=5) or d.js("return window.events")
        d.switch(other)

        # Extension cookies API per store.
        d.get(ext_page)
        wait_for(lambda: d.js("return !!(window.chrome && chrome.cookies)"))
        get_all = "return chrome.cookies.getAll({url: arguments[0], storeId: arguments[1]})" \
                  ".then(cs => cs.map(c => c.name + '=' + c.value + '@' + c.storeId).sort().join(';'))"
        seen["ext default"] = d.js(get_all.replace(", storeId: arguments[1]", ""), url + "/")
        seen["ext work"] = d.js(get_all, url + "/", "container-2")
        seen["ext stores"] = d.js("return chrome.cookies.getAllCookieStores().then(s => s.map(x => x.id).join(','))")
        d.js("return chrome.cookies.set({url: arguments[0], name: 'ext', value: '1', storeId: 'container-3'})", url + "/")
        seen["ext set banking"] = d.js(get_all, url + "/", "container-3")
        d.js("return chrome.cookies.remove({url: arguments[0], name: 'who', storeId: 'container-2'})", url + "/")
        seen["ext removed work"] = d.js(get_all, url + "/", "container-2")
        seen["ext bad store"] = d.js("return chrome.cookies.getAll({url: arguments[0], storeId: 'container-99'})"
                                     ".then(() => 'ok', e => 'rejected')", url + "/")
        d.switch(tabs["/c-work"])
        d.js("document.cookie='who=work; max-age=3600'")
        stop(p)

        banking_dir = Path(prof, "containers", "3")
        banking_jar = (banking_dir / "cookie_jar.json").read_text() if (banking_dir / "cookie_jar.json").exists() else ""
        seen["banking saved"] = "banking" in banking_jar and "ext" in banking_jar

        # Second run: Banking is not started. Clear everything from the settings page.
        p, d, tabs = restore([tab("/c-default", 0), tab("/c-work", 2)])
        d.switch(tabs["/c-work"])
        d.get(url + "/img")
        d.get(url + "/img")
        hits_before = HITS.get(("127.0.0.1", "/cached.png"), 0)
        seen["before"] = {path: (d.switch(h), d.get(url + path + "-before"), state(d))[2] for path, h in tabs.items()}
        d.switch(tabs["/c-default"])
        d.get("servo:preferences")
        wait_for(lambda: d.js("return !!navigator.servo"))
        d.js("navigator.servo.clearSiteData(); navigator.servo.clearCache()")
        seen["after"] = {path: (d.switch(h), d.get(url + path + "-after"), state(d))[2] for path, h in tabs.items()}
        d.switch(tabs["/c-work"])
        d.get(url + "/img")
        hits_after = HITS.get(("127.0.0.1", "/cached.png"), 0)
        d.switch(tabs["/c-default"])
        frames_before = len(cookies_sent("localhost", "/frame"))
        d.get(url + "/embedlocal")
        wait_for(lambda: len(cookies_sent("localhost", "/frame")) > frames_before)
        seen["frame after"] = cookies_sent("localhost", "/frame")[-1]
        seen["banking dir after"] = banking_dir.exists()
    finally:
        if p:
            stop(p)
        shutil.rmtree(prof, ignore_errors=True)
        shutil.rmtree(ext, ignore_errors=True)
    print("clearing:", seen, "| image hits before/after clearCache", hits_before, hits_after)
    frames = cookies_sent("localhost", "/frame")
    checks["clear: partitioned cookie present before"] = "third=1" in frames[1] if len(frames) > 1 else False
    checks["events: storage events stay in their container and partition"] = \
        seen.get("events") == ["from=default"]
    checks["ext cookies: default store"] = seen.get("ext default") == "who=default@0"
    checks["ext cookies: container store by storeId"] = seen.get("ext work") == "who=work@container-2"
    checks["ext cookies: getAllCookieStores lists containers"] = \
        seen.get("ext stores", "").startswith("0,container-1,container-2")
    checks["ext cookies: set and remove in a container store"] = \
        seen.get("ext set banking") == "ext=1@container-3;who=banking@container-3" and seen.get("ext removed work") == ""
    checks["ext cookies: unknown store rejected"] = seen.get("ext bad store") == "rejected"
    checks["clear: data present in every container before"] = seen.get("before") == {
        "/c-default": ["who=default", "default"], "/c-work": ["who=work", "work"]} and seen.get("banking saved")
    checks["clear: settings page clears every running container"] = seen.get("after") == {
        "/c-default": ["", None], "/c-work": ["", None]}
    checks["clear: partitioned cookies cleared"] = seen.get("frame after") == ""
    checks["clear: stopped container's files deleted"] = seen.get("banking dir after") is False
    checks["clear: cache cleared in containers"] = hits_after == hits_before + 1


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    checks = {}
    only = sys.argv[1:] or ["tcp", "containers", "clearing", "doh"]
    if "tcp" in only:
        partitioning(srv.server_port, checks)
    if "containers" in only:
        containers(srv.server_port, checks)
    if "clearing" in only:
        clearing(srv.server_port, checks)
    if "doh" in only:
        doh(srv.server_port, checks)
    ok = True
    for name, passed in checks.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= bool(passed)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
