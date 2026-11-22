#!/usr/bin/env python3
"""E2E: signed updates (ADR-0024). Runs Ferrate from a throwaway Ferrate.app (hard link to the
built binary) against a local update server with a test ed25519 key (openssl):
1. a valid manifest: the update is downloaded, verified, staged, and swapped in at exit;
2. a manifest signed with another key, and 3. an archive whose SHA-256 does not match:
   nothing is staged and the bundle is untouched.
Run from bench/."""
import base64, hashlib, http.server, json, os, platform, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
MARKER = b"#!/bin/sh\necho ferrate-99\n"


def openssl(*args, data=None):
    return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True).stdout


def keypair(tmp, name):
    key = tmp / f"{name}.pem"
    openssl("genpkey", "-algorithm", "ed25519", "-out", str(key))
    public = openssl("pkey", "-in", str(key), "-pubout", "-outform", "DER")[-32:]
    return key, base64.b64encode(public).decode()


def sign(key, payload, tmp):
    (tmp / "payload").write_bytes(payload)
    return openssl("pkeyutl", "-sign", "-rawin", "-inkey", str(key), "-in", str(tmp / "payload"))


def make_bundle(root):
    macos = root / "Ferrate.app/Contents/MacOS"
    macos.mkdir(parents=True)
    os.link(SHELL, macos / "servoshell")
    lib = SHELL.parent / "lib"
    if lib.exists():
        (macos / "lib").symlink_to(lib)
    return root / "Ferrate.app"


def serve(files):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = files.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            if body is not None:
                self.wfile.write(body)
            files.setdefault("_hits", []).append(self.path)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_case(tmp, name, files, public_key, srv):
    root = tmp / name
    app = make_bundle(root)
    prof = root / "profile"
    url = f"http://127.0.0.1:{srv.server_port}/{name}/manifest.json"
    p = subprocess.Popen([str(app / "Contents/MacOS/servoshell"), "--config-dir", str(prof),
                          "--pref", f"shell_update_url={url}", "--pref", f"shell_update_public_key={public_key}",
                          "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    pending = prof / "updates/pending.json"
    deadline = time.time() + 60
    while time.time() < deadline and not pending.exists() and not (name != "good" and (prof / "updates/last-check").exists()):
        time.sleep(0.5)
    time.sleep(3 if name != "good" else 0)  # let a bad case finish downloading
    staged = pending.exists()
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    exe = (app / "Contents/MacOS/servoshell").read_bytes()[:64]
    leftovers = [x.name for x in root.iterdir() if x.name.startswith((".ferrate-update", "Ferrate.app.old"))]
    return staged, exe == MARKER, leftovers


def main():
    tmp = Path(tempfile.mkdtemp(prefix="update-", dir=SHELL.parent))  # same volume as the binary
    try:
        key, public = keypair(tmp, "release")
        other, _ = keypair(tmp, "other")
        new = tmp / "new/Ferrate.app/Contents/MacOS"
        new.mkdir(parents=True)
        (new / "servoshell").write_bytes(MARKER)
        (new / "servoshell").chmod(0o755)
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(tmp / "new/Ferrate.app"), str(tmp / "update.zip")], check=True)
        archive = (tmp / "update.zip").read_bytes()
        files = {}
        srv = serve(files)
        arch = {"arm64": "aarch64"}.get(platform.machine(), platform.machine())

        def manifest(name, signer, sha):
            payload = json.dumps({"product": "ferrate", "platform": f"macos-{arch}", "version": "99.0.0",
                                  "url": f"http://127.0.0.1:{srv.server_port}/{name}/update.zip",
                                  "sha256": sha, "size": len(archive)}).encode()
            files[f"/{name}/manifest.json"] = json.dumps({"payload": base64.b64encode(payload).decode(),
                                                          "signature": base64.b64encode(sign(signer, payload, tmp)).decode()}).encode()
            files[f"/{name}/update.zip"] = archive

        sha = hashlib.sha256(archive).hexdigest()
        manifest("good", key, sha)
        manifest("badsig", other, sha)
        manifest("badsha", key, "0" * 64)
        ok = True
        for name, want_installed in (("good", True), ("badsig", False), ("badsha", False)):
            staged, installed, leftovers = run_case(tmp, name, files, public, srv)
            fetched = f"/{name}/update.zip" in files.get("_hits", [])
            print(f"{name}: staged={staged} installed={installed} archive fetched={fetched} leftovers={leftovers}")
            passed = installed == want_installed and not leftovers and (name != "badsig" or not fetched)
            print(("PASS " if passed else "FAIL ") + f"{name}: {'installed at exit' if want_installed else 'refused, bundle untouched'}")
            ok &= passed
        sys.exit(0 if ok else 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
