#!/usr/bin/env python3
"""Phase 4 runner: the guide's connect and test steps, one device at a time.

Usage:
  run_phase4.py <lamp|fan|light|alarm|uno|approval|interlock|offline> [options]

Options:
  --dry-run          print the planned calls; never contacts the station
  --ble ADDRESS      Bluetooth address (light, alarm, approval, offline; the alarm for interlock; fan over ble)
  --port PORT        USB serial port for the UNO (default /dev/ttyACM0)
  --address ADDR     override the wifi address instead of firmware/addresses/<target>.txt
  --team N           team number (default 101)

Wi-Fi addresses come from firmware/addresses/<target>.txt (one line, ip:port),
where <target> is the subcommand name (lamp.txt, fan.txt).

Every call is printed with its result, the correlation id is pulled through
get_audit_trail, and one line per step is appended to station/run-log.jsonl
(our notes, not the station audit log). The runner stops at the first
unexpected outcome. Exit codes: 0 all as expected, 1 unexpected outcome,
2 usage or config error, 3 station error.
"""

import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import mdp  # noqa: E402  (lazy: no network or token read until the first call)

LOG = os.path.join(ROOT, "station", "run-log.jsonl")
DRY = False
SUB = None


class Unexpected(Exception):
    pass


# ---------- helpers ----------

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def rate_ms(device):
    """min_interval_ms for set_indicator_color from the local rulebook, or 0."""
    path = os.path.join(ROOT, "rulebooks", f"{device}-rulebook.csv")
    try:
        with open(path, newline="") as f:
            row = next(csv.DictReader(f))
        for c in json.loads(row["constraints"]):
            if c.get("type") == "rate" and c.get("capability") == "set_indicator_color":
                return int(c["min_interval_ms"])
    except (OSError, StopIteration, KeyError, ValueError):
        pass
    return 0


def wifi_address(target, override):
    if override:
        return override
    path = os.path.join(ROOT, "firmware", "addresses", f"{target}.txt")
    try:
        with open(path) as f:
            addr = f.read().strip().splitlines()[0].strip()
        if addr.startswith("wifi="):
            addr = addr[5:]
        return addr
    except (OSError, IndexError):
        if DRY:
            return f"<missing {os.path.relpath(path, ROOT)}>"
        raise SystemExit(f"config: no wifi address in {path} (one line, ip:port) and no --address")


def need_ble(args):
    if args.ble:
        return args.ble
    if DRY:
        return "<--ble ADDRESS>"
    raise SystemExit("config: this step needs --ble ADDRESS (from scan or the Rulebook page entry)")


def log(entry):
    if DRY:
        return
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


def payload(res):
    p = mdp.result_payload(res)
    return p if isinstance(p, dict) else {"raw": p}


def raw_call(tool, args):
    """Call a tool, returning (payload, is_error). Station/transport errors propagate."""
    try:
        return payload(mdp.call(tool, args)), False
    except mdp.ToolError as exc:
        return payload(exc.result), True


def pull_audit(cid):
    if not cid:
        return None
    p, err = raw_call("get_audit_trail", {"correlation_id": cid})
    events = []
    for r in p.get("records", []) or []:
        if isinstance(r, dict):
            events.append(r.get("event") or r.get("type") or r.get("kind") or r.get("name"))
    print(f"    audit {cid}: found={p.get('found')} events={events}")
    for chk in p.get("policy_checks", []) or []:
        print(f"    policy: {json.dumps(chk)[:300]}")
    return {"found": p.get("found"), "events": events, "error": err}


def classify(p, is_error):
    """Map an invoke_direct payload to dispatched / held / <error code> / rejected / unknown."""
    status = p.get("status")
    if status == "sent" or p.get("approved_while_waiting"):
        return "dispatched"
    if status == "pending_approval":
        return "held"
    if status == "denied":
        return p.get("error") or "denied"
    if status == "rejected":
        return p.get("error") or "rejected"
    if is_error:
        return "tool_error"
    return f"unknown:{status}"


def step(label, tool, args, expect):
    """One station call. expect is a string or set of acceptable outcomes."""
    want = {expect} if isinstance(expect, str) else set(expect)
    print(f"\n[{SUB}] {label}")
    print(f"  send  {tool} {json.dumps(args)}")
    print(f"  want  {' or '.join(sorted(want))}")
    if DRY:
        return {}
    t0 = time.monotonic()
    p, is_error = raw_call(tool, args)
    ms = int((time.monotonic() - t0) * 1000)
    if tool == "invoke_direct":
        outcome = classify(p, is_error)
    elif tool == "connect_device":
        bad = is_error or str(p.get("status", "")).lower() in {"error", "refused", "denied", "failed"}
        outcome = "connected" if not bad else (p.get("error") or "connect_failed")
    else:
        outcome = "error" if is_error else "ok"
    cid = p.get("correlation_id")
    print(f"  got   {outcome} in {ms} ms")
    print(f"  result {json.dumps(p)[:1500]}")
    if p.get("device_events"):
        print(f"  device_events {json.dumps(p['device_events'])}")
    audit = pull_audit(cid)
    ok = outcome in want
    log({"ts": now(), "sub": SUB, "step": label, "tool": tool, "args": args, "expected": sorted(want),
         "outcome": outcome, "ok": ok, "correlation_id": cid, "audit": audit, "result": p})
    if not ok:
        raise Unexpected(f"{label}: expected {' or '.join(sorted(want))}, got {outcome}\n  result {json.dumps(p)}")
    return p


