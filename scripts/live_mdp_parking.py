#!/usr/bin/env python3
"""Full parking sensor through MDP, for the signed v0.3 team2_uno contract.

Once a second: pull_telemetry distance_cm, then, only when the band changes,
invoke_direct alert:<level>, set_color:r,g,b and show_digit:<tens> on the UNO.
No echo (0) sends led_off, the safe state. Every call goes through the station,
so every decision and refusal is in the audit log. Results also go to
station/live-parking-<time>.jsonl. Usage: live_mdp_parking.py [seconds]
"""
import json, sys, time
sys.path.insert(0, __file__.rsplit('/', 1)[0])
import mdp

DEV, P = "team2_uno", "team2_uno.usb_serial."
secs = float(sys.argv[1]) if len(sys.argv) > 1 else 120
log = open(time.strftime("station/live-parking-%Y%m%dT%H%M%S.jsonl"), "a")

def call(tool, args):
    try:
        r = mdp.call(tool, args); t = r.get("structuredContent") or r
        if "content" in t: t = json.loads(t["content"][0]["text"])
    except BaseException as e:
        t = {"status": "client_error", "error": str(e)}
    log.write(json.dumps({"t": time.time(), "tool": tool, "args": args, "result": t}) + "\n"); log.flush()
    return t

def plan(d):
    if d <= 0: return None
    level = 4 if d < 10 else 3 if d < 20 else 2 if d < 35 else 1 if d < 50 else 0
    color = "1,0,0" if d < 20 else "1,1,0" if d < 50 else "0,1,0"
    return level, color, min(d // 10, 9)

# Stop early if the contract is still v0.1 (alert unknown there).
c = call("get_device_contract", {"device_id": DEV})
caps = json.dumps(c)
if '"alert"' not in caps:
    sys.exit("team2_uno contract has no alert capability yet: ask the desk to sign the v0.3 rulebook")

state = {"alert": None, "set_color": None, "show_digit": None}
end = time.time() + secs
print(f"running {secs:.0f} s through MDP (full parking sensor)")
while time.time() < end:
    t0 = time.time()
    r = call("pull_telemetry", {"device_id": DEV, "telemetry": "distance_cm"})
    d = r.get("value")
    if isinstance(d, (int, float)):
        p = plan(int(d)); out = []
        if p is None:
            if any(v is not None for v in state.values()):
                s = call("invoke_direct", {"invocation": P + "led_off"}); out.append(f"led_off {s.get('status')}")
                state = dict.fromkeys(state)
        else:
            for cmd, val in zip(("alert", "set_color", "show_digit"), p):
                if state[cmd] != val:
                    s = call("invoke_direct", {"invocation": P + f"{cmd}:{val}"})
                    out.append(f"{cmd}:{val} {s.get('status')}{' ' + s['error'] if s.get('error') else ''}")
                    if s.get("status") == "sent": state[cmd] = val
        if out: print(f"  {int(d):4} cm  " + ", ".join(out))
    time.sleep(max(0, 1 - (time.time() - t0)))
s = call("invoke_direct", {"invocation": P + "led_off"})
print("finished with led_off ->", s.get("status"))
