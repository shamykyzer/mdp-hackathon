#!/usr/bin/env python3
"""Generate team-specific sketches from firmware/templates/ and config.env.

Usage: gen_firmware.py <lamp|fan|light|alarm|uno|uno_display|all> [more targets ...]

Reads config.env (shell-style KEY=value, optional single or double quotes)
for TEAM, LED_PIN, WIFI_SSID, WIFI_PASSWORD and writes
firmware/build-src/<target>/<sketch>/<sketch>.ino (Arduino needs the folder
name to equal the sketch name). Only the lines the organisers' guide says
to change are touched:
  lamp, fan:    DEVICE_ID (team<TEAM>_<target>), WIFI_SSID, WIFI_PASSWORD,
                LED_PIN  (Wi-Fi sketch)
  light, alarm: DEVICE_ID (team<TEAM>_<target>), LED_PIN  (Bluetooth sketch)
  uno:          DEVICE_ID (team<TEAM>_uno)  (UNO sketch)
  uno_display:  DEVICE_ID (team<TEAM>_uno)  (the team's own sketch,
                firmware/team2_uno_display/, pins already set in it; the
                same device as uno, so flash one or the other)
LED_PIN_<TARGET> (e.g. LED_PIN_FAN=48) overrides LED_PIN for one board,
since boards may be v1.0 (48) or v1.1 (38).
Each target line must match exactly once in the template, or this exits
with an error. firmware/build-src/ is git-ignored: it holds the Wi-Fi password.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config.env"
TEMPLATES = ROOT / "firmware" / "templates"
BUILD_SRC = ROOT / "firmware" / "build-src"

# target -> (sketch kind, sketch name)
TARGETS = {
    "lamp": ("wifi", "mdp_starter_wifi"),
    "fan": ("wifi", "mdp_starter_wifi"),
    "light": ("ble", "mdp_starter_ble"),
    "alarm": ("ble", "mdp_starter_ble"),
    "uno": ("uno", "mdp_starter_uno"),
    "uno_display": ("uno_display", "team2_uno_display"),
}
# Team-built sketches live outside templates/: target -> source directory.
SOURCES = {
    "uno_display": ROOT / "firmware" / "team2_uno_display",
}

ID_RE = re.compile(r"^[A-Za-z0-9_]+$")  # guide: letters, digits and _ only


def die(msg: str) -> None:
    sys.exit(f"gen_firmware: ERROR: {msg}")


def parse_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        die(f"{path} not found (copy config.env.example to config.env)")
    env: dict[str, str] = {}
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if not m:
            die(f"{path.name}:{n}: cannot parse line: {raw!r}")
        key, val = m.group(1), m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif val[:1] in "\"'":
            die(f"{path.name}:{n}: unterminated quote for {key}")
        env[key] = val
    return env


def c_string(value: str) -> str:
    if any(ord(ch) < 0x20 for ch in value):
        die("config value contains a control character")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def replace_once(text: str, pattern: str, new_line: str, what: str,
                 where: str) -> str:
    rx = re.compile(pattern, re.MULTILINE)
    hits = rx.findall(text)
    if len(hits) != 1:
        die(f"{where}: target line for {what} matched {len(hits)} times, "
            f"expected exactly 1 (pattern {pattern!r})")
    return rx.sub(lambda _m: new_line, text, count=1)


def need(env: dict[str, str], key: str) -> str:
    if key not in env or env[key] == "":
        die(f"config.env is missing {key}")
    return env[key]


def led_pin(env: dict[str, str], target: str) -> str:
    override = f"LED_PIN_{target.upper()}"
    if env.get(override, "") != "":
        key, led = override, env[override]
    else:
        key, led = "LED_PIN", need(env, "LED_PIN")
    if not led.isdigit():
        die(f"{key} must be a number (38 on board v1.1, 48 on v1.0), "
            f"got {led!r}")
    return led


def generate(target: str, env: dict[str, str]) -> Path:
    kind, sketch = TARGETS[target]
    where = f"{target} ({sketch})"
    src = SOURCES.get(target, TEMPLATES / sketch) / f"{sketch}.ino"
    if not src.is_file():
        die(f"template {src} not found (run scripts/extract_templates.py)")
    text = src.read_text(encoding="utf-8")

    team = need(env, "TEAM")
    # uno_display is a different sketch for the same UNO, so it keeps
    # the uno device id (and the team<TEAM>_uno rulebook).
    device_id = f"team{team}_{'uno' if kind == 'uno_display' else target}"
    if not ID_RE.match(device_id):
        die(f"DEVICE_ID {device_id!r} must be letters, digits and _ only")

    led = None
    if kind == "uno":
        text = replace_once(
            text, r'^static const char DEVICE_ID\[\] = "[^"\n]*";$',
            f'static const char DEVICE_ID[] = "{device_id}";', "DEVICE_ID",
            where)
        # The UNO sketch's CHANGE THESE block says the pins may be changed
        # to match the wiring. UNO_<NAME>_PIN in config.env overrides one.
        for name in ("LED", "BUZZER", "SERVO", "BUTTON", "TRIG", "ECHO"):
            pin = env.get(f"UNO_{name}_PIN")
            if pin is None:
                continue
            if not re.fullmatch(r"[0-9]+|A[0-5]", pin):
                die(f"UNO_{name}_PIN must be a pin number or A0 to A5")
            text = replace_once(
                text, rf"^const int {name}_PIN = [0-9A]+;$",
                f"const int {name}_PIN = {pin};", f"{name}_PIN", where)
    elif kind == "uno_display":
        # Pins are fixed in the team's sketch; only DEVICE_ID is set here.
        text = replace_once(
            text, r'^static const char DEVICE_ID\[\] = "[^"\n]*";$',
            f'static const char DEVICE_ID[] = "{device_id}";', "DEVICE_ID",
            where)
    else:
        text = replace_once(
            text, r'^static const char\* DEVICE_ID = "[^"\n]*";$',
            f'static const char* DEVICE_ID = "{device_id}";', "DEVICE_ID",
            where)
        led = led_pin(env, target)
        text = replace_once(text, r"^#define LED_PIN [0-9]+$",
                            f"#define LED_PIN {led}", "LED_PIN", where)

    if kind == "wifi":
        ssid = need(env, "WIFI_SSID")
        pw = need(env, "WIFI_PASSWORD")
        text = replace_once(
            text, r'^static const char\* WIFI_SSID = "[^"\n]*";$',
            f"static const char* WIFI_SSID = {c_string(ssid)};", "WIFI_SSID",
            where)
        text = replace_once(
            text, r'^static const char\* WIFI_PASSWORD = "[^"\n]*";$',
            f"static const char* WIFI_PASSWORD = {c_string(pw)};",
            "WIFI_PASSWORD", where)

    dest = BUILD_SRC / target / sketch / f"{sketch}.ino"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    dest.chmod(0o600)  # may hold the Wi-Fi password
    extra = f", LED_PIN={led}" if led is not None else ""
    print(f"gen_firmware: wrote {dest.relative_to(ROOT)} "
          f"(DEVICE_ID={device_id}{extra})")
    return dest


def main(argv: list[str]) -> None:
    if not argv:
        die(f"name a target: {', '.join(TARGETS)} or all")
    targets: list[str] = []
    for t in argv:
        if t == "all":
            targets.extend(TARGETS)
        elif t in TARGETS:
            targets.append(t)
        else:
            die(f"unknown target {t!r}; use one of: "
                f"{', '.join(TARGETS)}, all")
    env = parse_env(CONFIG)
    for t in dict.fromkeys(targets):
        generate(t, env)


if __name__ == "__main__":
    main(sys.argv[1:])
