#!/usr/bin/env python3
"""Full parking sensor through MDP, for the signed v0.3 team2_uno contract.

Once a second: pull_telemetry distance_cm, then, only when the band changes,
invoke_direct alert:<level>, set_color:r,g,b and show_digit:<tens> on the UNO.
No echo (0) sends led_off, the safe state. Every call goes through the station,
so every decision and refusal is in the audit log. Results also go to
station/live-parking-<time>.jsonl. Usage: live_mdp_parking.py [seconds]
Set NTFY_TOPIC in config.env to get a phone alert when the sensor reads very close.
"""
import json, shlex, sys, threading, time, urllib.parse, urllib.request
from pathlib import Path
sys.path.insert(0, __file__.rsplit('/', 1)[0])
import mdp

DEV, P = "team2_uno", "team2_uno.usb_serial."
args = [a for a in sys.argv[1:] if not a.startswith("--")]
secs = float(args[0]) if args else 120
USE_LIGHT = "--light" in sys.argv
LIGHT = "team2_light.ble."
LIGHT_RGB = {"1,0,0": "100,0,0", "1,1,0": "100,100,0", "0,1,0": "0,100,0"}  # inside the light's 50% cap (127)
log = open(time.strftime("station/live-parking-%Y%m%dT%H%M%S.jsonl"), "a")
log_lock = threading.Lock()

def read_topic():
    topic = ""
    try:
        with (Path(__file__).resolve().parents[1] / "config.env").open(encoding="utf-8") as config:
            for line in config:
                key, sep, value = line.partition("=")
                if sep and key.strip() == "NTFY_TOPIC":
                    parts = shlex.split(value, comments=True)
                    topic = parts[0].strip() if parts else ""
    except FileNotFoundError:
        pass
    return topic

topic = read_topic()
if not topic: print("ntfy alerts off")

def notify(d):
    path = topic
    try:
        path = urllib.parse.quote(topic, safe="")
        req = urllib.request.Request("https://ntfy.sh/" + path, f"Very close: {d} cm".encode("utf-8"),
                                     {"Title": "team2 parking sensor", "Priority": "high", "Tags": "warning",
                                      # tap "Speak" on the iPhone: runs the "MDP Speak" Shortcut, which reads it aloud
                                      "Actions": "view, Speak, shortcuts://run-shortcut?name=MDP%20Speak&input=text&text="
                                                 + urllib.parse.quote(f"Very close, {d} centimetres")},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=3):
            result = "ok"
    except BaseException as e:
        result = str(e).replace(path, "[redacted]").replace(topic, "[redacted]")
    with log_lock:
        log.write(json.dumps({"t": time.time(), "tool": "ntfy", "result": result}) + "\n"); log.flush()

def call(tool, args):
    try:
        r = mdp.call(tool, args); t = r.get("structuredContent") or r
        if "content" in t: t = json.loads(t["content"][0]["text"])
    except BaseException as e:
        t = {"status": "client_error", "error": str(e)}
    with log_lock:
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

state = {"alert": None, "set_color": None, "show_digit": None, "light": None}
prev_level, last_notify = None, float("-inf")
end = time.time() + secs
print(f"running {secs:.0f} s through MDP (full parking sensor)")
while time.time() < end:
    t0 = time.time()
    r = call("pull_telemetry", {"device_id": DEV, "telemetry": "distance_cm"})
    d = r.get("value")
    p = plan(int(d)) if isinstance(d, (int, float)) else None
    if isinstance(d, (int, float)):
        out = []
        if p is None:
            if any(v is not None for v in state.values()):
                s = call("invoke_direct", {"invocation": P + "led_off"}); out.append(f"led_off {s.get('status')}")
                if USE_LIGHT:
                    s = call("invoke_direct", {"invocation": LIGHT + "set_indicator_off"}); out.append(f"light off {s.get('status')}")
                state = dict.fromkeys(state)
        else:
            if topic and p[0] == 4 and prev_level != 4:
                now = time.monotonic()
                if now - last_notify >= 30:
                    threading.Thread(target=notify, args=(d,), daemon=True).start()
                    last_notify = now
                    out.append("ntfy sent")
            if USE_LIGHT and state["light"] != p[1]:
                s = call("invoke_direct", {"invocation": LIGHT + "set_indicator_color:" + LIGHT_RGB[p[1]]})
                out.append(f"light {LIGHT_RGB[p[1]]} {s.get('status')}{' ' + s['error'] if s.get('error') else ''}")
                if s.get("status") == "sent": state["light"] = p[1]
            for cmd, val in zip(("alert", "set_color", "show_digit"), p):
                if state[cmd] != val:
                    s = call("invoke_direct", {"invocation": P + f"{cmd}:{val}"})
                    out.append(f"{cmd}:{val} {s.get('status')}{' ' + s['error'] if s.get('error') else ''}")
                    if s.get("status") == "sent": state[cmd] = val
        if out: print(f"  {int(d):4} cm  " + ", ".join(out))
    prev_level = p[0] if p else None
    time.sleep(max(0, 1 - (time.time() - t0)))
s = call("invoke_direct", {"invocation": P + "led_off"})
if USE_LIGHT: call("invoke_direct", {"invocation": LIGHT + "set_indicator_off"})
print("finished with led_off ->", s.get("status"))
