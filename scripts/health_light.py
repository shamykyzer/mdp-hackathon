#!/usr/bin/env python3
"""Show MDP and Claude Code health on the crew light."""

import argparse
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import signal
import sys
import time
import unittest

STATION = Path(__file__).resolve().parents[1] / "station"
UNO = "team2_uno"
LIGHT = "team2_light"
LIGHT_ADDRESS = os.environ.get("LIGHT_BLE_ADDRESS", "80:B5:4E:E8:B1:41")
RECONNECT_EVERY = 30  # seconds, at most one Bluetooth reconnect per this long
RGB = {"green": "0,100,0", "yellow": "100,100,0", "red": "100,0,0"}
REFRESH = 60


def classify(station_ok, uno_ok, light_ok, ai_failed, parking_active):
    if not station_ok:
        return "station_down"
    if not light_ok:
        return "light_down"
    if parking_active:
        return "parked"
    if not uno_ok:
        return "red"
    return "yellow" if ai_failed else "green"


def ai_recently_failed(lines, now, window=180):
    latest = None
    for line in lines:
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(record, dict) and (
            record.get("total_cost_usd") is not None or record.get("method") == "AI"
        ):
            latest = record
    if latest is None:
        return False
    try:
        timestamp = datetime.fromisoformat(latest["time"])
        age = (now - timestamp).total_seconds()
    except (KeyError, TypeError, ValueError):
        return False

    code = latest.get("exit_code")
    answer = latest.get("answer")
    failed_answer = isinstance(answer, str) and (
        answer == "Something went wrong on zuko."
        or "not available to me" in answer.lower()
        or "could not send" in answer.lower()
    )
    return 0 <= age <= window and ((type(code) is int and code != 0) or failed_answer)


def parking_active():
    # A short hold (written by the Siri bridge during a rick roll) also owns the light.
    try:
        if float((STATION / "light-hold").read_text(encoding="utf-8").strip()) > time.time():
            return True
    except (OSError, ValueError):
        pass
    for name in ("parking", "aiparking"):
        try:
            with (STATION / f"menu-{name}.pid").open(encoding="utf-8") as pid_file:
                pid = int(pid_file.readline())
        except (OSError, ValueError):
            continue
        if pid <= 0:
            continue
        try:
            os.kill(pid, 0)
        except PermissionError:
            return True
        except (OSError, OverflowError):
            continue
        return True
    return False


def connected_devices(payload):
    connected = set()
    pending = [payload]
    while pending:
        entry = pending.pop()
        if isinstance(entry, list):
            pending.extend(entry)
        elif isinstance(entry, dict):
            pending.extend(entry.values())
            flag = entry.get("connected")
            status = entry.get("status")
            if flag is False or (
                "status" in entry
                and (not isinstance(status, str) or status.strip().lower() != "connected")
            ):
                continue
            for key in ("device_id", "id"):
                device = entry.get(key)
                if device in (UNO, LIGHT):
                    connected.add(device)
    return connected


def call(mdp, tool, args):
    payload = mdp.result_payload(mdp.call(tool, args))
    if isinstance(payload, dict) and "content" in payload:
        payload = mdp.result_payload(payload)
    if isinstance(payload, dict) and (payload.get("isError") or payload.get("error")):
        raise RuntimeError(payload.get("error") or "tool returned isError")
    return payload


def delivery_failed(mdp, correlation_id, wait=1.0):
    """True when the audit trail of this command holds an action.failed record."""
    if not correlation_id:
        return False
    time.sleep(wait)
    try:
        trail = call(mdp, "get_audit_trail", {"correlation_id": correlation_id})
    except Exception:
        return False
    return trail_failed(trail)


def trail_failed(trail):
    records = trail.get("records") if isinstance(trail, dict) else None
    return any(isinstance(r, dict) and r.get("event") == "action.failed" for r in records or [])


def reconnect_light(mdp):
    try:
        try:
            call(mdp, "disconnect_device", {"device_id": LIGHT})
        except Exception:
            pass
        time.sleep(2)
        call(mdp, "connect_device", {"adapter": "ble", "address": LIGHT_ADDRESS})
        return "Reconnected the light over Bluetooth"
    except Exception as exc:
        return f"Reconnecting the light failed: {exc}"


def check_health(mdp):
    try:
        devices = connected_devices(call(mdp, "list_connected_devices", {}))
    except Exception as exc:
        return classify(False, False, False, False, False), str(exc)

    light_ok = LIGHT in devices
    parked = light_ok and parking_active()
    uno_ok = UNO in devices
    reason = f"{UNO} not connected"
    if uno_ok and light_ok and not parked:
        try:
            result = call(mdp, "pull_telemetry", {"device_id": UNO, "telemetry": "distance_cm"})
            if type(result.get("value")) not in (int, float):
                raise ValueError("missing numeric value")
        except Exception as exc:
            uno_ok = False
            reason = f"{UNO} distance_cm failed: {exc}"

    ai_failed = False
    if uno_ok and light_ok and not parked:
        now = datetime.now().astimezone()
        try:
            with (STATION / f"siri-{now:%Y%m%d}.jsonl").open(
                encoding="utf-8", errors="replace"
            ) as log:
                ai_failed = ai_recently_failed(log, now)
        except OSError:
            pass

    # The parking controller may have started while telemetry was in flight.
    if light_ok and not parked:
        parked = parking_active()
    state = classify(True, uno_ok, light_ok, ai_failed, parked)
    reasons = {
        "light_down": f"{LIGHT} not connected",
        "parked": "parking run owns the light",
        "red": reason,
        "yellow": "Claude Code recently failed",
        "green": "both devices connected and distance_cm available",
    }
    return state, reasons[state]