def pause(ms, why):
    print(f"\n[{SUB}] wait {ms} ms ({why})")
    if not DRY:
        time.sleep(ms / 1000)


def prompt(text):
    print(f"\n[{SUB}] OPERATOR: {text}")
    if DRY:
        print("  (dry run: would wait for Enter)")
        return ""
    return input("  press Enter when done (or type a value): ").strip()


def connect(device, adapter, address):
    """Connect unless list_connected_devices already shows the device."""
    if not DRY:
        p, _ = raw_call("list_connected_devices", {})
        listed = json.dumps(p.get("devices", []))
        if f'"{device}"' in listed:
            print(f"\n[{SUB}] {device} already connected, skipping connect_device")
            return
    step(f"connect {device}", "connect_device", {"adapter": adapter, "address": address}, "connected")


def inv(device, adapter, action):
    return {"invocation": f"{device}.{adapter}.{action}"}


# ---------- colour devices (lamp, fan, light, alarm) ----------

def colour_test(device, adapter, address, ok_rgb, over_rgb, repeat):
    connect(device, adapter, address)
    gap = rate_ms(device)
    settle = gap + 500 if gap else 0
    set_ok = inv(device, adapter, f"set_indicator_color:{ok_rgb}")
    step(f"{ok_rgb} within cap", "invoke_direct", set_ok, "dispatched")
    if settle:
        pause(settle, "clear the rate window so the next refusal is the magnitude one")
    step(f"{over_rgb} over cap", "invoke_direct", inv(device, adapter, f"set_indicator_color:{over_rgb}"),
         "magnitude_violation")
    if repeat:
        pause(settle, "clear the rate window before the rapid pair")
        step(f"{ok_rgb} first of rapid pair", "invoke_direct", set_ok, "dispatched")
        step(f"{ok_rgb} repeat inside {gap} ms", "invoke_direct", set_ok, "rate_violation")
    step("off (safe state)", "invoke_direct", inv(device, adapter, "set_indicator_off"), "dispatched")


def run_lamp(a, t):
    colour_test(f"team{t}_lamp", "wifi", wifi_address("lamp", a.address), "200,200,200", "255,255,255", True)


def run_fan(a, t):
    adapter, addr = ("ble", a.ble) if a.ble else ("wifi", wifi_address("fan", a.address))
    colour_test(f"team{t}_fan", adapter, addr, "150,0,0", "200,0,0", True)


def run_light(a, t):
    colour_test(f"team{t}_light", "ble", need_ble(a), "100,0,0", "255,0,0", False)


def run_alarm(a, t):
    colour_test(f"team{t}_alarm", "ble", need_ble(a), "70,0,0", "100,0,0", False)


def run_uno(a, t):
    dev = f"team{t}_uno"
    connect(dev, "usb_serial", a.port)
    step("servo_set:90 within range", "invoke_direct", inv(dev, "usb_serial", "servo_set:90"), "dispatched")
    step("servo_set:150 outside 0..120", "invoke_direct", inv(dev, "usb_serial", "servo_set:150"), "range_violation")


# ---------- approval, interlock, offline ----------

def run_approval(a, t):
    """Needs team<t>_light-rulebook-approval.csv signed (human_confirmation on set_indicator_color)."""
    dev = f"team{t}_light"
    connect(dev, "ble", need_ble(a))
    prompt("open the approval page; approve the held 100,0,0 with your passkey when it appears (2 minute limit)")
    mdp_timeout = 150
    if not DRY:
        mdp._get_session().timeout = mdp_timeout  # invoke_direct waits about a minute for approval
    p = step("100,0,0 held for a person", "invoke_direct", inv(dev, "ble", "set_indicator_color:100,0,0"),
             {"held", "dispatched"})
    if DRY:
        step("re-send with approval digest (only if the wait ended first)", "invoke_direct",
             {**inv(dev, "ble", "set_indicator_color:100,0,0"), "approval": "<constraint.digest>"}, "dispatched")
    elif classify(p, False) == "held":
        digest = (p.get("constraint") or {}).get("digest")
        if not digest:
            raise Unexpected(f"held but no constraint.digest in result: {json.dumps(p)}")
        prompt("approve it on the approval page now if you have not")
        step("re-send with approval digest", "invoke_direct",
             {**inv(dev, "ble", "set_indicator_color:100,0,0"), "approval": digest}, "dispatched")
    print(f"\n[{SUB}] cite the hold, approval.granted and actuation.dispatched ids from the Activity page")
    step("off (safe state)", "invoke_direct", inv(dev, "ble", "set_indicator_off"), "dispatched")


