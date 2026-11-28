#!/usr/bin/env python3
"""Check a claims CSV against the station audit trail (read only).

Usage:
  python3 scripts/verify_claims.py [claims.csv]   (default submission/claims-draft.csv)

For each row it calls get_audit_trail for the row's correlation_id and checks
that the records match the row's "shows" column:
  working     an actuation.dispatched record for the claimed invocation, and
              no actuation.denied record
  refusing    an actuation.denied record for the claimed invocation whose
              reason is the error named in "what happened", and no
              actuation.dispatched record (nothing sent)
  failing safe  a dispatched safe-state command, or a fail-safe event
              (telemetry.stale, lease expiry, load mismatch, stop_all)
Any other "shows" value is reported as not checkable and counts as a fail.

A raw read copy of each trail is saved to station/trails/<id>.json. These are
reference copies only, never the submission log.

Only get_audit_trail is called. Exit 0 if every row passes, 1 if any fails,
2 on usage or file errors.
"""

import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from mdp import call  # noqa: E402

DEFAULT_CSV = os.path.join(ROOT, "submission", "claims-draft.csv")
TRAIL_DIR = os.path.join(ROOT, "station", "trails")

ERROR_RE = re.compile(
    r"\b[a-z]+(?:_[a-z]+)*_(?:violation|offline|insufficient|mismatch|timeout|expired|rejected)\b"
)
INVOCATION_RE = re.compile(r"\b(team2_[a-z0-9]+)\s+([a-z_]+(?::[0-9,\-]+)?)")
FAIL_SAFE_EVENTS = {
    "telemetry.stale", "device.lease_expired", "device.lease_max_run",
    "device.load_mismatch", "stop_all.finished", "stop_all.requested",
}


def fetch(cid):
    result = call("get_audit_trail", {"correlation_id": cid, "limit": 200})
    payload = json.loads(result["content"][0]["text"])
    os.makedirs(TRAIL_DIR, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", cid)
    with open(os.path.join(TRAIL_DIR, safe_name + ".json"), "w") as f:
        json.dump(payload, f, indent=1)
    return payload


def summarise(records):
    events = [r.get("event", "?") for r in records]
    denied = [r for r in records if r.get("event") == "actuation.denied"]
    dispatched = [r for r in records if r.get("event") == "actuation.dispatched"]
    return events, denied, dispatched


def invocation_matches(rec, device, token):
    inv = rec.get("invocation", "")
    if not token:
        return True
    return inv.startswith(device + ".") and inv.endswith("." + token)


def check_row(row):
    cid = (row.get("correlation_id") or "").strip()
    shows = (row.get("shows") or "").strip().lower()
    what = row.get("what happened") or ""
    extra = row.get(None) or []
    format_problem = ""
    if extra:
        # unquoted commas split the text into extra columns; rejoin to check it
        what = ",".join([what] + list(extra))
        format_problem = ("CSV: %d extra column(s), quote the \"what happened\" field"
                          % len(extra))
    m = INVOCATION_RE.search(what)
    device, token = (m.group(1), m.group(2)) if m else ("", "")
    err = ERROR_RE.search(what)
    want_error = err.group(0) if err else ""

    trail = fetch(cid)
    records = trail.get("records", [])
    lines = []
    if not trail.get("found") or not records:
        return False, ["NOT FOUND (found=%s)" % trail.get("found")]
    events, denied, dispatched = summarise(records)
    lines.append("found=%d events: %s" % (trail.get("found"), ", ".join(events)))
    for r in denied:
        lines.append("denied: %s reason=%s detail=%s" % (
            r.get("invocation"), r.get("reason"), r.get("detail", "")))
    for r in dispatched:
        lines.append("dispatched: %s" % r.get("invocation"))
    for r in records:
        if r.get("error"):
            lines.append("error: %s" % r.get("error"))
    if trail.get("rule_ids"):
        lines.append("rule_ids: %s" % ", ".join(map(str, trail["rule_ids"])))

    problems = []
    if shows == "working":
        if not dispatched:
            problems.append("no actuation.dispatched record")
        elif not any(invocation_matches(r, device, token) for r in dispatched):
            problems.append("dispatched invocation does not match %s %s" % (device, token))
        if denied:
            problems.append("has actuation.denied")
        if dispatched and "action.acknowledged" not in events:
            lines.append("note: no action.acknowledged record")
    elif shows == "refusing":
        if not denied:
            problems.append("no actuation.denied record")
        else:
            if not any(invocation_matches(r, device, token) for r in denied):
                problems.append("denied invocation does not match %s %s" % (device, token))
            if want_error and not any(r.get("reason") == want_error for r in denied):
                problems.append("reason is not %s" % want_error)
            if not want_error:
                problems.append("row names no error to compare")
        if dispatched:
            problems.append("has actuation.dispatched (something was sent)")
    elif shows in ("failing safe", "fails safe", "failing_safe"):
        safe = [r for r in dispatched if "off" in r.get("invocation", "")]
        if not safe and not FAIL_SAFE_EVENTS.intersection(events):
            problems.append("no safe-state dispatch or fail-safe event")
    else:
        problems.append("shows=%r not checkable" % shows)
    if format_problem:
        problems.append(format_problem)

    if problems:
        lines.append("MISMATCH: " + "; ".join(problems))
        return False, lines
    lines.append("matches shows=%s" % shows)
    return True, lines


def main(argv):
    path = argv[1] if len(argv) > 1 else DEFAULT_CSV
    try:
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError as exc:
        print("cannot read %s: %s" % (path, exc))
        return 2
    failures = 0
    for i, row in enumerate(rows, 1):
        cid = (row.get("correlation_id") or "").strip()
        print("[%d] %s | %s | %s" % (i, row.get("requirement"), row.get("shows"), cid))
        print("    claim: %s" % ",".join([row.get("what happened") or ""] + list(row.get(None) or [])))
        try:
            ok, lines = check_row(row)
        except Exception as exc:  # report and keep going
            ok, lines = False, ["ERROR calling station: %s" % type(exc).__name__]
        for line in lines:
            print("    " + line)
        print("    => %s" % ("PASS" if ok else "FAIL"))
        failures += 0 if ok else 1
    print("%d rows, %d pass, %d fail" % (len(rows), len(rows) - failures, failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
