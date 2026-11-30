#!/usr/bin/env python3
"""Regression test: with TEAM=1 the generator must reproduce the guide's rows.

Extracts the ```csv blocks from docs/mdp-team-guide.md, picks the ones for
team1_lamp, team1_light and team1_uno, and compares them byte for byte with
the generator's output (trailing newlines ignored). Also checks the approval
variant differs from the light row only in outcome and version, and checks
the UNO music variant against the approval row.
"""
import csv
import html
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_rulebooks as gen  # noqa: E402

GUIDE = os.path.join(os.path.dirname(HERE), "docs", "mdp-team-guide.md")


def guide_blocks():
    with open(GUIDE, encoding="utf-8") as f:
        text = html.unescape(f.read())
    blocks = re.findall(r"^```csv\n(.*?)^```", text, flags=re.S | re.M)
    by_id = {}
    for b in blocks:
        lines = b.strip("\n").split("\n")
        if len(lines) == 2 and lines[0].startswith("device_id,"):
            by_id[lines[1].split(",", 1)[0]] = b
    return by_id


def main():
    failures = 0
    blocks = guide_blocks()
    expected = {
        "team1_lamp-rulebook.csv": "team1_lamp",
        "team1_light-rulebook.csv": "team1_light",
        "team1_uno-rulebook.csv": "team1_uno",
    }
    built = gen.build_all("1")
    with tempfile.TemporaryDirectory() as tmp:
        for fname, dev in expected.items():
            path = os.path.join(tmp, fname)
            gen.write_csv(path, built[fname])
            with open(path, "rb") as f:
                got = f.read().rstrip(b"\r\n")
            want = blocks.get(dev, "").encode("utf-8").rstrip(b"\r\n")
            if not want:
                print(f"FAIL {fname}: no guide block for {dev}")
                failures += 1
            elif got == want:
                print(f"PASS {fname}: byte-identical to guide row {dev} ({len(got)} bytes)")
            else:
                i = next((k for k in range(min(len(got), len(want))) if got[k] != want[k]),
                         min(len(got), len(want)))
                print(f"FAIL {fname}: differs at byte {i}")
                print(f"  got : {got[max(0, i - 40):i + 40]!r}")
                print(f"  want: {want[max(0, i - 40):i + 40]!r}")
                failures += 1

    # Approval variant: same as light except outcome on set_indicator_color and version 0.2.
    light = built["team1_light-rulebook.csv"]
    appr = built["team1_light-rulebook-approval.csv"]
    caps = json.loads(gen.dumps(appr["capabilities"]))
    color = next(c for c in caps if c["name"] == "set_indicator_color")
    stripped = dict(appr, version=light["version"],
                    capabilities=[{k: v for k, v in c.items() if k != "outcome"} for c in caps])
    ok = (color.get("outcome") == "human_confirmation"
          and appr["version"] == "0.2"
          and sum("outcome" in c for c in caps) == 1
          and stripped == light)
    if ok:
        print("PASS team1_light-rulebook-approval.csv: light row plus outcome human_confirmation, version 0.2")
    else:
        print("FAIL team1_light-rulebook-approval.csv: unexpected differences from light row")
        failures += 1

    # Fan and alarm: written to CSV, read back, and checked for exactly the agreed limits.
    mag = {"capability": "set_indicator_color", "param": "*", "type": "magnitude", "scale_max": 255}
    want_new = {
        "team1_fan-rulebook.csv": {
            "device_id": "team1_fan", "device_name": "Team 1 fan", "model": "team1_fan",
            "policies": [{"key": "speed_cap", "value": "Never above 60%"},
                         {"key": "speed_rate", "value": "Changes at most every 3 s"}],
            "constraints": [dict(mag, max_pct=60),
                            {"capability": "set_indicator_color", "type": "rate",
                             "min_interval_ms": 3000}],
        },
        "team1_alarm-rulebook.csv": {
            "device_id": "team1_alarm", "device_name": "Team 1 alarm", "model": "team1_alarm",
            "policies": [{"key": "alarm_cap", "value": "Never brighter than 30%"}],
            "constraints": [dict(mag, max_pct=30)],
        },
    }
    starter_caps = light["capabilities"]  # same two capabilities as the guide's light row
    with tempfile.TemporaryDirectory() as tmp:
        for fname, w in want_new.items():
            path = os.path.join(tmp, fname)
            gen.write_csv(path, built[fname])
            with open(path, encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))
            problems = []
            if len(rows) != 2 or rows[0] != gen.HEADER or len(rows[1]) != 11:
                problems.append("shape is not header plus one 11-column row")
            else:
                rec = dict(zip(gen.HEADER, rows[1]))
                for col in ("device_id", "device_name", "model"):
                    if rec[col] != w[col]:
                        problems.append(f"{col} {rec[col]!r} != {w[col]!r}")
                if rec["manufacturer"] != "Team 1" or rec["version"] != "0.1":
                    problems.append("manufacturer or version wrong")
                if json.loads(rec["capabilities"]) != starter_caps:
                    problems.append("capabilities differ from the starter firmware's two")
                if json.loads(rec["policies"]) != w["policies"]:
                    problems.append("policies differ")
                if json.loads(rec["constraints"]) != w["constraints"]:
                    problems.append("constraints differ")
                if rec["sequence"] or rec["issuer"] or rec["signature"]:
                    problems.append("sequence, issuer or signature not empty")
            if problems:
                print(f"FAIL {fname}: " + "; ".join(problems))
                failures += 1
            else:
                print(f"PASS {fname}: parses, limits exactly {w['constraints']}")

    filename = "team2_uno-rulebook-music.csv"
    team2 = gen.build_all("2")
    approval = team2["team2_uno-rulebook-approval.csv"]
    params = ["tempo_ms"] + [f"n{i}" for i in range(1, 17)]
    melody = {"capability": "play_melody"}
    expected_music = dict(
        approval,
        version="0.5",
        capabilities=approval["capabilities"][:-1] + [{
            "name": "play_melody", "kind": "action",
            "description": "Play 16 steps of 100 to 500 ms each. Use MIDI notes 48 to 96 "
                           "or 0 for a rest. Pad shorter melodies with 0.",
            "usage": "invoke play_melody:" + ",".join("{" + p + "}" for p in params),
            "risk": "medium", "outcome": "permit", "safe_state_command": "led_off",
            "params": [{"name": p, "type": "int"} for p in params],
        }] + approval["capabilities"][-1:],
        policies=approval["policies"] + [{
            "key": "melody",
            "value": "Melody: at most 16 notes and 8 seconds, C3 to C7 only, at most one every 10 s",
        }],
        constraints=approval["constraints"] + [
            dict(melody, type="range", param=p, min=lo, max=hi)
            for p, lo, hi in zip(params, [100] + [0] * 16, [500] + [96] * 16)
        ] + [dict(melody, type="rate", min_interval_ms=10000)],
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, filename)
        gen.write_csv(path, team2[filename])
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        if (len(rows) == 2 and rows[0] == gen.HEADER
                and len(rows[1]) == len(gen.HEADER) and rows[1][-3:] == ["", "", ""]):
            music = dict(zip(gen.HEADER[:-3], rows[1][:-3]))
            for col in ("capabilities", "policies", "constraints"):
                music[col] = json.loads(music[col])
        else:
            music = None
        if music == expected_music:
            print(f"PASS {filename}: approval row plus play_melody and its limits, version 0.5")
        else:
            print(f"FAIL {filename}: unexpected differences from the expected music row")
            failures += 1

    print(f"{'OK' if failures == 0 else 'FAILED'}: {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
