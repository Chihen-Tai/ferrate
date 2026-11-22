#!/usr/bin/env python3
"""E2E: M4 content features (ADR-0023).
- Reader View: about:reader?url= parses a local article with Readability and renders it with
  Firefox's reader styles; settings persist; the article never reaches web pages; page script
  and event handlers in the article do not run.
- PDF viewer: an inline PDF opens in pdf.js (not downloaded); an attachment PDF is downloaded;
  a viewer whose temporary file is gone reloads the PDF.
- Import: bookmarks, history and cookies from a synthetic Firefox profile (open, with an
  uncheckpointed WAL) and bookmarks and history from a synthetic Chrome profile; a second import
  adds nothing; web pages cannot trigger an import. Only a synthetic home is ever read.
- Sync: against a local mock of the token server and syncstorage (Hawk-verified, records
  encrypted as Firefox does): remote records arrive in places.sqlite, local ones are uploaded.
"""
import base64, hashlib, hmac, http.server, json, os, secrets, shutil, signal, sqlite3, subprocess, sys, \
    tempfile, threading, time, urllib.parse
from pathlib import Path
import wd

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7041 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))
READABILITY = SHELL.resolve().parents[2] / "resources/resource_protocol/reader/Readability-readerable.js"

PARAGRAPH = ("The committee met on Tuesday to review the proposal in detail, and members spent most "
             "of the afternoon on the budget, the schedule and the risks that the engineers raised. ")
ARTICLE = f"""<!doctype html><html lang="en"><head><title>Committee Report</title>
<script>window.pageScriptRan = true;</script></head><body>
<nav><a href="/">Home</a> <a href="/about">About</a></nav>
<article><h1>Committee Report</h1><p class="byline">By Ada Lovelace</p>
{''.join(f'<p>{PARAGRAPH * 3} Paragraph {i}. ZEBRA-{i}</p>' for i in range(8))}
<p><img src="/pixel.png" onerror="window.parent.pwned = 1" alt="figure"> Figure caption text that is long enough to stay.</p>
<p><a href="javascript:window.pwned=2">bad link</a> and a <a href="https://example.com/">good link</a>.</p>
<script>window.articleScriptRan = true;</script>
</article><footer>Copyright</footer></body></html>"""
HOME = "<!doctype html><title>Home</title><p>Welcome. <a href='/article'>Read</a></p>"


