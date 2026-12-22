"""Always-on watchdog for Paragon Country Check (added 15 Dec 2026, session SE-168).

Scheduled every 30 minutes in GitHub Actions ("Watchdog" workflow), so it needs neither Claude nor Andrzej's Mac. It checks
facts only:
  live      the public page carries data and serves the file on main (checks/check_live.py, same rules); if the
            site's bot protection hides the page from GitHub, that alerts only after 24 hours
  proposer  the latest weekday proposer run-log entry due (by 09:45 Pacific) exists and did not fail
  verifier  the latest weekday verifier run-log entry due (by 12:45 Pacific) exists and did not fail
  stale     no page view is within 3 days of its maximum age (cpi 400, fatf 150, fto 35, sanc 35 days)
  fatf      the monthly FATF ratings check (Andrzej's Mac, 2nd of the month) left a run-log entry by the 4th

GitHub starts scheduled runs when it has room: 3 to 10 hours apart in the first three days (19 to 22 Dec 2026), not 30
minutes. So a run that finds a new problem looks again 15 minutes later, in the same run, and alerts if it is still
there; a blip that clears in between emails no one. An alert is an issue titled "Country Check alert: ..." with the
label watchdog-alert that @mentions the accounts in NOTIFY, and GitHub emails a mention. The accounts do not need to
watch the repository, and should not: watching also emails every routine run-log comment. When the problem clears, the watchdog comments and closes the issue.
Between runs it remembers what it saw in the body of one issue, "Watchdog state", which it edits (edits send no email).

  python checks/watchdog.py            # needs GITHUB_TOKEN and GITHUB_REPOSITORY (set by Actions)
  python checks/watchdog.py --dry-run  # report only: reads GitHub if a token is set, writes nothing
"""
import contextlib, datetime as dt, io, json, os, re, sys, time, urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_live

PT = ZoneInfo("America/Los_Angeles")
MAX_AGE = {"cpi": 400, "fatf": 150, "fto": 35, "sanc": 35}
WARN_DAYS = 3
DUE = {"proposer": dt.time(9, 45), "verifier": dt.time(12, 45)}  # runs start 07:59 and 10:59 Pacific
FATF_FROM = "2027-01"     # first month the FATF check leaves a run-log entry
FATF_DUE_DAY = 4          # it runs on the 2nd; the 3rd allows for a Mac that was asleep
RECHECK_MINUTES = 15
NOTIFY = "@andrzej-dot @paragon-philanthropy"  # paragon-philanthropy's GitHub email goes to Paragon Operations
# Hours a problem must persist before it alerts (default: still there at the recheck). The bot-protection screen
# comes and goes for an hour or two at a time (issue #87, 18 Dec 2026); only a whole day of it matters.
MIN_HOURS = {"live-blind": 24}
STATE_TITLE = "Watchdog state"
ALERT_PREFIX = "Country Check alert: "
REPO = os.environ.get("GITHUB_REPOSITORY", "Paragon-Philanthropy-Inc/paragon-country-check-data")
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
RUN = os.environ.get("GITHUB_RUN_ID")
RUN_URL = f"https://github.com/{REPO}/actions/runs/{RUN}" if RUN else "(local run)"