def log_state(state, reason):
    now = datetime.now().astimezone()
    reason = " ".join(reason.splitlines())
    print(f"{now:%H:%M:%S} {state}: {reason}", flush=True)
    try:
        with (STATION / f"health-light-{now:%Y%m%d}.jsonl").open(
            "a", encoding="utf-8"
        ) as log:
            log.write(json.dumps({"time": now.isoformat(), "state": state, "reason": reason}) + "\n")
    except OSError as exc:
        print(f"health light log write failed: {exc}", file=sys.stderr, flush=True)


def watch(mdp, interval, once):
    last_sent = last_logged = None
    sent_at = logged_at = float("-inf")
    reconnected_at = float("-inf")
    resend = False
    while True:
        started = time.monotonic()
        try:
            state, reason = check_health(mdp)
        except Exception as exc:
            state, reason = "station_down", str(exc)

        if state == "parked":
            resend = True
        send_error = False
        if state in RGB and (
            state != last_sent or resend or time.monotonic() - sent_at >= REFRESH
        ):
            try:
                invocation = f"{LIGHT}.ble.set_indicator_color:{RGB[state]}"
                result = call(mdp, "invoke_direct", {"invocation": invocation})
                status = result.get("status") if isinstance(result, dict) else None
                if status != "sent":
                    raise RuntimeError(f"status {status!r}")
                # "sent" only means MDP accepted it. Check the audit trail for a failed delivery
                # (for example a dropped Bluetooth link) and repair the link if so.
                if delivery_failed(mdp, result.get("correlation_id")):
                    repaired = ""
                    if time.monotonic() - reconnected_at >= RECONNECT_EVERY:
                        reconnected_at = time.monotonic()
                        repaired = ". " + reconnect_light(mdp)
                    raise RuntimeError("the light did not receive it" + repaired)
            except Exception as exc:
                reason += f". Colour send failed: {exc}"
                send_error = True
            else:
                last_sent = state
                sent_at = time.monotonic()
                resend = False

        if send_error or state != last_logged or time.monotonic() - logged_at >= REFRESH:
            log_state(state, reason)
            last_logged = state
            logged_at = time.monotonic()
        if once:
            return
        time.sleep(max(0, interval - (time.monotonic() - started)))


class HealthTests(unittest.TestCase):
    def test_trail_failed(self):
        self.assertTrue(trail_failed({"records": [{"event": "actuation.dispatched"}, {"event": "action.failed"}]}))
        self.assertFalse(trail_failed({"records": [{"event": "actuation.dispatched"}, {"event": "action.succeeded"}]}))
        self.assertFalse(trail_failed({}))
        self.assertFalse(trail_failed(None))

    def test_classify(self):
        for args, expected in (
            ((False, False, False, True, True), "station_down"),
            ((True, False, False, True, True), "light_down"),
            ((True, False, True, True, True), "parked"),
            ((True, False, True, True, False), "red"),
            ((True, True, True, True, False), "yellow"),
            ((True, True, True, False, False), "green"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(classify(*args), expected)

    def test_ai_recently_failed(self):
        now = datetime.fromisoformat("2026-11-29T12:00:00+00:00")
        failure = {"time": now.isoformat(), "method": "AI", "exit_code": 1}
        success = {"time": now.isoformat(), "method": "POST", "total_cost_usd": 0, "exit_code": 0}
        old = dict(failure, time=(now - timedelta(seconds=181)).isoformat())
        self.assertTrue(ai_recently_failed([json.dumps(failure)], now))
        self.assertFalse(ai_recently_failed([json.dumps(old)], now))
        self.assertFalse(ai_recently_failed(map(json.dumps, [failure, success]), now))
        self.assertFalse(ai_recently_failed(["not json", "null", "{}"], now))
        self.assertTrue(ai_recently_failed([json.dumps(failure), "{partial"], now))
        for answer in ("Something went wrong on zuko.", "MDP is not available to me", "I could not send"):
            with self.subTest(answer=answer):
                record = dict(success, answer=answer)
                self.assertTrue(ai_recently_failed([json.dumps(record)], now))


def stop(signum, frame):
    raise SystemExit(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        result = unittest.main(argv=[sys.argv[0]], exit=False).result
        return 0 if result.wasSuccessful() else 1
    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be a positive finite number")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    os.environ.setdefault("MDP_TIMEOUT", "6")
    import mdp

    watch(mdp, args.interval, args.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
