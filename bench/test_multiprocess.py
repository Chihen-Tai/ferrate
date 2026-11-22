#!/usr/bin/env python3
"""E2E (-M): content processes never outlive the main process.
1. SIGKILL the parent with several sites open: every content process is gone within 5 s.
2. SIGTERM (graceful quit): the parent exits and has reaped all of its content processes.
Each case runs with and without the content sandbox (-S) unless --no-sandbox is given. With -S,
Seatbelt is asked (sandbox_check(3), through a small compiled helper) whether each content process
may read the home folder, write files, connect out or fork, and whether it can still read fonts.
Run from bench/ (needs wd.py, bench.py)."""
import http.server, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time
from pathlib import Path
import psutil
import wd
from bench import tree

SHELL = Path(os.environ.get("FERRATE_SHELL", Path(__file__).resolve().parent.parent / "servo/target/release/servoshell"))
PORT = 7047 + int(os.environ.get("FERRATE_PORT_OFFSET", 0))


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>ok</title><p>hello<script>setInterval(() => {}, 100)</script>")

    def log_message(self, *a):
        pass


class H6(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6


def serve():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv6 = H6(("::1", 0), H)
    for s in (srv, srv6):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    # Three distinct sites (hosts), so -M gives each its own content process.
    return [f"http://127.0.0.1:{srv.server_port}/", f"http://[::1]:{srv6.server_port}/",
            f"http://localhost:{srv.server_port}/"]


SBCHECK_C = r"""
#include <stdio.h>
#include <stdlib.h>
int sandbox_check(int pid, const char *operation, int type, ...);
int main(int argc, char **argv) {
  int pid = atoi(argv[1]);
  printf("%d\n", argc > 3 ? sandbox_check(pid, argv[2], 1, argv[3]) : sandbox_check(pid, argv[2], 0));
  return 0;
}
"""
HOME = os.path.expanduser("~")
# (operation, path or None, should be denied)
PROBES = [("file-read-data", f"{HOME}/.zshrc", True), ("file-read-data", f"{HOME}/Documents", True),
          ("file-write-create", "/private/tmp/ferrate-sandbox-probe", True), ("file-write-data", f"{HOME}/.zshrc", True),
          ("network-outbound", None, True), ("process-fork", None, True),
          ("file-read-data", "/System/Library/Fonts/Helvetica.ttc", False)]


def sandbox_probes(pids):
    tmp = tempfile.mkdtemp(prefix="sbcheck-")
    try:
        Path(tmp, "c.c").write_text(SBCHECK_C)
        subprocess.run(["cc", "-o", f"{tmp}/sbcheck", f"{tmp}/c.c"], check=True)
        out = {}
        for op, path, deny in PROBES:
            denied = [subprocess.run([f"{tmp}/sbcheck", str(pid), op] + ([path] if path else []),
                                     capture_output=True, text=True).stdout.strip() == "1" for pid in pids]
            out[(op, path)] = (all(denied) if deny else not any(denied))
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def alive(pids):
    out = []
    for pid in pids:
        try:
            if psutil.Process(pid).status() != psutil.STATUS_ZOMBIE:
                out.append(pid)
        except psutil.NoSuchProcess:
            pass
    return out


def case(sites, sandbox, how, extra=()):
    prof = tempfile.mkdtemp(prefix="mp-")
    args = [str(SHELL), "-M", "--config-dir", prof, f"--webdriver={PORT}"] + (["-S"] if sandbox else []) + list(extra) + ["about:blank"]
    p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        d = wd.WebDriver(f"http://127.0.0.1:{PORT}")
        for url in sites:
            d.new_tab()
            d.get(url)
        time.sleep(2)
        loaded = all(d.js("return document.title") == "ok" for h in d.handles()[1:] if not d.switch(h))
        children = [q.pid for q in tree(psutil.Process(p.pid)) if q.pid != p.pid]
        probes = sandbox_probes(children) if sandbox and how == "kill" else {}
        if how == "kill":
            os.kill(p.pid, signal.SIGKILL)
            p.wait()
            deadline = time.time() + 5
            while alive(children) and time.time() < deadline:
                time.sleep(0.1)
            left = alive(children)
            took = None
        else:
            t0 = time.time()
            os.kill(p.pid, signal.SIGTERM)
            p.wait(timeout=20)
            took = time.time() - t0
            left = alive(children)
        return loaded, children, left, took, probes
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        shutil.rmtree(prof, ignore_errors=True)


def main():
    sites = serve()
    ok = True
    for sandbox in ([False] if "--no-sandbox" in sys.argv else [False, True]):
        for how in ("kill", "term"):
            loaded, children, left, took, probes = case(sites, sandbox, how)
            label = f"{'-M -S' if sandbox else '-M'} {'SIGKILL' if how == 'kill' else 'SIGTERM'}"
            extra = f", parent exited in {took:.1f} s" if took is not None else ""
            print(f"{label}: {len(children)} content processes, pages loaded={loaded}, "
                  f"{len(left)} alive after exit{extra}")
            checks = {
                f"{label}: pages load": loaded,
                f"{label}: one content process per site": len(children) >= len(sites),
                f"{label}: no content process survives": not left,
            }
            for (op, path), passed in probes.items():
                checks[f"{label}: sandbox {op} {path or ''}".rstrip()] = passed
            for name, passed in checks.items():
                print(("PASS " if passed else "FAIL ") + name)
                ok &= passed
            for pid in left:
                os.kill(pid, signal.SIGKILL)
    # "shared" site isolation: sites share a capped set of sandboxed content processes.
    loaded, children, left, _, _ = case(sites, False, "term", ["--pref", "shell_site_isolation=shared",
                                                               "--pref", "process_model_max_content_processes=2"])
    print(f"shared, cap 2: {len(children)} content processes for {len(sites)} sites + blank, pages loaded={loaded}")
    for name, passed in {"shared: pages load": loaded, "shared: content processes capped at 2": len(children) == 2,
                         "shared: no content process survives": not left}.items():
        print(("PASS " if passed else "FAIL ") + name)
        ok &= passed
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