def api(method, path, body=None):
    req = urllib.request.Request(f"https://api.github.com/{path.lstrip('/')}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                                          **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def issues(label=None, state="open"):
    out, page = [], 1
    while True:
        q = f"repos/{REPO}/issues?state={state}&per_page=100&page={page}" + (f"&labels={label}" if label else "")
        batch = [i for i in api("GET", q) if "pull_request" not in i]
        out += batch
        if len(batch) < 100: return out
        page += 1


def run_log(now):
    """{(task, date): status} from the "Country Check run log" issue, past 40 days."""
    log = [i for i in issues("run-log")] or [i for i in issues() if i["title"] == "Country Check run log"]
    if not log: raise RuntimeError('no open "Country Check run log" issue')
    since = (now - dt.timedelta(days=40)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries, page = {}, 1
    while True:
        cs = api("GET", f"repos/{REPO}/issues/{log[0]['number']}/comments?since={since}&per_page=100&page={page}")
        for c in cs:
            m = re.search(r"<!-- run: (\w+) (\d{4}-\d{2}-\d{2}) -->", c["body"])
            if not m: continue
            s = re.search(r'"status"\s*:\s*"(\w+)"', c["body"])
            entries[(m.group(1), m.group(2))] = s.group(1) if s else "unknown"
        if len(cs) < 100: return entries
        page += 1


def check_page():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = check_live.main()
    msg = buf.getvalue().strip()
    if rc == 2:
        return [("live-blind", "the watchdog has been unable to see the public page", msg + "\n\nThe web host's bot "
                 "protection is refusing GitHub's servers. Visitors are not affected, but the page is unwatched until "
                 "it lets GitHub through (allow GitHub's addresses, or the watchdog's user agent, in the host's bot settings).")]
    return [] if rc == 0 else [("live", "the public page is not serving the approved data", msg)]


def last_due(now, due):
    """The most recent weekday whose deadline has passed. GitHub can leave hours between runs, so a run missed late in
    the day must still be found the next morning, or on Monday for a Friday."""
    day = now.date() if now.time() >= due else now.date() - dt.timedelta(days=1)
    while day.weekday() >= 5: day -= dt.timedelta(days=1)
    return day.isoformat()


def check_runs(now, log):
    out = []
    for task, due in DUE.items():
        day = last_due(now, due)
        st = log.get((task, day))
        if st is None:
            out.append((f"{task}-{day}", f"the {task} did not log a run on {day}",
                        f"No `<!-- run: {task} {day} -->` entry on the run log, due by {due:%H:%M} Pacific that day. The Claude "
                        f"Code cloud task \"Country Check {task}\" may not have run: check it at claude.ai/code/scheduled."))
        elif st == "failed":
            out.append((f"{task}-{day}", f"the {task} run failed on {day}",
                        f"The {task}'s run-log entry for {day} has status \"failed\". Read it on the run log issue."))
    return out


def check_stale(now):
    out, layers = [], json.load(open("country-check-data.json", encoding="utf-8"))["meta"]["page"]["layers"]
    for k, limit in MAX_AGE.items():
        checked = dt.date.fromisoformat(layers[k]["checked"])
        left = limit - (now.date() - checked).days
        if left <= WARN_DAYS:
            state = "already shows \"being updated\"" if left < 0 else f"shows \"being updated\" in {left} day(s)"
            out.append((f"stale-{k}", f"the {k} view {state}",
                        f"meta.page.layers.{k}.checked is {checked} and the page's limit is {limit} days. "
                        "The proposer moves this date only after re-reading that view's sources."))
    return out


def check_fatf(now, log):
    month = now.strftime("%Y-%m")
    if month < FATF_FROM or now.day < FATF_DUE_DAY: return []
    if any(t == "fatf" and d.startswith(month) for t, d in log): return []
    return [(f"fatf-{month}", f"the monthly FATF ratings check did not run in {month}",
             "No `<!-- run: fatf ... -->` entry on the run log this month. The check runs on Andrzej's Mac on the 2nd "
             "(Claude Code scheduled task \"FATF ratings spreadsheet check\"); the Mac may have been off or asleep. "
             "Run it from the Mac, or use \"Run now\" on that task.")]


def collect(now):
    problems, log = [], None
    for name, fn in (("live", lambda: check_page()), ("stale", lambda: check_stale(now))):
        try: problems += fn()
        except Exception as e: problems.append((f"error-{name}", f"the watchdog could not run its {name} check", repr(e)))
    try: log = run_log(now)
    except Exception as e: problems.append(("error-runlog", "the watchdog could not read the run log", repr(e)))
    if log is not None:
        problems += check_runs(now, log) + check_fatf(now, log)
    return problems


def main():
    dry = "--dry-run" in sys.argv
    now = dt.datetime.now(PT)
    problems = collect(now)
    for k, t, d in problems: print(f"PROBLEM {k}: {t}\n  {d}")
    if not problems: print("OK: nothing wrong")
    if dry: return 0
    if not TOKEN: print("No GITHUB_TOKEN: cannot keep state or raise alerts"); return 1

    stamp = now.strftime("%Y-%m-%d %H:%M Pacific")
    st_issue = next((i for i in issues() if i["title"] == STATE_TITLE), None)
    if st_issue is None:
        st_issue = api("POST", f"repos/{REPO}/issues", {"title": STATE_TITLE, "body": "{}"})
    m = re.search(r"```json\n(.*?)\n```", st_issue.get("body") or "", re.S)
    seen_before = json.loads(m.group(1)).get("pending", {}) if m else {}

    waiting = {k for k, _, _ in problems if k not in seen_before and not MIN_HOURS.get(k)}
    confirmed = set()
    open_alerts = {}
    for i in issues("watchdog-alert"):
        km = re.search(r"<!-- watchdog-key: (\S+) -->", i.get("body") or "")
        if km: open_alerts[km.group(1)] = i

    if waiting - set(open_alerts):
        print(f"New problem(s): looking again in {RECHECK_MINUTES} minutes", flush=True)
        time.sleep(RECHECK_MINUTES * 60)
        now = dt.datetime.now(PT)
        problems = collect(now)
        confirmed = waiting & {k for k, _, _ in problems}
        for k, t, _ in problems: print(f"STILL THERE {k}: {t}")

    pending = {}
    for k, title, detail in problems:
        pending[k] = seen_before.get(k, stamp)
        first = dt.datetime.strptime(pending[k][:16], "%Y-%m-%d %H:%M").replace(tzinfo=PT)
        if (k in seen_before or k in confirmed) and k not in open_alerts and now - first >= dt.timedelta(hours=MIN_HOURS.get(k, 0)):
            api("POST", f"repos/{REPO}/issues", {
                "title": ALERT_PREFIX + title, "labels": ["watchdog-alert"],
                "body": f"<!-- watchdog-key: {k} -->\n{detail}\n\nFirst seen {pending[k]}; still there {stamp}. "
                        f"Watchdog run: {RUN_URL}\n\nThe watchdog closes this issue itself once the problem clears.\n\ncc {NOTIFY}"})
            print(f"ALERT raised: {k}")
    for k, i in open_alerts.items():
        if k not in pending:
            api("POST", f"repos/{REPO}/issues/{i['number']}/comments", {"body": f"Cleared: the watchdog no longer sees this ({stamp})."})
            api("PATCH", f"repos/{REPO}/issues/{i['number']}", {"state": "closed", "state_reason": "completed"})
            print(f"ALERT cleared: {k}")

    body = ("Edited by the watchdog on every run (checks/watchdog.py); do not close. Problems it currently sees are listed "
            "here; one that is still there at the recheck becomes a \"Country Check alert\" issue.\n\n"
            f"Last run {stamp}: {RUN_URL}\n\n```json\n{json.dumps({'pending': pending}, indent=1)}\n```")
    api("PATCH", f"repos/{REPO}/issues/{st_issue['number']}", {"body": body})
    return 0


if __name__ == "__main__":
    sys.exit(main())
