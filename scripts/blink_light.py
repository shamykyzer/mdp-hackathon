#!/usr/bin/env python3
"""Alternate team2_light blue and green through MDP, then switch it off.
Usage: blink_light.py [seconds] [interval_s]"""
import json, sys, time
sys.path.insert(0, __file__.rsplit('/', 1)[0])
import mdp
secs = float(sys.argv[1]) if len(sys.argv) > 1 else 20
step = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
L = "team2_light.ble."
def send(c):
    r = mdp.call("invoke_direct", {"invocation": L + c}); t = json.loads(r["content"][0]["text"])
    return t.get("status"), t.get("error"), t.get("correlation_id")
end, colours, i = time.time() + secs, [("blue", "0,0,100"), ("green", "0,100,0")], 0
while time.time() < end:
    t0 = time.time(); name, rgb = colours[i % 2]
    print(f"  {name:5}", *send("set_indicator_color:" + rgb)); i += 1
    time.sleep(max(0, step - (time.time() - t0)))
print("  off  ", *send("set_indicator_off"))
