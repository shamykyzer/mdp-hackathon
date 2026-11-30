#!/usr/bin/env python3
"""Run the Claude Code parking sensor and return both lights to their safe state."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
# The small fast model: a parking sensor needs quick turns more than deep thought.
MODEL = os.environ.get("AI_PARKING_MODEL", "haiku")

SYSTEM = (
    "You control devices only through the mdp tools. Never try to get around a refusal, "
    "a limit or an approval hold. Do not send servo_set."
)


def build_prompt(seconds):
    readings = max(10, int(seconds * 0.9))
    return (
        f"Act as the parking sensor for the machine for about {seconds} seconds. "
        "Loop: call pull_telemetry with device_id team2_uno and telemetry distance_cm, then decide, "
        "then read again at once. Do not write any text between readings: only tool calls. "
        "Bands for a reading d in cm: under 10 is danger; 10 to 19 is red; 20 to 34 is near yellow; "
        "35 to 49 is far yellow; 50 or more is green. A reading of 0 means no echo: ignore a single 0 "
        "and keep the current band (the sensor glitches); only after three 0 readings in a row is the "
        "band no echo. "
        "Only when the band changes, send the commands for the new band, ALL IN THE SAME TURN as "
        "parallel invoke_direct tool calls: "
        "team2_uno.usb_serial.alert:<level> (4 danger, 3 red, 2 near yellow, 1 far yellow, 0 green), "
        "team2_uno.usb_serial.set_color:<r,g,b> (1,0,0 for danger and red; 1,1,0 for both yellows; "
        "0,1,0 for green), team2_uno.usb_serial.show_digit:<tens of d, at most 9>, and "
        "team2_light.ble.set_indicator_color:<100,0,0 for danger and red; 100,100,0 for yellows; "
        "0,100,0 for green>. When the band becomes no echo send team2_uno.usb_serial.led_off and "
        "team2_light.ble.set_indicator_off instead. If the band is unchanged but the tens digit of d "
        "changed, send only show_digit. If MDP refuses a command, do not retry it in that round. "
        f"Take about {readings} readings, then finish by sending team2_uno.usb_serial.led_off and "
        "team2_light.ble.set_indicator_off, and answer with one sentence saying how many readings "
        "you took and the closest distance seen."
    )


def result_details(payload):
    """Extract fields from an MCP result or Claude's text-wrapped tool result."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return ""
    if isinstance(payload, list):
        return " ".join(filter(None, (result_details(item) for item in payload)))
    if not isinstance(payload, dict):
        return ""
    if isinstance(payload.get("structuredContent"), dict):
        payload = payload["structuredContent"]
    details = " ".join(
        f"{key}={payload[key]}" for key in ("status", "value", "error") if key in payload
    )
    return details or result_details(payload.get("content", payload.get("text")))


def summarize_line(line):
    """Return human-readable summaries for recognized blocks in one stream event."""
    try:
        event = json.loads(line)
    except ValueError:
        return []
    if not isinstance(event, dict):
        return []
    if event.get("type") == "result" and isinstance(event.get("result"), str):
        return [f"Result: {' '.join(event['result'].split())}"]
    message = event.get("message")
    blocks = message.get("content") if isinstance(message, dict) else None
    if not isinstance(blocks, list):
        return []
    summaries = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use" and isinstance(block.get("name"), str):
            args = block.get("input")
            detail = ""
            if isinstance(args, dict):
                detail = args.get("invocation") or " ".join(
                    str(args[key]) for key in ("device_id", "telemetry") if key in args
                )
            summaries.append(f"{block['name']} {detail}".rstrip())
        elif block.get("type") == "tool_result":
            detail = result_details(block.get("content"))
            if detail or block.get("is_error"):
                summaries.append(f"Tool result: {detail or 'error'}")
    return [" ".join(summary.split()) for summary in summaries]


def safe_state():
    for invocation in ("team2_uno.usb_serial.led_off", "team2_light.ble.set_indicator_off"):
        try:
            import mdp

            result = mdp.call("invoke_direct", {"invocation": invocation})
            print(f"{invocation}: {result_details(result) or 'status unavailable'}", flush=True)
        except Exception as exc:
            print(f"{invocation}: error={exc}", flush=True)


