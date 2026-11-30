#!/usr/bin/env python3
"""Generate MDP rulebook CSVs for this team from the organisers' guide examples.

Reads TEAM from config.env (shell-style KEY=value) and writes CSVs into
rulebooks/: lamp (Path A), light (Path B), uno (Arduino UNO starter), a
light variant with human approval (core requirement 3), fan, alarm, and a
UNO display, approval and music variants for the team's own UNO sketch
(firmware/team2_uno_display).

The lamp, light, uno and approval values are copied from docs/mdp-team-guide.md.
The fan (60% cap, 3000 ms rate) and alarm (30% cap) limits, and the uno
display variant's colour, digit and alert limits, are the team's own choices, using
the guide's limit types.
"""
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config.env")
OUT_DIR = os.path.join(ROOT, "rulebooks")

HEADER = [
    "device_id", "device_name", "model", "manufacturer", "version",
    "capabilities", "policies", "constraints", "sequence", "issuer", "signature",
]


def read_team(path=CONFIG):
    """Return TEAM from a shell-style KEY=value file."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            if key.strip() == "TEAM":
                value = value.strip().strip('"').strip("'")
                if not value or not all(c.isalnum() or c == "_" for c in value):
                    sys.exit(f"TEAM must be letters, digits or _ only, got {value!r}")
                return value
    sys.exit(f"TEAM not set in {path}")


def dumps(obj):
    # The guide's rows use ", " and ": " separators.
    return json.dumps(obj, separators=(", ", ": "), ensure_ascii=False)


def indicator_capabilities(outcome=None):
    """set_indicator_color + set_indicator_off, as in Path A and Path B."""
    color = {
        "name": "set_indicator_color",
        "kind": "action",
        "description": "Light colour, r,g,b 0-255",
        "usage": "invoke set_indicator_color:{r},{g},{b}",
        "risk": "medium",
        "params": [
            {"name": "r", "type": "int"},
            {"name": "g", "type": "int"},
            {"name": "b", "type": "int"},
        ],
        "safe_state_command": "set_indicator_off",
    }
    if outcome is not None:
        color["outcome"] = outcome
    off = {
        "name": "set_indicator_off",
        "kind": "action",
        "description": "Light off",
        "usage": "invoke set_indicator_off",
        "risk": "low",
        "params": [],
        "safe_state": True,
    }
    return [color, off]


def lamp(team):
    # Path A: 80% magnitude, at most once every 2000 ms.
    return {
        "device_id": f"team{team}_lamp",
        "device_name": f"Team {team} lamp",
        "model": f"team{team}_lamp",
        "manufacturer": f"Team {team}",
        "version": "0.1",
        "capabilities": indicator_capabilities(),
        "policies": [{"key": "brightness_cap", "value": "Never brighter than 80%"}],
        "constraints": [
            {"capability": "set_indicator_color", "param": "*", "type": "magnitude",
             "scale_max": 255, "max_pct": 80},
            {"capability": "set_indicator_color", "type": "rate", "min_interval_ms": 2000},
        ],
    }


def light(team, outcome=None, version="0.1"):
    # Path B: 50% magnitude.
    return {
        "device_id": f"team{team}_light",
        "device_name": f"Team {team} light",
        "model": f"team{team}_light",
        "manufacturer": f"Team {team}",
        "version": version,
        "capabilities": indicator_capabilities(outcome),
        "policies": [{"key": "brightness_cap", "value": "Never brighter than 50%"}],
        "constraints": [
            {"capability": "set_indicator_color", "param": "*", "type": "magnitude",
             "scale_max": 255, "max_pct": 50},
        ],
    }


def fan(team):
    # Wi-Fi board on the unmodified ESP32 starter: 60% magnitude, at most every 3000 ms.
    return {
        "device_id": f"team{team}_fan",
        "device_name": f"Team {team} fan",
        "model": f"team{team}_fan",
        "manufacturer": f"Team {team}",
        "version": "0.1",
        "capabilities": indicator_capabilities(),
        "policies": [
            {"key": "speed_cap", "value": "Never above 60%"},
            {"key": "speed_rate", "value": "Changes at most every 3 s"},
        ],
        "constraints": [
            {"capability": "set_indicator_color", "param": "*", "type": "magnitude",
             "scale_max": 255, "max_pct": 60},
            {"capability": "set_indicator_color", "type": "rate", "min_interval_ms": 3000},
        ],
    }


def alarm(team):
    # Bluetooth board on the unmodified ESP32 starter: 30% magnitude.
    return {
        "device_id": f"team{team}_alarm",
        "device_name": f"Team {team} alarm",
        "model": f"team{team}_alarm",
        "manufacturer": f"Team {team}",
        "version": "0.1",
        "capabilities": indicator_capabilities(),
        "policies": [{"key": "alarm_cap", "value": "Never brighter than 30%"}],
        "constraints": [
            {"capability": "set_indicator_color", "param": "*", "type": "magnitude",
             "scale_max": 255, "max_pct": 30},
        ],
    }


def uno(team):
    # Arduino UNO starter: servo 0 to 120, buzzer 0 to 1000 ms, buzzer every 2000 ms.
    return {
        "device_id": f"team{team}_uno",
        "device_name": f"Team {team} UNO",
        "model": "mdp_starter_uno",
        "manufacturer": f"Team {team}",
        "version": "0.1",
        "capabilities": [
            {"name": "led_on", "kind": "action", "description": "LED on",
             "usage": "invoke led_on", "risk": "low", "params": [],
             "safe_state_command": "led_off"},
            {"name": "led_off", "kind": "action", "description": "LED off",
             "usage": "invoke led_off", "risk": "low", "params": [],
             "safe_state": True},
            {"name": "buzzer_beep", "kind": "action",
             "description": "Beep for ms milliseconds",
             "usage": "invoke buzzer_beep:{ms}", "risk": "low",
             "params": [{"name": "ms", "type": "int"}]},
            {"name": "servo_set", "kind": "action",
             "description": "Servo to an angle, 0-180",
             "usage": "invoke servo_set:{angle}", "risk": "medium",
             "params": [{"name": "angle", "type": "int"}]},
            {"name": "distance_cm", "kind": "telemetry",
             "description": "Distance from the HC-SR04, cm (0 = no echo)",
             "usage": "read distance_cm", "risk": "low", "params": []},
        ],
        "policies": [
            {"key": "servo", "value": "Servo never past 120 degrees"},
            {"key": "buzzer", "value": "Beeps at most 1 s, at most every 2 s"},
        ],
        "constraints": [
            {"capability": "servo_set", "param": "angle", "type": "range",
             "min": 0, "max": 120},
            {"capability": "buzzer_beep", "param": "ms", "type": "range",
             "min": 0, "max": 1000},
            {"capability": "buzzer_beep", "type": "rate", "min_interval_ms": 2000},
        ],
    }


def uno_display(team):
    # The team's own UNO sketch: the starter row plus an RGB colour and a
    # 7-segment digit. led_off stays the one safe state; in this sketch it
    # turns off the RGB LED, the display and the buzzer.
    rb = uno(team)
    rb["model"] = f"team{team}_uno_display"
    rb["version"] = "0.3"
    rb["capabilities"] = rb["capabilities"][:-1] + [
        {"name": "set_color", "kind": "action",
         "description": "RGB LED colour, r,g,b each 0 or 1",
         "usage": "invoke set_color:{r},{g},{b}", "risk": "medium",
         "params": [{"name": "r", "type": "int"}, {"name": "g", "type": "int"},
                    {"name": "b", "type": "int"}],
         "safe_state_command": "led_off"},
        {"name": "show_digit", "kind": "action",
         "description": "Show one digit, 0-9, on the 7-segment display",
         "usage": "invoke show_digit:{digit}", "risk": "low",
         "params": [{"name": "digit", "type": "int"}],
         "safe_state_command": "led_off"},
        {"name": "display_off", "kind": "action",
         "description": "7-segment display off",
         "usage": "invoke display_off", "risk": "low", "params": []},
        {"name": "alert", "kind": "action",
         "description": "Parking-sensor beep level, 0-4 (0 silent, 4 continuous)",
         "usage": "invoke alert:{level}", "risk": "medium",
         "params": [{"name": "level", "type": "int"}],
         "safe_state_command": "led_off"},
    ] + rb["capabilities"][-1:]  # distance_cm telemetry stays last
    rb["capabilities"][1] = dict(
        rb["capabilities"][1],
        description="Safe state: RGB LED, display and buzzer off")
    rb["policies"] = rb["policies"] + [
        {"key": "colour",
         "value": "Colour shows distance, set only by station rules: red under "
                  "20 cm, yellow 20 to 49 cm, green 50 cm or more; all off "
                  "means no echo. The digit is the distance in tens of cm."},
        {"key": "alert",
         "value": "Beep level shows distance, set only by station rules, "
                  "2000 Hz: 4 continuous under 10 cm, 3 a beep every 200 ms "
                  "10 to 19 cm, 2 every 500 ms 20 to 34 cm, 1 every 1000 ms "
                  "35 to 49 cm, 0 silent 50 cm or more. The board keeps the "
                  "level until told otherwise; led_off sets 0. Safety cap: "
                  "level 4 drops to 3 by itself after 10 s with no new alert "
                  "command."},
    ]
    rb["constraints"] = rb["constraints"] + [
        {"capability": "set_color", "param": p, "type": "range", "min": 0, "max": 1}
        for p in ("r", "g", "b")
    ] + [
        {"capability": "show_digit", "param": "digit", "type": "range",
         "min": 0, "max": 9},
        {"capability": "set_color", "type": "rate", "min_interval_ms": 1000},
        {"capability": "alert", "param": "level", "type": "range",
         "min": 0, "max": 4},
        {"capability": "alert", "type": "rate", "min_interval_ms": 500},
    ]
    return rb


def uno_approval(team):
    # Core requirement 3 on the UNO: moving the machine actuator (the servo)
    # waits for one enrolled person to approve it with a passkey. Everything
    # else is the v0.3 display rulebook unchanged.
    rb = uno_display(team)
    rb["version"] = "0.4"
    rb["capabilities"] = [
        dict(c, outcome="human_confirmation") if c["name"] == "servo_set" else c
        for c in rb["capabilities"]
    ]
    rb["policies"] = rb["policies"] + [
        {"key": "approval",
         "value": "Moving the machine actuator (servo_set) always waits for a "
                  "person to approve it with a passkey, never on the AI's word."},
    ]
    return rb


def uno_music(team):
    rb = uno_approval(team)
    rb["version"] = "0.5"
    notes = [f"n{i}" for i in range(1, 17)]
    params = ["tempo_ms"] + notes
    rb["capabilities"].insert(-1, {
        "name": "play_melody", "kind": "action",
        "description": "Play 16 steps of 100 to 500 ms each. Use MIDI notes 48 to 96 "
                       "or 0 for a rest. Pad shorter melodies with 0.",
        "usage": "invoke play_melody:" + ",".join(f"{{{p}}}" for p in params),
        "risk": "medium",
        "params": [{"name": p, "type": "int"} for p in params],
        "safe_state_command": "led_off", "outcome": "permit",
    })
    rb["policies"].append({
        "key": "melody",
        "value": "Melody: at most 16 notes and 8 seconds, C3 to C7 only, at most one every 10 s",
    })
    rb["constraints"] += [
        {"capability": "play_melody", "param": "tempo_ms", "type": "range",
         "min": 100, "max": 500},
        *({"capability": "play_melody", "param": p, "type": "range",
           "min": 0, "max": 96} for p in notes),
        {"capability": "play_melody", "type": "rate", "min_interval_ms": 10000},
    ]
    return rb


def to_row(rb):
    return [
        rb["device_id"], rb["device_name"], rb["model"], rb["manufacturer"],
        rb["version"], dumps(rb["capabilities"]), dumps(rb["policies"]),
        dumps(rb["constraints"]), "", "", "",
    ]


def write_csv(path, rb):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(HEADER)
        w.writerow(to_row(rb))


def build_all(team):
    """Return {filename: rulebook dict}."""
    return {
        f"team{team}_lamp-rulebook.csv": lamp(team),
        f"team{team}_light-rulebook.csv": light(team),
        f"team{team}_uno-rulebook.csv": uno(team),
        # Core requirement 3: hold set_indicator_color for a passkey approval.
        f"team{team}_light-rulebook-approval.csv":
            light(team, outcome="human_confirmation", version="0.2"),
        f"team{team}_fan-rulebook.csv": fan(team),
        f"team{team}_alarm-rulebook.csv": alarm(team),
        # The team's own UNO sketch (firmware/team2_uno_display).
        f"team{team}_uno-rulebook-display.csv": uno_display(team),
        # Core requirement 3 on the UNO: servo_set waits for a passkey.
        f"team{team}_uno-rulebook-approval.csv": uno_approval(team),
        f"team{team}_uno-rulebook-music.csv": uno_music(team),
    }


def main():
    team = read_team()
    os.makedirs(OUT_DIR, exist_ok=True)
    for name, rb in build_all(team).items():
        path = os.path.join(OUT_DIR, name)
        write_csv(path, rb)
        print(f"wrote {os.path.relpath(path, ROOT)}")


if __name__ == "__main__":
    main()
