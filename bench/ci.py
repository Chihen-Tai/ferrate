#!/usr/bin/env python3
"""CI: e2e tests, quick perf set and a top-10 compat smoke test, gated against bench/baseline.json.

  ci.py                              run everything, gate, append a row to bench/trend.csv
  ci.py --update-baseline --repeat 3 same, but run the perf set 3x and write baseline.json from it
  ci.py --selftest                   check the gate logic only

Perf metrics are all lower-is-better. A metric regresses when
    value > baseline * 1.03 + noise,   noise = max(FLOOR[metric], max - min of the repeat medians
                                                    measured when the baseline was made)
and a regression is only reported after the perf set is re-run once and the better value is kept.
Perf regressions are waived (printed, exit 0) when the Servo fork HEAD commit message has a line starting
with "Perf-Tradeoff:". Test failures (e2e, perf script crash, compat usable count down by more than
COMPAT_SLACK sites) always fail.
"""
import argparse, csv, json, os, statistics, subprocess, sys, tempfile, time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable
SHELL = Path(os.environ.get("FERRATE_SHELL", ROOT.parent / "servo/target/release/servoshell"))
BASELINE, TREND = ROOT / "baseline.json", ROOT / "trend.csv"
# Minimum noise allowance per metric (absolute units), see the baseline's measured spread for the rest.
FLOOR = {"startup_ms": 15, "footprint_mb": 5, "tabs_footprint_idle_mb": 150, "tabs_idle_cpu_pct": 3, "compat_load_s": 1.5}
COMPAT_SLACK = 1  # sites; top-10 sites flip between runs on network/bot-wall luck
COLS = ["date", "servo_commit", "ferrate_commit", "load1", *FLOOR, "compat_usable", "tests_passed", "tests_total",
        "result"]


