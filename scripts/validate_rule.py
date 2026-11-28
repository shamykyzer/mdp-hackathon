#!/usr/bin/env python3
"""Validate a rule JSON against the station's get_rule_schema (stdlib only).

Usage: validate_rule.py [--rulebook <csv>] rules/interlock.json [station/rule-schema.json]

The station schema is descriptive (a grammar with example shapes), not JSON
Schema, so this checks the rule against the keys and forms it lists. It also
checks every invoke against rulebooks/<device>-rulebook.csv: the capability
exists, the adapter is a listed one, and magnitude/range limits hold.
--rulebook <csv> checks invokes for that CSV's device_id against it instead
(for a variant such as rulebooks/team2_uno-rulebook-display.csv); it may be
given more than once.
"""

import csv
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OPS = {">", ">=", "<", "<=", "==", "!="}
INVOKE_RE = re.compile(r"^([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)(?::(.+))?$")


class V:
    def __init__(self, schema, rulebooks=None):
        self.rulebooks = rulebooks or {}
        self.errors = []
        self.notes = []
        self.schema = schema
        self.rule_keys = set(schema["rule"].keys())
        self.exec_keys = set(schema["rule"]["execution"].keys())

    def err(self, path, msg):
        self.errors.append(f"{path}: {msg}")

    def num(self, x):
        return isinstance(x, (int, float)) and not isinstance(x, bool)

    def trigger(self, t, path):
        if not isinstance(t, dict) or len(t) == 0:
            return self.err(path, "trigger_expr must be a non-empty object")
        if "op" in t:
            if t["op"] not in {"any", "all", "seq", "not"}:
                self.err(path, f"bad op {t['op']!r}")
            items = t.get("items")
            if not isinstance(items, list) or not items:
                return self.err(path, "op needs a non-empty items list")
            for i, it in enumerate(items):
                self.trigger(it, f"{path}.items[{i}]")
            return
        if len(t) != 1:
            return self.err(path, f"atom must have exactly one key, got {sorted(t)}")
        kind, body = next(iter(t.items()))
        if kind == "telemetry":
            allowed = {"device_id", "name", "op", "value", "interval_ms"}
            extra = set(body) - allowed
            if extra:
                self.err(path, f"unknown telemetry trigger keys {sorted(extra)} (schema uses 'name', not 'telemetry')")
            for k in ("device_id", "name", "op", "value"):
                if k not in body:
                    self.err(path, f"telemetry trigger missing {k!r}")
            if body.get("op") not in OPS:
                self.err(path, f"bad op {body.get('op')!r}")
        elif kind == "event":
            if not {"device_id", "name"} <= set(body):
                self.err(path, "event trigger needs device_id and name")
        elif kind == "input":
            if not isinstance(body.get("patterns"), list):
                self.err(path, "input trigger needs patterns list")
        elif kind == "time":
            if not ("after_ms" in body or "at" in body):
                self.err(path, "time trigger needs after_ms or at")
        else:
            self.err(path, f"unknown trigger kind {kind!r}")

    def condition(self, c, path):
        if not isinstance(c, dict) or len(c) != 1:
            return self.err(path, "condition must be an object with one key")
        kind, body = next(iter(c.items()))
        if kind == "telemetry":
            for k in ("device_id", "telemetry", "op", "value"):
                if k not in body:
                    self.err(path, f"condition telemetry missing {k!r}")
            if body.get("op") not in OPS:
                self.err(path, f"bad op {body.get('op')!r}")
        elif kind in ("all", "any"):
            for i, x in enumerate(body):
                self.condition(x, f"{path}.{kind}[{i}]")
        elif kind == "not":
            self.condition(body, f"{path}.not")
        else:
            self.err(path, f"unknown condition kind {kind!r}")

    def steps(self, steps, path):
        if not isinstance(steps, list):
            return self.err(path, "steps must be a list")
        for i, s in enumerate(steps):
            p = f"{path}[{i}]"
            if not isinstance(s, dict):
                self.err(p, "every step must be an object")
            elif "invoke" in s:
                self.invoke(s["invoke"], p)
            elif "wait" in s:
                if not self.num(s["wait"]):
                    self.err(p, "wait must be a number")
            elif "wait_until" in s:
                pass
            elif "if" in s:
                self.condition(s["if"], p + ".if")
                self.steps(s.get("then", []), p + ".then")
                self.steps(s.get("else", []), p + ".else")
            elif "if_time" in s:
                self.steps(s.get("then", []), p + ".then")
                self.steps(s.get("else", []), p + ".else")
            elif "watch" in s:
                for j, w in enumerate(s["watch"]):
                    self.trigger(w.get("when"), f"{p}.watch[{j}].when")
                    self.steps(w.get("then", []), f"{p}.watch[{j}].then")
            else:
                self.err(p, f"unknown step {sorted(s)}")

    def invoke(self, text, path):
        m = INVOKE_RE.match(text) if isinstance(text, str) else None
        if not m:
            return self.err(path, f"invoke {text!r} is not <device_id>.<adapter>.<interface>[:args]")
        dev, adapter, iface, args = m.groups()
        if adapter not in {"usb_serial", "ble", "wifi", "mqtt"}:
            self.err(path, f"adapter {adapter!r} is not one list_adapters returned")
        rb = self.rulebooks.get(dev) or os.path.join(ROOT, "rulebooks", f"{dev}-rulebook.csv")
        if not os.path.exists(rb):
            return self.notes.append(f"{path}: no local rulebook for {dev}, capability not checked")
        with open(rb, newline="") as f:
            row = next(csv.DictReader(f))
        caps = {c["name"]: c for c in json.loads(row["capabilities"])}
        cons = [c for c in json.loads(row["constraints"]) if c["capability"] == iface]
        if iface not in caps:
            return self.err(path, f"{dev} rulebook has no capability {iface!r}")
        if caps[iface].get("kind") != "action":
            self.err(path, f"{iface} is not an action")
        values = [int(v) for v in args.split(",")] if args else []
        if len(values) != len(caps[iface].get("params", [])):
            self.err(path, f"{iface} takes {len(caps[iface].get('params', []))} params, got {len(values)}")
        for c in cons:
            if c["type"] == "magnitude":
                cap = c["scale_max"] * c["max_pct"] / 100
                if any(v > cap for v in values):
                    self.err(path, f"value over {c['max_pct']}% magnitude cap ({cap})")
                else:
                    self.notes.append(f"{path}: {text} within {c['max_pct']}% cap (max {cap:g})")
            elif c["type"] == "range" and values:
                # A named param limits only that param's value; "*" limits all.
                names = [p.get("name") for p in caps[iface].get("params", [])]
                checked = values
                if c.get("param") in names and len(values) == len(names):
                    checked = [values[names.index(c["param"])]]
                if any(not (c["min"] <= v <= c["max"]) for v in checked):
                    self.err(path, f"{c.get('param')} outside range {c['min']}..{c['max']}")
        if caps[iface].get("safe_state"):
            self.notes.append(f"{path}: {iface} is the safe state of {dev}")

    def rule(self, r):
        extra = set(r) - self.rule_keys
        if extra:
            self.err("rule", f"unknown keys {sorted(extra)}")
        if "when" not in r:
            self.err("rule", "missing when")
        else:
            self.trigger(r["when"], "when")
        if "stop_when" in r:
            self.trigger(r["stop_when"], "stop_when")
        ex = r.get("execution")
        if not isinstance(ex, dict):
            return self.err("execution", "missing")
        extra = set(ex) - self.exec_keys
        if extra:
            self.err("execution", f"unknown keys {sorted(extra)}")
        if ex.get("mode") not in {"once", "loop"}:
            self.err("execution.mode", "must be once or loop")
        oc = ex.get("on_conflict")
        if oc is not None and not (oc in {"skip", "retry", "queue"} or isinstance(oc, dict)):
            self.err("execution.on_conflict", f"bad value {oc!r}")
        self.steps(ex.get("on_start", []), "execution.on_start")
        self.steps(ex.get("on_stop", []), "execution.on_stop")
        if ex.get("mode") == "loop" and not any(
            isinstance(s, dict) and ({"wait", "wait_until", "watch"} & set(s)) for s in ex.get("on_start", [])
        ):
            self.err("execution", "loop mode requires a wait, wait_until or watch in on_start")
        if "description" in r and not isinstance(r["description"], str):
            self.err("description", "must be a string")
        if "enabled" in r and not isinstance(r["enabled"], bool):
            self.err("enabled", "must be a boolean")


def main(argv):
    rulebooks = {}
    argv = list(argv)
    while argv and argv[0] == "--rulebook":
        if len(argv) < 2:
            print(__doc__, file=sys.stderr)
            return 2
        with open(argv[1], newline="") as f:
            rulebooks[next(csv.DictReader(f))["device_id"]] = argv[1]
        argv = argv[2:]
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    schema_path = argv[1] if len(argv) > 1 else os.path.join(ROOT, "station", "rule-schema.json")
    with open(schema_path) as f:
        schema = json.load(f)
    schema = schema.get("structuredContent", schema)
    with open(argv[0]) as f:
        rule = json.load(f)
    v = V(schema, rulebooks)
    v.rule(rule)
    for n in v.notes:
        print("note:", n)
    for e in v.errors:
        print("ERROR:", e)
    print("VALID" if not v.errors else f"INVALID ({len(v.errors)} errors)")
    return 0 if not v.errors else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