def make_pdf(pages):
    """A small PDF with one line of Helvetica text per page."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] /Count {len(pages)} >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


PDF = make_pdf(["Ferrate PDF test page one", "Second page of the test"])

# ------------------------------------------------------------------------------------------
# Sync mock: token server + storage, with Firefox's record encryption.

KB = bytes(range(32))
HAWK_ID, HAWK_KEY = "hawk-id-1", "hawk-key-secret"


def hkdf(ikm, info, length, salt=b""):
    prk = hmac.new(salt or b"\0" * 32, ikm, hashlib.sha256).digest()
    out, block = b"", b""
    for counter in range(1, -(-length // 32) + 1):
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
    return out[:length]


def openssl(args, data):
    return subprocess.run(["openssl", "enc", "-aes-256-cbc", *args], input=data, capture_output=True, check=True).stdout


def encrypt(keys, record):
    iv = secrets.token_bytes(16)
    ciphertext = base64.b64encode(openssl(["-K", keys[0].hex(), "-iv", iv.hex()], json.dumps(record).encode())).decode()
    mac = hmac.new(keys[1], ciphertext.encode(), hashlib.sha256).hexdigest()
    return json.dumps({"ciphertext": ciphertext, "IV": base64.b64encode(iv).decode(), "hmac": mac})


def decrypt(keys, payload):
    payload = json.loads(payload)
    assert hmac.new(keys[1], payload["ciphertext"].encode(), hashlib.sha256).hexdigest() == payload["hmac"]
    return json.loads(openssl(["-d", "-K", keys[0].hex(), "-iv", base64.b64decode(payload["IV"]).hex()],
                              base64.b64decode(payload["ciphertext"])))


ROOT_KEYS = (lambda k: (k[:32], k[32:]))(hkdf(KB, b"identity.mozilla.com/picl/v1/oldsync", 64))
COLLECTION_KEYS = (secrets.token_bytes(32), secrets.token_bytes(32))


class SyncStore:
    def __init__(self):
        self.collections = {}
        self.errors = []
        self.requests = []

    def put(self, collection, bso_id, payload, modified=None):
        modified = round(time.time(), 2) if modified is None else modified
        self.collections.setdefault(collection, {})[bso_id] = {"id": bso_id, "payload": payload, "modified": modified}

    def seed(self):
        meta = {"syncID": "abcdefghijkl", "storageVersion": 5,
                "engines": {"bookmarks": {"version": 2, "syncID": "bbbbbbbbbbbb"},
                            "history": {"version": 1, "syncID": "hhhhhhhhhhhh"}}, "declined": []}
        self.put("meta", "global", json.dumps(meta))
        keys = {"id": "keys", "collection": "crypto", "collections": {},
                "default": [base64.b64encode(k).decode() for k in COLLECTION_KEYS]}
        self.put("crypto", "keys", encrypt(ROOT_KEYS, keys))
        now_us = int(time.time() * 1e6)
        for record in [
            {"id": "remotehist01", "histUri": "https://remote.example/visited-elsewhere", "title": "Visited Elsewhere",
             "visits": [{"date": now_us - 3_600_000_000, "type": 1}]},
        ]:
            self.put("history", record["id"], encrypt(COLLECTION_KEYS, record))
        for record in [
            {"id": "toolbar", "type": "folder", "parentid": "places", "title": "toolbar", "children": ["remotefolder"]},
            {"id": "remotebmark1", "type": "bookmark", "parentid": "remotefolder", "title": "Remote Bookmark",
             "bmkUri": "https://remote.example/bookmarked", "dateAdded": int(time.time() * 1000)},
            {"id": "remotefolder", "type": "folder", "parentid": "toolbar", "title": "Remote Folder",
             "children": ["remotebmark1"]},
        ]:
            self.put("bookmarks", record["id"], encrypt(COLLECTION_KEYS, record))


STORE = SyncStore()


def check_hawk(handler, body):
    header = handler.headers.get("Authorization", "")
    if not header.startswith("Hawk "):
        return False
    fields = dict(part.strip().split("=", 1) for part in header[5:].split(","))
    fields = {key: value.strip('"') for key, value in fields.items()}
    if fields.get("id") != HAWK_ID:
        return False
    host, port = handler.headers["Host"].rsplit(":", 1)
    payload_hash = ""
    if body:
        content_type = handler.headers.get("Content-Type", "").split(";")[0].strip().lower()
        payload_hash = base64.b64encode(hashlib.sha256(
            f"hawk.1.payload\n{content_type}\n".encode() + body + b"\n").digest()).decode()
        if fields.get("hash") != payload_hash:
            return False
    normalized = (f"hawk.1.header\n{fields['ts']}\n{fields['nonce']}\n{handler.command}\n{handler.path}\n"
                  f"{host.lower()}\n{port}\n{payload_hash}\n{fields.get('ext', '')}\n")
    mac = base64.b64encode(hmac.new(HAWK_KEY.encode(), normalized.encode(), hashlib.sha256).digest()).decode()
    return hmac.compare_digest(mac, fields.get("mac", "")) and abs(int(fields["ts"]) - time.time()) < 60


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    cookies_seen = []

    def send(self, code, body, content_type="text/html", extra=()):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path)
        if path.path.startswith(("/token", "/storage")):
            return self.sync("GET", b"")
        if path.path == "/article":
            return self.send(200, ARTICLE)
        if path.path == "/pixel.png":
            return self.send(404, "")
        if path.path == "/doc.pdf":
            return self.send(200, PDF, "application/pdf")
        if path.path == "/attach.pdf":
            return self.send(200, PDF, "application/pdf", [("Content-Disposition", 'attachment; filename="attach.pdf"')])
        if path.path == "/cookies":
            H.cookies_seen.append(self.headers.get("Cookie", ""))
        return self.send(200, HOME)

    def do_POST(self):
        return self.sync("POST", self.rfile.read(int(self.headers.get("Content-Length", 0))))

    def do_PUT(self):
        return self.sync("PUT", self.rfile.read(int(self.headers.get("Content-Length", 0))))

    def sync(self, method, body):
        path = urllib.parse.urlparse(self.path)
        STORE.requests.append(f"{method} {path.path}")
        if path.path == "/token/1.0/sync/1.5":
            key_id = self.headers.get("X-KeyID", "")
            expected = base64.urlsafe_b64encode(hashlib.sha256(KB).digest()[:16]).rstrip(b"=").decode()
            if self.headers.get("Authorization") != "Bearer test-access-token" or not key_id.endswith("-" + expected):
                STORE.errors.append("token: bad credentials " + key_id)
                return self.send(401, '{"status":"invalid-credentials"}', "application/json")
            host = self.headers["Host"]
            return self.send(200, json.dumps({"id": HAWK_ID, "key": HAWK_KEY, "uid": 42, "duration": 3600,
                                              "api_endpoint": f"http://{host}/storage/1.5/42", "hashalg": "sha256"}),
                             "application/json")
        if not check_hawk(self, body):
            STORE.errors.append(f"hawk: bad signature on {method} {self.path}")
            return self.send(401, "{}", "application/json")
        parts = path.path.split("/")[4:]  # /storage/1.5/42/storage/<collection>[/<id>]
        if parts[:1] == ["info"]:
            return self.send(200, json.dumps({c: max(b["modified"] for b in v.values()) for c, v in STORE.collections.items()}),
                             "application/json")
        collection, bso_id = parts[1], (parts[2] if len(parts) > 2 else None)
        bsos = STORE.collections.get(collection, {})
        modified = f"{max([b['modified'] for b in bsos.values()] or [0]):.2f}"
        if method == "GET" and bso_id:
            return self.send(200, json.dumps(bsos[bso_id]), "application/json") if bso_id in bsos else \
                self.send(404, "{}", "application/json")
        if method == "GET":
            query = urllib.parse.parse_qs(path.query)
            newer = float(query.get("newer", ["0"])[0])
            items = [b for b in bsos.values() if b["modified"] > newer]
            result = items if "full" in query else [b["id"] for b in items]
            return self.send(200, json.dumps(result), "application/json", [("X-Last-Modified", modified)])
        if method == "PUT":
            STORE.put(collection, bso_id, json.loads(body)["payload"])
            return self.send(200, json.dumps(time.time()), "application/json")
        success, now = [], round(time.time(), 2)
        for bso in json.loads(body):
            STORE.put(collection, bso["id"], bso["payload"], now)
            success.append(bso["id"])
        now = f"{now:.2f}"
        return self.send(200, json.dumps({"modified": now, "success": success, "failed": {}}), "application/json",
                         [("X-Last-Modified", now)])

    def log_message(self, *a):
        pass


def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_port


# ------------------------------------------------------------------------------------------
# Synthetic browser profiles.

PRTIME = lambda days_ago: int((time.time() - days_ago * 86400) * 1e6)


def firefox_profile(home):
    profile = home / "Library/Application Support/Firefox/Profiles/t3st.default-release"
    profile.mkdir(parents=True)
    db = sqlite3.connect(profile / "places.sqlite")
    db.executescript("""
        PRAGMA journal_mode = WAL;
        CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR, rev_host LONGVARCHAR,
            visit_count INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0, typed INTEGER DEFAULT 0, frecency INTEGER DEFAULT -1,
            last_visit_date INTEGER, guid TEXT, url_hash INTEGER DEFAULT 0);
        CREATE TABLE moz_historyvisits (id INTEGER PRIMARY KEY, from_visit INTEGER, place_id INTEGER, visit_date INTEGER,
            visit_type INTEGER, session INTEGER);
        CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER, parent INTEGER, position INTEGER,
            title LONGVARCHAR, keyword_id INTEGER, folder_type TEXT, dateAdded INTEGER, lastModified INTEGER, guid TEXT);
        INSERT INTO moz_bookmarks (id, type, parent, position, title, guid) VALUES
            (1, 2, 0, 0, '', 'root________'), (2, 2, 1, 0, 'menu', 'menu________'), (3, 2, 1, 1, 'toolbar', 'toolbar_____'),
            (4, 2, 1, 2, 'tags', 'tags________'), (5, 2, 1, 3, 'unfiled', 'unfiled_____'), (6, 2, 1, 4, 'mobile', 'mobile______');
    """)
    places = [(10, "https://ff.example/one", "FF One", "ffplace00001"), (11, "https://ff.example/two", "FF Two", "ffplace00002"),
              (12, "place:sort=8", "Recent", "ffplace00003"), (13, "https://ff.example/bookmarked", "FF Bookmarked", "ffplace00004")]
    db.executemany("INSERT INTO moz_places (id, url, title, guid) VALUES (?, ?, ?, ?)", places)
    db.executemany("INSERT INTO moz_historyvisits (place_id, visit_date, visit_type) VALUES (?, ?, 1)",
                   [(10, PRTIME(1)), (10, PRTIME(2)), (11, PRTIME(40)), (12, PRTIME(1))])
    db.executemany("INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, dateAdded, lastModified, guid) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   [(20, 2, None, 3, 0, "FF Folder", PRTIME(5), PRTIME(5), "fffolder0001"),
                    (21, 1, 13, 20, 0, "FF Bookmarked", PRTIME(5), PRTIME(5), "ffbookmark01"),
                    (22, 1, 10, 2, 0, "FF One (menu)", PRTIME(5), PRTIME(5), "ffbookmark02"),
                    (23, 1, 12, 5, 0, "Smart query", PRTIME(5), PRTIME(5), "ffbookmark03")])
    db.commit()
    # Left open with the last rows only in the write-ahead log, as while Firefox runs.
    db.execute("PRAGMA wal_autocheckpoint = 0")
    db.execute("INSERT INTO moz_places (id, url, title, guid) VALUES (14, 'https://ff.example/in-wal', 'In WAL', 'ffplace00005')")
    db.execute("INSERT INTO moz_historyvisits (place_id, visit_date, visit_type) VALUES (14, ?, 1)", (PRTIME(0),))
    db.commit()

    cookies = sqlite3.connect(profile / "cookies.sqlite")
    cookies.execute("CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, originAttributes TEXT, name TEXT, value TEXT, "
                    "host TEXT, path TEXT, expiry INTEGER, lastAccessed INTEGER, creationTime INTEGER, isSecure INTEGER, "
                    "isHttpOnly INTEGER, inBrowserElement INTEGER, sameSite INTEGER, rawSameSite INTEGER, schemeMap INTEGER)")
    cookies.executemany("INSERT INTO moz_cookies (name, value, host, path, expiry, isSecure, isHttpOnly, sameSite) "
                        "VALUES (?, ?, ?, ?, ?, 0, 0, 0)",
                        [("imported", "yes", "localhost", "/", int(time.time()) + 86400 * 30),
                         ("expired", "no", "localhost", "/", int(time.time()) - 10)])
    cookies.commit()
    cookies.close()
    (profile / "logins.json").write_text('{"logins": [{"hostname": "https://ff.example", "encryptedPassword": "MDIE..."}]}')
    return profile, db


def chrome_profile(home):
    profile = home / "Library/Application Support/Google/Chrome/Default"
    profile.mkdir(parents=True)
    webkit = lambda days_ago: PRTIME(days_ago) + 11_644_473_600_000_000
    db = sqlite3.connect(profile / "History")
    db.executescript("""
        CREATE TABLE urls (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR, visit_count INTEGER DEFAULT 0,
            typed_count INTEGER DEFAULT 0, last_visit_time INTEGER, hidden INTEGER DEFAULT 0);
        CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER, from_visit INTEGER, transition INTEGER);
    """)
    db.executemany("INSERT INTO urls (id, url, title) VALUES (?, ?, ?)",
                   [(1, "https://chrome.example/a", "Chrome A"), (2, "chrome://settings/", "Settings")])
    db.executemany("INSERT INTO visits (url, visit_time, transition) VALUES (?, ?, ?)",
                   [(1, webkit(3), 0x30000001), (1, webkit(1), 0), (2, webkit(1), 1)])
    db.commit()
    db.close()
    bookmarks = {"roots": {
        "bookmark_bar": {"type": "folder", "name": "Bookmarks bar", "guid": "00000000-0000-4000-a000-000000000001", "children": [
            {"type": "url", "name": "Chrome Bar Link", "url": "https://chrome.example/bar", "guid": "6b3f0e0a-0000-4000-a000-000000000002",
             "date_added": str(webkit(2))},
            {"type": "folder", "name": "Chrome Folder", "guid": "6b3f0e0a-0000-4000-a000-000000000003", "children": [
                {"type": "url", "name": "Nested", "url": "https://chrome.example/nested", "guid": "6b3f0e0a-0000-4000-a000-000000000004",
                 "date_added": str(webkit(2))}]}]},
        "other": {"type": "folder", "name": "Other", "guid": "00000000-0000-4000-a000-000000000002", "children": [
            {"type": "url", "name": "JS", "url": "javascript:alert(1)", "guid": "6b3f0e0a-0000-4000-a000-000000000005"}]},
        "synced": {"type": "folder", "name": "Mobile", "guid": "00000000-0000-4000-a000-000000000003", "children": []}}}
    (profile / "Bookmarks").write_text(json.dumps(bookmarks))
    return profile


# ------------------------------------------------------------------------------------------

def launch(prof, env, downloads):
    return subprocess.Popen([str(SHELL), "--config-dir", str(prof), f"--webdriver={PORT}", "--download-dir", str(downloads),
                             "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)


def terminate(p):
    p.send_signal(signal.SIGTERM)
    try:
        return p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill(); p.wait()
        return "timeout"


def wait(d, script, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = d.js(script)
            if value:
                return value
        except Exception:
            pass
        time.sleep(0.3)
    return None


def current_url(d):
    return d.cmd("GET", "/url")


def reader_checks(d, base, prof, checks):
    readerable = READABILITY.read_text() + "\nreturn isProbablyReaderable(document);"
    d.get(f"{base}/article")
    checks["readerable check: article page"] = d.js(readerable) is True
    d.get(f"{base}/home")
    checks["readerable check: short home page is not"] = d.js(readerable) is False

    # about:reader?url= without a parsed article loads the page, parses it and comes back.
    reader = "servo:reader?url=" + urllib.parse.quote(f"{base}/article", safe="")
    d.get(reader)
    title = wait(d, "const t = document.querySelector('.reader-title'); return t && t.textContent")
    print("reader title:", title, "url:", current_url(d))
    checks["Reader View shows the article title"] = title == "Committee Report"
    info = d.js("""const c = document.querySelector('.moz-reader-content');
        return {paragraphs: c.querySelectorAll('p').length, zebra: c.textContent.includes('ZEBRA-7'),
          nav: c.textContent.includes('About'), byline: document.querySelector('.reader-credits').textContent,
          domain: document.querySelector('.reader-domain').textContent,
          time: document.querySelector('.reader-estimated-time').textContent,
          scripts: document.querySelectorAll('.moz-reader-content script').length,
          handlers: document.querySelectorAll('.moz-reader-content [onerror]').length,
          jsLinks: [...document.querySelectorAll('.moz-reader-content a')].filter(a => a.getAttribute('href') && a.getAttribute('href').startsWith('javascript')).length,
          goodLink: !!document.querySelector('.moz-reader-content a[href="https://example.com/"]'),
          fontSize: getComputedStyle(document.body).getPropertyValue('--font-size').trim(),
          scheme: document.body.className, pwned: window.pwned || null, ran: window.articleScriptRan || window.pageScriptRan || null,
          css: getComputedStyle(document.querySelector('.container')).maxWidth}""")
    print("reader content:", info)
    checks["Reader View keeps the article, drops navigation"] = info["paragraphs"] >= 8 and info["zebra"] and not info["nav"]
    checks["byline, domain and reading time"] = "Ada Lovelace" in info["byline"] and info["domain"] == "127.0.0.1" and "minute" in info["time"]
    checks["no script, handlers or javascript: links from the page"] = \
        info["scripts"] == 0 and info["handlers"] == 0 and info["jsLinks"] == 0 and info["goodLink"] and \
        info["pwned"] is None and info["ran"] is None
    checks["Firefox reader styles applied (default 20px, light/dark theme)"] = info["fontSize"] == "20px" and \
        any(scheme in info["scheme"] for scheme in ("light", "dark"))

    # Settings: larger text and sepia persist to reader.json and apply on the next article.
    d.js("document.querySelector('.text-size-plus-button').click();"
         "document.querySelector('.colors-button').click();"
         "document.querySelector('.sepia-button').click();"
         "const s = document.getElementById('content-width-slider'); s.value = 5; s.dispatchEvent(new Event('change'));")
    time.sleep(1)
    stored = json.loads((prof / "reader.json").read_text()) if (prof / "reader.json").exists() else {}
    print("reader.json:", stored)
    d.get(f"{base}/home")
    d.get(reader)
    after = wait(d, """const t = document.querySelector('.reader-title'); return t && t.textContent &&
        [getComputedStyle(document.body).getPropertyValue('--font-size').trim(), document.body.className,
         getComputedStyle(document.body).getPropertyValue('--content-width').trim()]""")
    print("after settings:", after)
    checks["reader settings persist (size, sepia, width)"] = stored.get("font_size") == 6 and \
        stored.get("color_scheme") == "sepia" and after and after[0] == "22px" and "sepia" in after[1] and after[2] == "40em"

    # A web page cannot read the parsed article through servo:reader.
    d.get(f"{base}/home")
    leaked = d.js(f"""return fetch({json.dumps(reader)}).then(r => r.text()).then(t => t.includes('ZEBRA-3'), e => 'blocked')""")
    print("web page fetching servo:reader sees the article:", leaked)
    checks["web pages cannot read parsed articles"] = leaked in (False, "blocked")


def pdf_checks(d, base, prof, downloads, checks):
    d.get(f"{base}/doc.pdf")
    state = wait(d, """const a = window.PDFViewerApplication; return a && a.pagesCount === 2 &&
        document.querySelectorAll('.textLayer span').length > 0 && location.href""", timeout=40)
    print("PDF viewer:", state)
    checks["inline PDF opens in the pdf.js viewer"] = bool(state) and state.startswith("resource:///pdfjs/web/viewer.html")
    text = d.js("return document.querySelector('.textLayer') && document.querySelector('.textLayer').textContent")
    checks["PDF text is extracted"] = bool(text) and "Ferrate PDF test page one" in text
    rendered = d.js("""const c = document.querySelector('.page canvas'); if (!c) return 0;
        const data = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let dark = 0;
        for (let i = 0; i < data.length; i += 4) if (data[i] < 128 && data[i + 3] > 0) dark++; return dark""")
    print("dark pixels on page 1:", rendered)
    checks["PDF page is painted (glyphs drawn)"] = (rendered or 0) > 200
    checks["inline PDF is not downloaded"] = not any(downloads.iterdir())

    d.get(f"{base}/home")
    d.get(f"{base}/attach.pdf")
    deadline = time.time() + 15
    while time.time() < deadline and not (downloads / "attach.pdf").exists():
        time.sleep(0.3)
    checks["attachment PDF is downloaded, page stays"] = (downloads / "attach.pdf").exists() and \
        current_url(d) == f"{base}/home"

    expired = ("resource:///pdfjs/web/viewer.html?file=" + urllib.parse.quote("resource:///pdfjs-data/00ff/doc.pdf", safe="") +
               "&src=" + urllib.parse.quote(f"{base}/doc.pdf", safe=""))
    d.get(expired)
    again = wait(d, "const a = window.PDFViewerApplication; return a && a.pagesCount === 2 && !location.href.includes('00ff')",
                 timeout=40)
    if not again:
        print("expired viewer ended at:", current_url(d), d.js("return window.PDFViewerApplication && PDFViewerApplication.pagesCount"))
    checks["a viewer whose file expired reloads the PDF"] = bool(again)


def import_checks(d, base, prof, ff_db, checks):
    d.get(f"{base}/home")
    forged = d.js("""return Promise.all([fetch('servo:import-run?path=x&history=1').then(r => r.text()),
        fetch('servo:import').then(r => r.text())]).then(([run, page]) => [run, page.includes('"token":""')],
        e => ['blocked', true])""")
    print("web page calling import:", forged)
    checks["web pages cannot start an import"] = forged[0] in ('{"error":"forbidden"}', "blocked") and forged[1]

    d.get("servo:import")
    sources = wait(d, "const r = document.querySelectorAll('input[name=source]'); return r.length && [...r].map(i => i.parentNode.textContent)")
    print("import sources:", sources)
    checks["synthetic Firefox and Chrome profiles found"] = bool(sources) and len(sources) == 2

    def run(browser, cookies):
        d.js(f"""document.querySelector('input[name=source][data-browser={browser}]').checked = true;
            document.getElementById('cookies').checked = {str(cookies).lower()};
            document.getElementById('result').dataset.result = '';
            document.getElementById('import').click();""")
        return json.loads(wait(d, "return document.getElementById('result').dataset.result") or "{}")

    first = run("firefox", True)
    print("Firefox import:", first)
    db = sqlite3.connect(prof / "places.sqlite")
    urls = dict(db.execute("SELECT url, visit_count FROM moz_places"))
    marks = {title: guid for title, guid in db.execute("SELECT title, guid FROM moz_bookmarks WHERE type = 1")}
    folder_parent = db.execute("SELECT p.guid FROM moz_bookmarks b JOIN moz_bookmarks p ON p.id = b.parent "
                               "WHERE b.guid = 'fffolder0001'").fetchone()
    db.close()
    print("places after Firefox import:", urls, marks, folder_parent)
    checks["Firefox history imported (incl. rows only in the WAL), place: URLs skipped"] = \
        urls.get("https://ff.example/one") == 2 and urls.get("https://ff.example/two") == 1 and \
        urls.get("https://ff.example/in-wal") == 1 and not any(u.startswith("place:") for u in urls)
    checks["Firefox bookmarks imported with folders and GUIDs"] = marks.get("FF Bookmarked") == "ffbookmark01" and \
        marks.get("FF One (menu)") == "ffbookmark02" and "Smart query" not in marks and folder_parent == ("toolbar_____",)
    checks["counts reported"] = first.get("bookmarks") == 3 and first.get("history") == 3 and first.get("cookies") == 1
    ff_db.close()

    again = run("firefox", False)
    print("second Firefox import:", again)
    checks["a second import adds nothing"] = again.get("bookmarks") == 0 and again.get("visits") == 0

    chrome = run("chrome", False)
    print("Chrome import:", chrome)
    db = sqlite3.connect(prof / "places.sqlite")
    urls = dict(db.execute("SELECT url, visit_count FROM moz_places"))
    nested = db.execute("SELECT p.title FROM moz_bookmarks b JOIN moz_bookmarks p ON p.id = b.parent "
                        "WHERE b.title = 'Nested'").fetchone()
    bar = db.execute("SELECT p.guid FROM moz_bookmarks b JOIN moz_bookmarks p ON p.id = b.parent "
                     "WHERE b.title = 'Chrome Bar Link'").fetchone()
    js = db.execute("SELECT COUNT(*) FROM moz_places WHERE url LIKE 'javascript:%' OR url LIKE 'chrome:%'").fetchone()[0]
    db.close()
    checks["Chrome history and bookmarks imported"] = urls.get("https://chrome.example/a") == 2 and \
        nested == ("Chrome Folder",) and bar == ("toolbar_____",) and js == 0 and chrome.get("bookmarks") == 3

    d.get(f"http://localhost:{base.rsplit(':', 1)[1]}/cookies")
    print("cookies sent to localhost:", H.cookies_seen[-1:])
    checks["Firefox cookies imported (expired ones skipped)"] = bool(H.cookies_seen) and \
        "imported=yes" in H.cookies_seen[-1] and "expired" not in H.cookies_seen[-1]


def sync_checks(d, base, prof, checks):
    d.get(f"{base}/home")
    forged = d.js("return fetch('servo:sync-run').then(r => r.text(), e => 'blocked')")
    checks["web pages cannot start a sync"] = forged in ('{"error":"forbidden"}', "blocked")
    d.get(f"{base}/article")  # a local visit to upload

    def sync_now():
        d.get("servo:sync")
        wait(d, "return !document.getElementById('syncNow').disabled")
        d.js("document.getElementById('syncNow').click()")
        return json.loads(wait(d, "return document.getElementById('result').dataset.result", timeout=60) or "{}")

    first = sync_now()
    print("first sync:", first, "server errors:", STORE.errors)
    db = sqlite3.connect(prof / "places.sqlite")
    remote_hist = db.execute("SELECT visit_count FROM moz_places WHERE url = 'https://remote.example/visited-elsewhere'").fetchone()
    remote_mark = db.execute("SELECT f.title, t.guid FROM moz_bookmarks b JOIN moz_bookmarks f ON f.id = b.parent "
                             "JOIN moz_bookmarks t ON t.id = f.parent WHERE b.guid = 'remotebmark1'").fetchone()
    db.close()
    checks["sync: remote history merged"] = remote_hist == (1,)
    checks["sync: remote bookmark merged into its folder on the toolbar"] = remote_mark == ("Remote Folder", "toolbar_____")
    sent = {bso_id: decrypt(COLLECTION_KEYS, bso["payload"]) for bso_id, bso in STORE.collections.get("history", {}).items()}
    uploaded_urls = {record["histUri"] for record in sent.values()}
    marks = {bso_id: decrypt(COLLECTION_KEYS, bso["payload"]) for bso_id, bso in STORE.collections.get("bookmarks", {}).items()}
    toolbar = marks.get("toolbar", {})
    print("uploaded history:", sorted(uploaded_urls)[:6], "bookmarks on server:", sorted(marks))
    checks["sync: local history uploaded, encrypted with the collection key"] = f"{base}/article" in uploaded_urls
    checks["sync: local bookmarks uploaded with their parent folders"] = marks.get("ffbookmark01", {}).get("parentid") == "fffolder0001" and \
        "fffolder0001" in toolbar.get("children", []) and "remotefolder" in toolbar.get("children", [])
    checks["sync: Hawk signatures and token exchange verified by the server"] = not STORE.errors and first.get("error") is None

    before = len(STORE.requests)
    second = sync_now()
    print("second sync:", second)
    checks["sync: a second sync neither resends nor receives its own records"] = second.get("bookmarks_sent") == 0 and \
        second.get("bookmarks_received") == 0 and second.get("history_received") == 0 and not STORE.errors and len(STORE.requests) > before


def main():
    port = server()
    base = f"http://127.0.0.1:{port}"
    STORE.seed()
    root = Path(tempfile.mkdtemp(prefix="m4content-"))
    prof, home, downloads = root / "profile", root / "home", root / "downloads"
    for path in (prof, home, downloads):
        path.mkdir()
    _, ff_db = firefox_profile(home)
    chrome_profile(home)
    (prof / "sync.json").write_text(json.dumps({"token_server": f"{base}/token/1.0/sync/1.5",
                                                "access_token": "test-access-token", "kb": KB.hex()}))
    env = dict(os.environ, FERRATE_IMPORT_HOME=str(home))
    checks = {}
    p = launch(prof, env, downloads)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        d.timeouts(60000)
        for name, run in [("reader", lambda: reader_checks(d, base, prof, checks)),
                          ("pdf", lambda: pdf_checks(d, base, prof, downloads, checks)),
                          ("import", lambda: import_checks(d, base, prof, ff_db, checks)),
                          ("sync", lambda: sync_checks(d, base, prof, checks))]:
            if len(sys.argv) > 1 and name not in sys.argv[1:]:
                continue
            try:
                run()
            except Exception as error:
                checks[f"{name}: no exception"] = False
                print(f"{name} raised: {error!r}")
        checks["exits on SIGTERM"] = terminate(p) == 0
    finally:
        if p.poll() is None:
            p.kill(); p.wait()
    checks["PDF temporary files removed at exit"] = not any(Path(tempfile.gettempdir()).glob(f"ferrate-pdf-{p.pid}"))

    shutil.rmtree(root, ignore_errors=True)
    failed = [name for name, ok in checks.items() if not ok]
    for name, ok in checks.items():
        print(("PASS " if ok else "FAIL ") + name)
    print(f"{len(checks) - len(failed)}/{len(checks)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