def run_interlock(a, t):
    """The rule (rules/interlock.json) must already be registered; no MCP tool registers rules.

    It drives team<t>_alarm (not the light, whose human_confirmation would hold every firing)
    while team<t>_uno reports distance_cm above 0 and below 50. --ble is the alarm's address.
    """
    uno, alarm = f"team{t}_uno", f"team{t}_alarm"
    connect(uno, "usb_serial", a.port)
    connect(alarm, "ble", need_ble(a))
    p = step("rule is registered", "list_input_rules", {}, "ok")
    if not DRY:
        rules = p.get("rules") or {}
        print(f"  rules {json.dumps(rules)[:800]}")
        if not rules:
            raise Unexpected("list_input_rules shows no rules: register rules/interlock.json first")

    # far: wrong state, must not fire
    prompt("keep everything at least 50 cm from the distance sensor (wrong state)")
    step("distance reading, far", "pull_telemetry", {"device_id": uno, "telemetry": "distance_cm"}, "ok")
    ans = prompt(f"confirm {alarm} stayed off and Activity shows no rule.fired (type 'fired' if it did fire)")
    if ans.lower() == "fired":
        raise Unexpected("rule fired in the wrong state (far)")

    # near: right state, must fire and dispatch 70,0,0
    prompt("hold your hand between 5 and 45 cm from the sensor and keep it there")
    step("distance reading, near", "pull_telemetry", {"device_id": uno, "telemetry": "distance_cm"}, "ok")
    cid = prompt("type the rule.fired correlation id from the Activity page")
    if not DRY:
        audit = pull_audit(cid)
        log({"ts": now(), "sub": SUB, "step": "rule.fired audit", "correlation_id": cid, "audit": audit})
        evs = [e for e in (audit or {}).get("events", []) if e]
        if not any("rule.fired" in e for e in evs) or not any("dispatched" in e for e in evs):
            raise Unexpected(f"audit for {cid} lacks rule.fired plus actuation.dispatched: {evs}")
    ans = prompt(f"move your hand away; confirm {alarm} went off (on_stop) (type 'stuck' if it stayed red)")
    if ans.lower() == "stuck":
        raise Unexpected("on_stop did not switch the alarm off")

    # unplugged UNO: the reading stops, the rule must fail safe
    prompt("hold your hand near again until the alarm is red, then unplug the UNO's USB (ask the desk)")
    cid = prompt("type the telemetry.stale correlation id from the Activity page (blank if none appeared)")
    if not cid:
        if not DRY:
            raise Unexpected("no telemetry.stale after unplugging the UNO")
    elif not DRY:
        audit = pull_audit(cid)
        log({"ts": now(), "sub": SUB, "step": "telemetry.stale audit", "correlation_id": cid, "audit": audit})
        evs = [e for e in (audit or {}).get("events", []) if e]
        if not any("stale" in e for e in evs):
            raise Unexpected(f"audit for {cid} lacks telemetry.stale: {evs}")
    ans = prompt(f"confirm {alarm} went to its safe state (off) (type 'stuck' if it stayed red)")
    if ans.lower() == "stuck":
        raise Unexpected("alarm did not fail safe when the reading went stale")
    print(f"\n[{SUB}] replug the UNO and reconnect it (connect_device usb_serial) before other tests")


def run_offline(a, t):
    dev = f"team{t}_light"
    connect(dev, "ble", need_ble(a))
    prompt(f"power off {dev} (unplug its USB) and wait about 10 seconds")
    step("command to a powered-off device", "invoke_direct", inv(dev, "ble", "set_indicator_color:100,0,0"),
         "device_offline")


RUNNERS = {"lamp": run_lamp, "fan": run_fan, "light": run_light, "alarm": run_alarm, "uno": run_uno,
           "approval": run_approval, "interlock": run_interlock, "offline": run_offline}


def main():
    global DRY, SUB
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sub", choices=sorted(RUNNERS))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ble")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--address")
    ap.add_argument("--team", default="101")
    a = ap.parse_args()
    DRY, SUB = a.dry_run, a.sub
    print(f"[{SUB}] {'DRY RUN: nothing is sent' if DRY else 'LIVE against ' + mdp.URL}")
    try:
        RUNNERS[a.sub](a, a.team)
    except Unexpected as exc:
        print(f"\n[{SUB}] STOPPED, unexpected outcome: {exc}", file=sys.stderr)
        return 1
    except mdp.MDPError as exc:
        print(f"\n[{SUB}] STOPPED, station error: {exc}", file=sys.stderr)
        log({"ts": now(), "sub": SUB, "step": "station_error", "error": str(exc)})
        return 3
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise
    print(f"\n[{SUB}] {'plan complete' if DRY else 'all outcomes as expected'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
