#!/usr/bin/env python3
"""Two-minute parking-sensor run through MDP using the signed v0.1 UNO contract.

Reads distance_cm with pull_telemetry once a second and drives led_on, led_off
and buzzer_beep with invoke_direct. Every call goes through the station, so every
decision is in the audit log. Writes each result to station/live-mdp-<time>.jsonl.
Usage: live_mdp_uno.py [seconds]
"""
import json, sys, time
sys.path.insert(0, __file__.rsplit('/', 1)[0])
import mdp

DEV, P = "team2_uno", "team2_uno.usb_serial."
secs = float(sys.argv[1]) if len(sys.argv) > 1 else 120
log = open(time.strftime("station/live-mdp-%Y%m%dT%H%M%S.jsonl"), "a")

def body(r):
    t = r.get("structuredContent") or r
    if "content" in t:
        try: t = json.loads(t["content"][0]["text"])
        except Exception: pass
    return t

def call(tool, args):
    try: t = body(mdp.call(tool, args))
    except BaseException as e: t = {"status": "client_error", "error": str(e)}
    log.write(json.dumps({"t": time.time(), "tool": tool, "args": args, "result": t}) + "\n"); log.flush()
    return t

def band(d):
    if d <= 0 or d >= 50: return "far"
    return "touch" if d < 10 else "near" if d < 20 else "mid"

led, last_beep, last_band, counts = None, 0.0, None, {}
end = time.time() + secs
print(f"running {secs:.0f} s through MDP")
while time.time() < end:
    t0 = time.time()
    r = call("pull_telemetry", {"device_id": DEV, "telemetry": "distance_cm"})
    d = r.get("value")
    if not isinstance(d, (int, float)):
        print("  read failed:", r); time.sleep(1); continue
    b = band(d)
    want_led = b in ("touch", "near")
    if want_led != led:
        r2 = call("invoke_direct", {"invocation": P + ("led_on" if want_led else "led_off")})
        led = want_led; counts[r2.get("status")] = counts.get(r2.get("status"), 0) + 1
    gap = {"touch": 2.1, "near": 2.1, "mid": 4.0}.get(b)
    beep = ""
    if gap and time.time() - last_beep >= gap:
        ms = 500 if b == "touch" else 150
        r3 = call("invoke_direct", {"invocation": P + f"buzzer_beep:{ms}"})
        last_beep = time.time(); counts[r3.get("status")] = counts.get(r3.get("status"), 0) + 1
        beep = f" beep {ms} ms -> {r3.get('status')} {r3.get('error') or ''}".rstrip()
    if b != last_band or beep:
        print(f"  {d:4} cm  {b:5}  led {'on ' if led else 'off'}{beep}")
        last_band = b
    time.sleep(max(0, 1 - (time.time() - t0)))
r = call("invoke_direct", {"invocation": P + "led_off"})
print("finished with led_off ->", r.get("status"), "| command results:", counts)