def stop_group(child):
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        child.poll()
        try:
            os.killpg(child.pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def read_stream(child, log, deadline, interrupted):
    def record(line):
        log.write(line)
        log.flush()
        for summary in summarize_line(line.decode("utf-8", errors="replace")):
            print(time.strftime("%H:%M:%S"), summary, flush=True)

    pending = b""
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while not interrupted() and time.monotonic() < deadline:
            if not selector.get_map():
                if child.poll() is not None:
                    return child.returncode
                time.sleep(0.05)
                continue
            if not selector.select(min(0.1, max(0, deadline - time.monotonic()))):
                continue
            chunk = os.read(child.stdout.fileno(), 65536)
            if not chunk:
                selector.unregister(child.stdout)
                if pending:
                    record(pending)
                    pending = b""
                continue
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                record(line + b"\n")
        if pending:
            record(pending)
    return None


def run_parking(seconds):
    received_signal = None

    def request_stop(signum, _frame):
        nonlocal received_signal
        received_signal = signum

    try:
        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
        config = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
        mdp_config = config["mcpServers"]["mdp"]
        if not isinstance(mdp_config, dict):
            raise ValueError("Invalid mcpServers.mdp configuration")

        with tempfile.TemporaryDirectory(dir=os.environ.get("XDG_RUNTIME_DIR") or None) as runtime:
            path = Path(runtime) / "mdp.json"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as mcp_file:
                json.dump({"mcpServers": {"mdp": mdp_config}}, mcp_file)

            if received_signal:
                return 128 + received_signal
            log_path = ROOT / "station" / f"ai-parking-{datetime.now():%Y%m%dT%H%M%S}.jsonl"
            with log_path.open("ab") as log:
                child = subprocess.Popen(
                    [
                        "claude", "-p", build_prompt(seconds), "--model", MODEL,
                        "--mcp-config", str(path),
                        "--strict-mcp-config", "--tools", "",
                        "--allowedTools", "mcp__mdp__*", "--permission-mode", "dontAsk",
                        "--output-format", "stream-json", "--verbose", "--no-session-persistence",
                        "--max-budget-usd", "1.50", "--setting-sources", "",
                        "--append-system-prompt", SYSTEM,
                    ],
                    cwd=ROOT, start_new_session=True, stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                )
                try:
                    code = read_stream(child, log, time.monotonic() + seconds + 45,
                                       lambda: received_signal)
                finally:
                    try:
                        stop_group(child)
                    finally:
                        child.stdout.close()
                        child.wait()
            if received_signal:
                return 128 + received_signal
            if code is None:
                print("AI parking timed out.", flush=True)
                return 124
            return code if code >= 0 else 128 - code
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"AI parking error: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        safe_state()


def self_test():
    import unittest

    class ParkingTest(unittest.TestCase):
        def test_prompt(self):
            prompt = build_prompt(17)
            self.assertIn("about 17 seconds", prompt)
            self.assertIn("pull_telemetry with device_id team2_uno and telemetry distance_cm", prompt)
            self.assertIn("team2_light.ble.set_indicator_off", prompt)

        def test_stream_summaries(self):
            call = {"type": "tool_use", "name": "mcp__mdp__pull_telemetry",
                    "input": {"device_id": "team2_uno", "telemetry": "distance_cm"}}
            result = {"type": "tool_result", "content": [
                {"type": "text", "text": '{"status":"ok","value":42}'},
            ]}
            self.assertEqual(summarize_line(json.dumps({"message": {"content": [call, result]}})),
                             ["mcp__mdp__pull_telemetry team2_uno distance_cm",
                              "Tool result: status=ok value=42"])
            self.assertEqual(summarize_line('{"type":"result","result":"I took 25 readings."}'),
                             ["Result: I took 25 readings."])
            self.assertEqual(summarize_line('{"type":"system"}'), [])
            self.assertEqual(summarize_line("invalid JSON"), [])

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ParkingTest)
    return 0 if unittest.TextTestRunner().run(suite).wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("seconds", type=int, nargs="?", default=60)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--print-prompt", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")
    if args.print_prompt:
        print(build_prompt(args.seconds))
        return 0
    if args.self_test:
        return self_test()
    return run_parking(args.seconds)


if __name__ == "__main__":
    sys.exit(main())
