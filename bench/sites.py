#!/usr/bin/env python3
"""Pick the Tranco top-N browsable sites and cache them in bench/data/tranco-top100.json.

A domain is kept when GET https://<domain>/ (redirects followed) answers with an HTML page: 2xx, or a
400/401/403/429 HTML bot wall (facebook.com, nytimes.com, paypal.com reject urllib but are real sites), or
any error status after a redirect (netflix.com, live.com redirect to an "unsupported browser"/app page).
That drops CDN/API/infra domains (no DNS, TLS errors, 404/5xx, non-HTML roots). Domains whose root redirects
to a host already chosen (twitter.com/x.com, youtu.be, fbcdn.net) are duplicates. SKIP lists infra, DDNS,
shortener and API domains that still serve an HTML root (usually a product page of their owner).
"""
import argparse, csv, io, json, urllib.error, urllib.parse, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

OUT = Path(__file__).resolve().parent / "data/tranco-top100.json"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
SKIP = {"akamaiedge.net", "akamai.net", "akadns.net", "cloudfront.net", "amazonaws.com", "googleapis.com",
        "gstatic.com", "googlevideo.com", "doubleclick.net", "googlesyndication.com", "googletagmanager.com",
        "msftncsi.com", "trafficmanager.net", "azureedge.net", "fastly.net", "edgekey.net", "cloudflare-dns.com",
        "googleusercontent.com", "gvt1.com", "gvt2.com", "apple-dns.net", "aaplimg.com", "akamaized.net",
        "windowsupdate.com", "digicert.com", "app-measurement.com", "a-msedge.net", "office.net",
        "root-servers.net", "ntp.org", "pool.ntp.org", "cloudflare.net", "azure.com", "msn.cn",
        "b-cdn.net", "workers.dev", "pages.dev", "github.io", "lencr.org", "crashlytics.com", "google-analytics.com",
        "scorecardresearch.com", "pki.goog", "registrar-servers.com", "yandex.net", "telekom.net", "googledomains.com",
        "adobe.io", "samsungcloud.com", "myfritz.net", "forms.gle", "ipify.org", "example.com", "okcdn.ru",
        "amazonvideo.com", "firefox-portal-detection.com", "whatsapp.net", "goo.gl", "wa.me", "publicnode.com",
        "skyhigh.cloud", "quickconnect.to"}


def tranco(limit):
    meta = json.load(urllib.request.urlopen("https://tranco-list.eu/api/lists/date/latest", timeout=60))
    req = urllib.request.Request("https://tranco-list.eu/top-1m.csv.zip", headers={"User-Agent": UA})
    z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(req, timeout=300).read()))
    rows = csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]), "utf-8"))
    return meta, [d for _, d in (next(rows) for _ in range(limit))]


def browsable(domain):
    req = urllib.request.Request(f"https://{domain}/", headers={"User-Agent": UA, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            ok = r.status < 300 and "html" in r.headers.get("Content-Type", "") and len(r.read(4096)) > 200
            return ok, r.url
    except urllib.error.HTTPError as e:
        redirected = e.url.rstrip("/") != f"https://{domain}"
        return redirected or e.code in (400, 401, 403, 429) and "html" in e.headers.get("Content-Type", ""), e.url
    except Exception as e:
        return False, type(e).__name__


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=100)
    ap.add_argument("--scan", type=int, default=400, help="how many Tranco ranks to consider")
    a = ap.parse_args()
    meta, domains = tranco(a.scan)
    cand = [d for d in domains if d not in SKIP]
    with ThreadPoolExecutor(32) as ex:
        checks = dict(zip(cand, ex.map(browsable, cand)))
    sites, skipped, seen = [], [], set()
    for rank, d in enumerate(domains, 1):
        ok, info = checks.get(d, (False, "SKIP list"))
        host = (urllib.parse.urlsplit(info).hostname or "").removeprefix("www.") if ok else None
        if ok and host in seen:
            ok, info = False, f"duplicate of {host}"
        seen.add(host)
        if ok and len(sites) < a.n:
            sites.append({"rank": rank, "domain": d, "url": f"https://{d}/", "final_url": info})
        elif len(sites) < a.n:
            skipped.append({"rank": rank, "domain": d, "reason": info if not ok else ""})
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"fetched": str(date.today()), "tranco_list_id": meta["list_id"],
                               "tranco_created_on": meta["created_on"], "sites": sites, "skipped": skipped}, indent=1))
    print(f"{len(sites)} sites (last Tranco rank {sites[-1]['rank']}), {len(skipped)} skipped -> {OUT}")


if __name__ == "__main__":
    main()
