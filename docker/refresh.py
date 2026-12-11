"""
Hourly data refresh for the ERITAS container (called by docker/start.sh).

1. Run fetch_data.py against Kobo, with a time limit.
2. If that fails or runs too long, copy data.json and roster.json from the
   public dashboard, which the GitHub Action refreshes from Kobo every hour.
   The copy is only used if it is newer than the data we already have.
3. Record what happened in $DATA_DIR/fetch_status.json, which signed-in users
   can read at /api/fetch-status.

Env: DATA_DIR, KOBO_TOKEN (read by fetch_data.py), FETCH_TIMEOUT (seconds,
default 900), FALLBACK_DATA_URL (default: the GitHub Pages data folder).
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", "/app/data")
FETCH = os.environ.get("FETCH_SCRIPT", os.path.join(os.path.dirname(HERE), "fetch_data.py"))
FALLBACK = os.environ.get("FALLBACK_DATA_URL",
                          "https://ehealthafrica.github.io/field_team_dashboard/data").rstrip("/")
TIMEOUT = int(os.environ.get("FETCH_TIMEOUT", "900"))
WAT = timezone(timedelta(hours=1))


def now():
    return datetime.now(WAT).strftime("%Y-%m-%d %H:%M:%S WAT")


def text(v):
    if v is None:
        return ""
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else v


def tail(out, n=25):
    """Last lines of the fetch log, without the DEBUG block (it quotes one
    submission, and every signed-in user can read the status)."""
    keep, skip = [], False
    for line in out.splitlines():
        if "--- DEBUG" in line:
            skip = True
        if not skip:
            keep.append(line)
        if "--- END DEBUG" in line:
            skip = False
    return keep[-n:]


def fetched_at(name="data.json"):
    try:
        with open(os.path.join(DATA_DIR, name), encoding="utf-8") as fh:
            return json.load(fh).get("fetched_at", "")
    except Exception:  # noqa: BLE001
        return ""


def write(name, payload):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def from_kobo():
    start = time.time()
    try:
        p = subprocess.run([sys.executable, FETCH], capture_output=True, timeout=TIMEOUT,
                           env={**os.environ, "DATA_DIR": DATA_DIR, "PYTHONIOENCODING": "utf-8"})
        out = text(p.stdout) + text(p.stderr)
        if p.returncode == 0:
            err = None
        elif p.returncode < 0:
            err = f"stopped by signal {-p.returncode}" + (" (likely out of memory)" if p.returncode == -9 else "")
        else:
            err = f"exit code {p.returncode}"
    except subprocess.TimeoutExpired as e:
        out = text(e.stdout) + text(e.stderr)
        err = f"timed out after {TIMEOUT}s"
    print(out, end="" if out.endswith("\n") else "\n", flush=True)   # container log
    return err, tail(out), round(time.time() - start)


def from_pages():
    got = {}
    for name in ("data.json", "roster.json"):
        req = Request(f"{FALLBACK}/{name}", headers={"User-Agent": "field-team-dashboard-refresh"})
        with urlopen(req, timeout=120) as r:
            got[name] = json.loads(r.read())
    data, roster = got["data.json"], got["roster.json"]
    if not isinstance(data.get("rows"), list) or not data["rows"]:
        raise ValueError("the fallback data.json has no rows")
    if not isinstance(roster.get("staff"), list) or not roster["staff"]:
        raise ValueError("the fallback roster.json has no staff")
    have, new = fetched_at(), data.get("fetched_at", "")
    if new <= have:   # "YYYY-MM-DD HH:MM WAT" sorts as text
        return False, f"fallback copy ({new}) is not newer than ours ({have}); kept ours"
    write("roster.json", roster)
    write("data.json", data)
    return True, f"copied data fetched at {new}"


def main():
    status = {"last_attempt": now(), "ok": False, "source": None}
    err, log, secs = from_kobo()
    status.update(kobo_error=err, kobo_seconds=secs, kobo_log=log)
    if err is None:
        status.update(ok=True, source="kobo")
    else:
        print(f"Kobo fetch failed ({err}); trying the fallback copy ...", flush=True)
        try:
            used, note = from_pages()
            status.update(ok=True, source="fallback" if used else "unchanged", fallback_note=note)
            print(f"  {note}", flush=True)
        except Exception as e:  # noqa: BLE001
            status["fallback_error"] = str(e)
            print(f"  fallback failed: {e}", flush=True)
    status["data_fetched_at"] = fetched_at()
    write("fetch_status.json", status)
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
