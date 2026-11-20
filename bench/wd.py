"""Minimal W3C WebDriver client (stdlib only)."""
import json, time, urllib.request


class WebDriver:
    def __init__(self, base, capabilities=None, timeout=60):
        self.base = base.rstrip("/")
        deadline = time.time() + timeout
        while True:
            try:
                r = self._req("POST", "/session", {"capabilities": {"alwaysMatch": capabilities or {}}})
                break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.3)
        self.sid = r["sessionId"]

    def _req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read() or b"{}").get("value")

    def cmd(self, method, path, body=None):
        return self._req(method, f"/session/{self.sid}{path}", body)

    def get(self, url):
        return self.cmd("POST", "/url", {"url": url})

    def timeouts(self, page_load_ms):
        return self.cmd("POST", "/timeouts", {"pageLoad": page_load_ms})

    def js(self, script, *args):
        return self.cmd("POST", "/execute/sync", {"script": script, "args": list(args)})

    def new_tab(self):
        h = self.cmd("POST", "/window/new", {"type": "tab"})["handle"]
        self.cmd("POST", "/window", {"handle": h})
        return h

    def handles(self):
        return self.cmd("GET", "/window/handles")

    def switch(self, handle):
        return self.cmd("POST", "/window", {"handle": handle})

    def screenshot_png(self):
        import base64
        return base64.b64decode(self.cmd("GET", "/screenshot"))

    def quit(self):
        try:
            self._req("DELETE", f"/session/{self.sid}")
        except OSError:
            pass