def sh(*cmd, timeout=900):
    r = subprocess.run([str(c) for c in cmd], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def git(repo, *args):
    return sh("git", "-C", repo, *args)[1]


def e2e():
    res = {}
    for t in sorted(ROOT.glob("test_*.py")):
        try:
            code, out = sh(PY, t.name, timeout=600)
        except subprocess.TimeoutExpired:
            code, out = 1, "timeout"
        res[t.stem] = code == 0
        lines = out.splitlines()
        why = [l for l in lines if l.startswith("FAIL")] or lines[-1:]
        print(f"[e2e] {'PASS' if code == 0 else 'FAIL'} {t.stem}: {' | '.join(why)}", flush=True)
    return res


def perf(tmp, tabs):
    j = Path(tmp, "bench.json")
    code, out = sh(PY, "bench.py", "ferrate", "-n", 5, "--json", j)
    print("[perf]", out, flush=True)
    if code:
        raise RuntimeError("bench.py failed")
    b = json.loads(j.read_text())["ferrate"]
    m = {"startup_ms": b["startup_ms"], "footprint_mb": b["footprint_mb"]}
    if tabs:
        j = Path(tmp, "tabs.json")
        code, out = sh(PY, "tabs.py", "-n", 5, "--idle", 30, "--cpu-window", 15, "--json", j)
        print("[perf]", out, flush=True)
        if code:
            raise RuntimeError("tabs.py failed")
        t = json.loads(j.read_text())
        m |= {"tabs_footprint_idle_mb": t["footprint_idle_mb"], "tabs_idle_cpu_pct": t["idle_cpu_pct"]}
    return m


def compat(out_dir):
    code, out = sh(PY, "compat.py", "-n", 10, "--out", out_dir, timeout=1800)
    print("[compat]", out.splitlines()[-1] if code == 0 else out[-500:], flush=True)
    if code:
        raise RuntimeError("compat.py failed")
    s = json.loads(Path(out_dir, "summary.json").read_text())
    loads = [x["ferrate"]["load_s"] for x in s["sites"] if "load_s" in x["ferrate"]]
    return {"compat_load_s": statistics.median(loads) if loads else 999.0}, s["counts"]["ok"] + s["counts"]["degraded"]


def gate(cur, base):
    """Perf metrics in cur that exceed baseline * 1.03 + noise."""
    bad = {}
    for k, b in base["metrics"].items():
        limit = b * 1.03 + base["noise"][k]
        if k in cur and cur[k] > limit:
            bad[k] = f"{k} {cur[k]:.2f} > limit {limit:.2f} (baseline {b:.2f} +3% + noise {base['noise'][k]:.2f})"
    return bad


def selftest():
    base = {"metrics": {"startup_ms": 200, "footprint_mb": 100}, "noise": {"startup_ms": 15, "footprint_mb": 5}}
    assert gate({"startup_ms": 221, "footprint_mb": 108}, base) == {}  # within 3% + noise
    assert set(gate({"startup_ms": 222, "footprint_mb": 108.1}, base)) == {"startup_ms", "footprint_mb"}
    assert gate({"startup_ms": 50}, base) == {}  # improvements and missing metrics never fail
    print("selftest PASS")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--repeat", type=int, default=3, help="perf repeats for --update-baseline (noise estimate)")
    ap.add_argument("--no-tabs", action="store_true", help="skip tabs.py (real sites, ~2 min)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    servo = SHELL.resolve().parents[2]
    tradeoff = [l for l in git(servo, "log", "-1", "--format=%B").splitlines() if l.startswith("Perf-Tradeoff:")]
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    tests = e2e()
    failures = [f"e2e {k}" for k, ok in tests.items() if not ok]
    with tempfile.TemporaryDirectory() as tmp:
        runs = []
        for _ in range(a.repeat if a.update_baseline else 1):
            try:
                runs.append(perf(tmp, not a.no_tabs))
            except RuntimeError as e:
                failures.append(str(e))
                break
        cur = {k: statistics.median(r[k] for r in runs) for k in runs[0]} if runs else {}
        try:
            c, usable = compat(ROOT / f"results/ci/{stamp}")
            cur |= c
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            failures.append(str(e))
            usable = 0
        regress = {}
        if not a.update_baseline and BASELINE.exists():
            base = json.loads(BASELINE.read_text())
            regress = gate(cur, base)
            if regress and runs:  # confirm: re-run the perf set once and keep the better value
                print("[gate] possible regression, re-running perf:", ", ".join(regress), flush=True)
                try:
                    again = perf(tmp, not a.no_tabs)
                    cur |= {k: min(cur[k], again[k]) for k in again}
                except RuntimeError as e:
                    failures.append(str(e))
                regress = gate(cur, base)
            if usable < base["compat_usable"] - COMPAT_SLACK:
                failures.append(f"compat usable {usable}/10 < baseline {base['compat_usable']} - {COMPAT_SLACK}")
    if a.update_baseline and runs and not failures:
        noise = {k: max(FLOOR[k], max(r[k] for r in runs) - min(r[k] for r in runs)) for k in runs[0]}
        noise["compat_load_s"] = FLOOR["compat_load_s"]
        BASELINE.write_text(json.dumps({"created": stamp, "servo_commit": git(servo, "rev-parse", "--short", "HEAD"),
                                        "load1": round(os.getloadavg()[0], 1), "repeats": len(runs), "runs": runs,
                                        "metrics": cur, "noise": noise, "compat_usable": usable}, indent=1))
        print(f"[baseline] wrote {BASELINE}")
    result = "FAIL" if failures or (regress and not tradeoff) else "WAIVED" if regress else "PASS"
    row = {"date": stamp, "servo_commit": git(servo, "rev-parse", "--short", "HEAD"),
           "ferrate_commit": git(ROOT.parent, "rev-parse", "--short", "HEAD"), "load1": round(os.getloadavg()[0], 1),
           **{k: round(cur[k], 2) if k in cur else "" for k in FLOOR}, "compat_usable": usable,
           "tests_passed": sum(tests.values()), "tests_total": len(tests), "result": result}
    new = not TREND.exists()
    with TREND.open("a", newline="") as f:
        w = csv.DictWriter(f, COLS)
        if new:
            w.writeheader()
        w.writerow(row)
    print("[metrics]", json.dumps({k: round(v, 2) for k, v in cur.items()}))
    for msg in failures + list(regress.values()):
        print("[fail]", msg)
    if regress and tradeoff:
        print("[gate] perf regression waived by", tradeoff[0])
    print("RESULT", result)
    sys.exit(result == "FAIL")


if __name__ == "__main__":
    main()
