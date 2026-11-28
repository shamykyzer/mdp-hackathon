#!/usr/bin/env python3
"""Check MDP rulebook CSVs against the rules in docs/mdp-team-guide.md section 4.

Usage: check_rulebook.py <csv> [<csv> ...]
Prints PASS or FAIL per file and exits non-zero if any file fails.
"""
import csv
import json
import re
import sys

HEADER = [
    "device_id", "device_name", "model", "manufacturer", "version",
    "capabilities", "policies", "constraints", "sequence", "issuer", "signature",
]
# Guide section 4, "What you decide" table: required fields per limit type.
CONSTRAINT_FIELDS = {
    "range": {"param", "min", "max"},
    "magnitude": {"param", "scale_max", "max_pct"},
    "rate": {"min_interval_ms"},
    "time_window": {"start", "end", "tz"},
}
# A board you build is tier 3: MDP refuses anything above medium.
ALLOWED_RISK = {"low", "medium"}
OUTCOMES = {"permit", "human_confirmation", "second_person_approval", "refuse"}
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")


def check(path):
    errs = []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            rows = [r for r in csv.reader(f) if r]
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        return [f"cannot read: {e}"]
    if not rows:
        return ["empty file"]
    if rows[0] != HEADER:
        errs.append(f"header mismatch: {rows[0]}")
    data = rows[1:]
    if len(data) != 1:
        errs.append(f"expected exactly 1 data row, found {len(data)}")
        if not data:
            return errs
    row = data[0]
    if len(row) != 11:
        errs.append(f"expected 11 columns, found {len(row)}")
        return errs
    rec = dict(zip(HEADER, row))

    did = rec["device_id"]
    if not DEVICE_ID_RE.match(did):
        errs.append(f"device_id {did!r} must be letters, digits and _ only (no '.')")
    for col in ("sequence", "issuer", "signature"):
        if rec[col] != "":
            errs.append(f"{col} must be empty (the desk fills it when signing)")

    parsed = {}
    for col in ("capabilities", "policies", "constraints"):
        try:
            val = json.loads(rec[col])
        except json.JSONDecodeError as e:
            errs.append(f"{col} is not valid JSON: {e}")
            continue
        if not isinstance(val, list):
            errs.append(f"{col} must be a JSON list")
            continue
        parsed[col] = val
    if "capabilities" not in parsed:
        return errs

    caps = {}
    for i, c in enumerate(parsed["capabilities"]):
        if not isinstance(c, dict) or "name" not in c:
            errs.append(f"capability #{i} has no name")
            continue
        if c["name"] in caps:
            errs.append(f"duplicate capability {c['name']!r}")
        caps[c["name"]] = c
    safe = [n for n, c in caps.items() if c.get("safe_state") is True]
    if len(safe) != 1:
        errs.append(f"exactly one capability must have safe_state true, found {safe}")
    for n, c in caps.items():
        if c.get("risk") not in ALLOWED_RISK:
            errs.append(f"{n}: risk {c.get('risk')!r} not low or medium (tier 3 boards are refused above medium)")
        ssc = c.get("safe_state_command")
        if ssc is not None and ssc not in caps:
            errs.append(f"{n}: safe_state_command {ssc!r} is not a capability")
        if "outcome" in c and c["outcome"] not in OUTCOMES:
            errs.append(f"{n}: outcome {c['outcome']!r} not one of {sorted(OUTCOMES)}")

    for i, k in enumerate(parsed.get("constraints", [])):
        tag = f"constraint #{i}"
        if not isinstance(k, dict):
            errs.append(f"{tag} is not an object")
            continue
        cap = k.get("capability")
        if cap not in caps:
            errs.append(f"{tag}: capability {cap!r} is not a capability")
            continue
        typ = k.get("type")
        if typ not in CONSTRAINT_FIELDS:
            errs.append(f"{tag}: type {typ!r} not one of {sorted(CONSTRAINT_FIELDS)}")
            continue
        missing = CONSTRAINT_FIELDS[typ] - set(k)
        if missing:
            errs.append(f"{tag} ({typ}): missing {sorted(missing)}")
        param_names = {p.get("name") for p in caps[cap].get("params", []) if isinstance(p, dict)}
        # range and magnitude require param (checked above); rate and time_window may omit it.
        if "param" in k and k["param"] != "*" and k["param"] not in param_names:
            errs.append(f"{tag}: param {k['param']!r} is not '*' or a param of {cap}")
    return errs


def main(argv):
    if not argv:
        print((__doc__ or "").strip())
        return 2
    failed = 0
    for path in argv:
        errs = check(path)
        if errs:
            failed += 1
            print(f"FAIL {path}")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"PASS {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
