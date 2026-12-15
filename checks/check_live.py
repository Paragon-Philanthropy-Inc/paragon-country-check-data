"""Confirms the public page is serving the approved data file (added 24 Nov 2026, audit SE-94).

The website copies country-check-data.json from this repository every six hours. If that copy stops (a failed fetch,
a cache that will not clear, a snippet switched off), the page keeps showing older data and nothing else would notice.
This script reads the live page as a visitor's browser receives it and compares the data embedded in it with the file
on main. Run every 30 minutes by the Watchdog workflow (checks/watchdog.py, since 15 Dec 2026), and by hand:
  python checks/check_live.py
Exit code 2 when the site serves this server something other than the page (bot protection). Exit code 1 when the page's data differs from main and main's last change is more than 12 hours old (time enough for
two sync cycles), or when the page carries no data at all.
"""
import datetime as dt, json, re, subprocess, sys, urllib.request, random

PAGE = "https://paragonphilanthropy.com/country-indicators/"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
PARTS = ("countries", "fto_listings", "fatf_evaluations", "crt_links")

def embedded(html):
    m = re.search(r"window\.PPCC_DATA\s*=\s*", html)
    if not m: return None
    i, depth, ins, esc = m.end(), 0, False, False
    for j in range(i, len(html)):
        c = html[j]
        if ins:
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == '"': ins = False
        elif c == '"': ins = True
        elif c == "{": depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0: return json.loads(html[i:j + 1])
    return None

def describe(resp, html):
    """One line on what a request received: enough to tell the real page from a challenge, error or maintenance page."""
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    marks = [k for k in ("ppcc-data", "data-ppcc", "PPCC_DATA", "captcha", "challenge", "cf-", "wordfence", "maintenance", "litespeed")
             if k.lower() in html.lower()]
    return (f"HTTP {resp.status}, {len(html)} characters, final address {resp.geturl()}, "
            f"title {(title.group(1).strip()[:80] if title else 'none')!r}, contains {marks or 'none of the known markers'}, "
            f"cache header {resp.headers.get('x-litespeed-cache') or resp.headers.get('cf-cache-status') or 'none'}")

def main():
    want = json.load(open("country-check-data.json", encoding="utf-8"))
    # Read up to three times a minute apart: while the site is saving a fresh copy of the data, a single request can
    # briefly see none (observed 25 Nov 2026 during a manual refresh). Only a page that stays without data is an error.
    import time
    seen, real = [], []
    for attempt in range(3):
        resp = urllib.request.urlopen(urllib.request.Request(f"{PAGE}?v={random.randint(1, 10**9)}", headers={"User-Agent": UA}), timeout=60)
        html = resp.read().decode("utf-8", "ignore")
        got = embedded(html)
        seen.append(describe(resp, html))
        real.append("data-ppcc" in html)  # the page's own markup, present even when its data is missing
        if got is not None and got.get("meta", {}).get("page") == want.get("meta", {}).get("page"): break
        if attempt < 2: time.sleep(60)
    if got is None and not any(real):
        # Every attempt got some other page, not the Country Check page. On 18 Dec 2026 (issue #87) this was the web
        # host's bot-protection screen ("One moment, please...") served to GitHub's servers while visitors saw the
        # real page. That says nothing about the page, so it is reported apart, with exit code 2 (session SE-168).
        print("BLOCKED: the site served this server a page that is not the Country Check page (most likely its bot "
              "protection); visitors are not affected, but this check cannot see the page.")
        for i, line in enumerate(seen, 1): print(f"  attempt {i}: {line}")
        return 2
    if got is None:
        # Five such alerts between 28 Nov and 15 Dec 2026 each cleared on its own, and the script kept nothing of what
        # it received, so a real outage could not be told apart from a bot-protection page served only to GitHub's
        # servers (added 15 Dec 2026, SE-168). Print what each attempt got so the issue names the cause.
        print("ERROR: the live page carries no Country Check data (window.PPCC_DATA missing); visitors see only the built-in fallback.")
        for i, line in enumerate(seen, 1): print(f"  attempt {i}: {line}")
        return 1
    diffs = [p for p in PARTS if got.get(p) != want.get(p)]
    if (got.get("meta") or {}).get("page") != (want.get("meta") or {}).get("page"): diffs.append("meta.page (dates and as-of text)")
    if not diffs:
        print("OK: the live page serves the data on main."); return 0
    last = subprocess.run(["git", "log", "-1", "--format=%cI", "--", "country-check-data.json"], capture_output=True, text=True).stdout.strip()
    age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last)).total_seconds() / 3600 if last else 99
    msg = f"live page differs from main in: {', '.join(diffs)} (main's data last changed {age:.1f} hours ago)"
    if age <= 12:
        print("OK (sync pending): " + msg); return 0
    print("ERROR: " + msg + ". The website's copy has stopped updating; check the Country Check data sync snippet (ppcc_last_error) and the page cache."); return 1

if __name__ == "__main__":
    sys.exit(main())
