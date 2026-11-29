"""Sentinel: autonomous vision-to-MDP simulation prototype (no physical actuation).
Run: python sentinel.py --mode local | --mode mdp | --self-test
Uses OpenCV 4.x, MediaPipe 0.10.21 and MCP SDK v1 in MDP mode.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path

MDP_URL = "https://mdp-station-2.tail1f333f.ts.net:8443/mcp"
HOLD = 2.0
STOP_HOLD = 1.0
NEUTRAL = 1.0
MAX_FRAME_GAP = 1.25

# Proposed mappings from Shamy's documented device IDs and capabilities.
# All requests use simulate_invocation only; never invoke_direct.
COMMANDS = {
    "DOOR_REQUEST": ("team2_uno.usb_serial.servo_set:90",),
    "LIGHT_ON": ("team2_lamp.wifi.set_indicator_color:100,100,100",),
    "LIGHT_OFF": ("team2_lamp.wifi.set_indicator_off",),
    "FAN_ON": ("team2_fan.wifi.set_indicator_color:0,100,0",),
    "FAN_OFF": ("team2_fan.wifi.set_indicator_off",),
    "STOP_REQUEST": ("team2_lamp.wifi.set_indicator_off",
                     "team2_fan.wifi.set_indicator_off"),
}
COOLDOWNS = {"team2_uno": 2.0, "team2_lamp": 2.0, "team2_fan": 3.0}


@dataclass(frozen=True)
class Observation:
    faces: int = 0
    left_up: bool = False
    right_up: bool = False
    pose_known: bool = False
    shapes: tuple[str, ...] = ()
    open_near_raised: bool = False


def choose_gesture(o: Observation) -> str:
    """Arbitration: stop > deliberate finger gestures > raised open hand."""
    if o.pose_known and o.left_up and o.right_up:
        return "STOP_REQUEST"
    if len(o.shapes) > 1:
        return "AMBIGUOUS"
    if len(o.shapes) == 1:
        if o.shapes[0] == "THUMB_UP":
            return "FAN_ON"
        if o.shapes[0] == "FIST":
            return "FAN_OFF"
    if o.pose_known and (o.left_up or o.right_up):
        if o.open_near_raised:
            return "LIGHT_ON" if o.right_up else "LIGHT_OFF"
        return "AMBIGUOUS"
    if "UNCERTAIN" in o.shapes:
        return "AMBIGUOUS"
    return "NONE"


class DecisionAgent:
    """Temporal confirmation, one event per held gesture, and latched stop."""
    def __init__(self):
        self.stopped = False
        self.last_gesture = None
        self.face_latched = False
        self.reset_timing()

    def reset_timing(self):
        # Keep latches across frame stalls: a stall is not a neutral gesture.
        self.candidate = None
        self.since = None
        self.face_since = None
        self.absent_since = None
        self.neutral_since = None
        self.last_frame = None
        self.display = "Waiting for observation"

    def manual_reset(self):
        self.stopped = False
        # A held stop becomes eligible again after fresh confirmation.
        self.last_gesture = None
        self.face_latched = True  # require face to leave before another door request
        self.reset_timing()

    def step(self, o: Observation, now: float):
        if self.last_frame is not None and now - self.last_frame > MAX_FRAME_GAP:
            self.reset_timing()
        self.last_frame = now
        if self.stopped:
            self.display = "STOP LATCHED - R to reset simulation"
            return None

        if o.faces == 0:
            if self.absent_since is None:
                self.absent_since = now
            if now - self.absent_since >= NEUTRAL:
                self.face_latched = False
        else:
            self.absent_since = None

        gesture = choose_gesture(o)
        if gesture != self.candidate:
            self.candidate, self.since = gesture, now
        held = now - self.since

        if gesture == "NONE":
            if self.neutral_since is None:
                self.neutral_since = now
            if now - self.neutral_since >= NEUTRAL:
                self.last_gesture = None
        else:
            self.neutral_since = None

        if gesture not in ("NONE", "AMBIGUOUS"):
            self.face_since = None
            target = STOP_HOLD if gesture == "STOP_REQUEST" else HOLD
            self.display = f"{gesture}: {min(held, target):.1f}/{target:.1f}s"
            if held >= target and gesture != self.last_gesture:
                self.last_gesture = gesture
                if gesture == "STOP_REQUEST":
                    self.stopped = True
                return gesture
            return None

        if gesture == "AMBIGUOUS":
            self.face_since = None
            self.display = "Uncertain/conflicting gesture - no request"
            return None

        if o.faces == 1 and not self.face_latched:
            if self.face_since is None:
                self.face_since = now
            held_face = now - self.face_since
            self.display = f"Face detected - confirming {min(held_face, HOLD):.1f}/{HOLD:.1f}s"
            if held_face >= HOLD:
                self.face_latched = True
                return "DOOR_REQUEST"
        else:
            self.face_since = None
            self.display = "Face detected - ready for hand gestures" if o.faces == 1 else "Waiting for one face or hand gesture"
        return None


class SafetyAgent:
    """Fixed allowlist and per-device cooldown. Does not replace MDP."""
    def __init__(self):
        self.last_request = {}

    def review(self, event: str, now: float):
        approved, skipped = [], []
        for cmd in COMMANDS.get(event, ()):
            device = cmd.split(".", 1)[0]
            previous = self.last_request.get(device, float("-inf"))
            if event != "STOP_REQUEST" and now - previous < COOLDOWNS[device]:
                skipped.append(cmd)
                continue
            self.last_request[device] = now
            approved.append(cmd)
        return approved, skipped


class AuditAgent:
    """Local evidence only; never stores images or credentials."""
    def __init__(self, path: Path):
        self.path = path

    def log(self, **data):
        row = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), **data}
        print(json.dumps(row, ensure_ascii=True), flush=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=True) + "\n")


class MDPAgent:
    """The only execution interface is server simulation; no live-mode switch."""
    def __init__(self, session=None):
        self.session = session

    async def simulate(self, command: str):
        if not any(command in commands for commands in COMMANDS.values()):
            return {"status": "local_refusal", "error": "not_allowlisted", "sent": False}
        if self.session is None:
            return {"status": "local_preview", "would": "unknown", "sent": False}
        result = await self.session.call_tool("simulate_invocation", arguments={"invocation": command})
        data = result.structuredContent
        if not isinstance(data, dict):
            try:
                data = json.loads(result.content[0].text)
            except (AttributeError, IndexError, TypeError, ValueError):
                data = {}
        if not isinstance(data, dict):
            data = {}
        # Only record response fields relevant to the test (no full raw payload).
        fields = ("status", "would", "sent", "error", "device_id", "correlation_id")
        return {**{k: data[k] for k in fields if k in data}, "isError": bool(result.isError)}


def distance(a, b):
    return math.hypot(a.x - b.x, a.y - b.y)


def hand_shape(lm):
    """Geometry from the working finger test; thresholds remain heuristic."""
    wrist = lm[0]
    size = max(distance(wrist, lm[9]), .001)
    pairs = [(8, 6), (12, 10), (16, 14), (20, 18)]
    folded = all(distance(lm[t], wrist) < distance(lm[p], wrist) * 1.15 for t, p in pairs)
    if folded:
        highest = min(lm[i].y for i in [5, 6, 9, 10, 13, 14, 17, 18])
        extension = (highest - lm[4].y) / size
        straight = distance(lm[4], lm[2]) > size * .45
        if extension > .25 and straight:
            return "THUMB_UP"
        if extension < .08:
            return "FIST"
        return "UNCERTAIN"
    extended = sum(distance(lm[t], wrist) > distance(lm[p], wrist) * 1.15 for t, p in pairs)
    return "OPEN" if extended >= 3 else "UNCERTAIN"


class PerceptionAgent:
    """One camera, three local detectors; no face identity or image uploads."""
    def __init__(self, cv2, mp, pose, hands):
        self.cv2, self.mp, self.pose, self.hands = cv2, mp, pose, hands
        self.detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if self.detector.empty():
            raise RuntimeError("Face cascade unavailable")

    def observe(self, frame):
        cv2, mp = self.cv2, self.mp
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = self.detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb.flags.writeable = False
        pose_result = self.pose.process(rgb)
        hand_result = self.hands.process(rgb)
        known = left = right = False
        raised_wrist = None
        if pose_result.pose_landmarks:
            lm = pose_result.pose_landmarks.landmark
            lw, ls, rw, rs = lm[15], lm[11], lm[16], lm[12]
            known = min(lw.visibility, ls.visibility, rw.visibility, rs.visibility) > .7
            if known:
                left = lw.y < ls.y - .05
                right = rw.y < rs.y - .05
                if left != right:
                    raised_wrist = lw if left else rw
            mp.solutions.drawing_utils.draw_landmarks(frame, pose_result.pose_landmarks, mp.solutions.pose.POSE_CONNECTIONS)
        shapes = []
        open_near = False
        for hand in hand_result.multi_hand_landmarks or []:
            shape = hand_shape(hand.landmark)
            shapes.append(shape)
            if shape == "OPEN" and raised_wrist is not None:
                open_near |= distance(hand.landmark[0], raised_wrist) < .20
            mp.solutions.drawing_utils.draw_landmarks(frame, hand, mp.solutions.hands.HAND_CONNECTIONS)
        for x, y, w, h in faces:
            cv2.rectangle(frame, (x, y), (x+w, y+h), (0, 255, 0), 2)
        return Observation(len(faces), left, right, known, tuple(shapes), open_near)


def visual_feedback(event, response, mode):
    """Display the actual outcome; a dry run never proves physical movement."""
    labels = {"DOOR_REQUEST": "Door opening", "LIGHT_ON": "Lights ON",
              "LIGHT_OFF": "Lights OFF", "FAN_ON": "Fan ON",
              "FAN_OFF": "Fan OFF", "STOP_REQUEST": "Stop request"}
    label = labels.get(event, event)
    if response.get("sent") is True:
        return "Unexpected actuation response - stop", "error"
    if response.get("error") or response.get("isError") or response.get("would") == "cannot":
        reason = response.get("error") or response.get("would") or "tool error"
        return f"{label}: blocked ({reason})", "error"
    if mode == "local" and response.get("status") == "local_preview":
        if event == "DOOR_REQUEST":
            return "FACE DETECTED - DOOR OPEN (LOCAL DEMO)", "ok"
        return f"{label.upper()} (LOCAL DEMO)", "ok"
    if response.get("status") == "simulated" and response.get("sent") is False:
        return f"{label}: MDP dry run ({response.get('would', 'unknown')})", "info"
    return f"{label}: outcome unverified", "info"


async def run_vision(mdp, audit, mode):
    import cv2
    import mediapipe as mp
    decision, safety = DecisionAgent(), SafetyAgent()
    camera = cv2.VideoCapture(0, cv2.CAP_DSHOW)
    if not camera.isOpened():
        camera.release()
        camera = cv2.VideoCapture(0)
    if not camera.isOpened():
        camera.release()
        raise RuntimeError("Camera failed to open; close other camera applications")
    print("\nSENTINEL - SIMULATION ONLY")
    print("Face -> door request | open right/left hand raised -> lights ON/OFF")
    print("Thumbs up/fist -> fan ON/OFF | both hands raised -> stop simulation")
    print("Hold 2 seconds (stop: 1 second). R resets stop; Q exits.")
    latest = "No request yet"
    latest_kind = "info"
    banner_until = 0.0
    try:
        with mp.solutions.pose.Pose(min_detection_confidence=.7, min_tracking_confidence=.7) as pose, \
             mp.solutions.hands.Hands(max_num_hands=2, min_detection_confidence=.7, min_tracking_confidence=.7) as hands:
            perception = PerceptionAgent(cv2, mp, pose, hands)
            while True:
                ok, frame = camera.read()
                if not ok:
                    audit.log(stage="perception", status="camera_unavailable", mode=mode)
                    break
                observation = perception.observe(frame)
                now = time.monotonic()
                event = decision.step(observation, now)
                frame = cv2.flip(frame, 1)
                lines = [f"SENTINEL | {mode.upper()} | NO ACTUATION",
                         f"Faces: {observation.faces} | Hands: {','.join(observation.shapes) or '-'}",
                         decision.display, latest]
                # Readable feedback over the live feed, not a separate dashboard.
                h, w = frame.shape[:2]
                cv2.rectangle(frame, (0, 0), (w, min(h, 119)), (22, 22, 22), -1)
                for i, text in enumerate(lines):
                    scale = .53
                    while scale > .30 and cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0] > w - 24:
                        scale -= .03
                    cv2.putText(frame, text, (12, 24 + i*29), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 255, 255), 1 if scale < .45 else 2)
                if now < banner_until:
                    color = {"ok": (0, 200, 0), "error": (70, 70, 255), "info": (0, 210, 255)}[latest_kind]
                    y = max(120, h - 65)
                    cv2.rectangle(frame, (0, y), (w, h), (22, 22, 22), -1)
                    scale = .72
                    while scale > .30 and cv2.getTextSize(latest, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)[0][0] > w - 24:
                        scale -= .03
                    cv2.putText(frame, latest, (12, y + 25), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2)
                    cv2.putText(frame, "SIMULATION ONLY - NO PHYSICAL MOVEMENT", (12, y + 48), cv2.FONT_HERSHEY_SIMPLEX, .43, (230, 230, 230), 1)
                cv2.imshow("Sentinel - Vision Simulation", frame)
                key = cv2.waitKey(1) & 0xff
                if key == ord('q'):
                    break
                if key == ord('r') and decision.stopped:
                    decision.manual_reset()
                    audit.log(stage="decision", event="MANUAL_RESET", mode=mode)
                    latest = "Stop reset locally"
                    latest_kind = "info"
                    banner_until = time.monotonic() + 4
                    continue
                if event:
                    audit.log(stage="decision", event=event, mode=mode, face_count=observation.faces)
                    commands, skipped = safety.review(event, now)
                    for cmd in skipped:
                        audit.log(stage="safety", status="cooldown", invocation=cmd, mode=mode)
                        latest = f"{event}: cooldown - try again"
                        latest_kind = "info"
                        banner_until = time.monotonic() + 4
                    for cmd in commands:
                        try:
                            response = await mdp.simulate(cmd)
                        except Exception as exc:
                            audit.log(stage="mdp", status="transport_or_client_error", error_type=type(exc).__name__, invocation=cmd, mode=mode)
                            print("MDP call failed. Exiting safely; no live command was requested.")
                            return
                        audit.log(stage="mdp", event=event, invocation=cmd, mode=mode, response=response)
                        latest, latest_kind = visual_feedback(event, response, mode)
                        banner_until = time.monotonic() + 4
                        if response.get("sent") is True:
                            print("Unexpected sent=true response from simulator. Stop and notify MDP desk.")
                            return
                    # A network wait must not count towards a future gesture hold.
                    decision.reset_timing()
                await asyncio.sleep(.001)
    finally:
        camera.release()
        cv2.destroyAllWindows()
        print(f"Session finished. Local log: {audit.path}")


async def run(mode):
    log_dir = Path("sentinel_logs")
    log_dir.mkdir(exist_ok=True)
    path = log_dir / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ") + ".jsonl")
    audit = AuditAgent(path)
    audit.log(stage="session", status="starting", mode=mode)
    if mode == "local":
        await run_vision(MDPAgent(), audit, mode)
        return
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    token = getpass("Enter your personal MDP token: ").strip()
    if not token:
        print("Token required.")
        return
    headers = {"Authorization": "Bearer " + token}
    async with streamablehttp_client(MDP_URL, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("SUCCESS: Connected to real Raspberry Pi MDP")
            result = await session.list_tools()
            if not any(t.name == "simulate_invocation" for t in result.tools):
                print("Simulation tool unavailable; stopping.")
                return
            await run_vision(MDPAgent(session), audit, mode)


def self_test():
    import unittest
    class Tests(unittest.TestCase):
        def test_priority(self):
            self.assertEqual(choose_gesture(Observation(1, True, True, True, ("THUMB_UP",))), "STOP_REQUEST")
            self.assertEqual(choose_gesture(Observation(1, False, True, True, ("THUMB_UP",))), "FAN_ON")
            self.assertEqual(choose_gesture(Observation(1, False, True, True, ("OPEN",), True)), "LIGHT_ON")
            self.assertEqual(choose_gesture(Observation(1, True, False, True, ("OPEN",), True)), "LIGHT_OFF")
            self.assertEqual(choose_gesture(Observation(1, True, False, True, ())), "AMBIGUOUS")
            self.assertEqual(choose_gesture(Observation(shapes=("FIST",))), "FAN_OFF")
            self.assertEqual(choose_gesture(Observation(shapes=("FIST", "THUMB_UP"))), "AMBIGUOUS")
        def test_confirm_and_no_repeat(self):
            a = DecisionAgent(); o = Observation(shapes=("THUMB_UP",))
            self.assertIsNone(a.step(o, 0)); self.assertIsNone(a.step(o, 1))
            self.assertEqual(a.step(o, 2), "FAN_ON"); self.assertIsNone(a.step(o, 3))
            a.reset_timing()
            for t in [4, 5, 6, 7]: self.assertIsNone(a.step(o, t))
            f = Observation(shapes=("FIST",))
            self.assertIsNone(a.step(f, 8)); self.assertIsNone(a.step(f, 9))
            self.assertEqual(a.step(f, 10), "FAN_OFF")
        def test_dropout_no_rearm(self):
            a = DecisionAgent(); o = Observation(shapes=("THUMB_UP",))
            for t in [0, 1, 2]: a.step(o, t)
            a.step(Observation(), 2.2)
            for t in [2.4, 3.4, 4.4]: self.assertIsNone(a.step(o, t))
        def test_face_latch(self):
            a = DecisionAgent(); f = Observation(faces=1)
            a.step(f, 0); a.step(f, 1)
            self.assertEqual(a.step(f, 2), "DOOR_REQUEST")
            for t in [3, 4, 5]: self.assertIsNone(a.step(f, t))
            a.step(Observation(), 6); a.step(Observation(), 7)
            a.step(f, 8); a.step(f, 9)
            self.assertEqual(a.step(f, 10), "DOOR_REQUEST")
        def test_stop_latches(self):
            a = DecisionAgent(); o = Observation(1, True, True, True)
            self.assertIsNone(a.step(o, 0)); self.assertEqual(a.step(o, 1), "STOP_REQUEST")
            for t in [2,3,4]: self.assertIsNone(a.step(Observation(shapes=("THUMB_UP",)), t))
            a.manual_reset(); self.assertFalse(a.stopped)
        def test_frame_gap(self):
            a = DecisionAgent(); o = Observation(shapes=("THUMB_UP",))
            a.step(o, 0); self.assertIsNone(a.step(o, 5)); self.assertIsNone(a.step(o, 6))
            self.assertEqual(a.step(o, 7), "FAN_ON")
        def test_cooldown_and_allowlist(self):
            s = SafetyAgent(); self.assertEqual(len(s.review("FAN_ON", 0)[0]), 1)
            self.assertEqual(len(s.review("FAN_OFF", 1)[1]), 1)
            self.assertEqual(len(s.review("FAN_OFF", 3)[0]), 1)
            self.assertEqual(s.review("invented", 4), ([], []))
        def test_visual_feedback(self):
            self.assertIn("DOOR OPEN (LOCAL DEMO)", visual_feedback("DOOR_REQUEST", {"status":"local_preview", "sent":False}, "local")[0])
            msg, kind = visual_feedback("DOOR_REQUEST", {"status":"simulated", "would":"cannot", "sent":False, "error":"unknown_device"}, "mdp")
            self.assertIn("blocked (unknown_device)", msg); self.assertEqual(kind, "error")
            msg, kind = visual_feedback("DOOR_REQUEST", {"status":"simulated", "would":"permit", "sent":False}, "mdp")
            self.assertIn("dry run", msg); self.assertNotIn("DOOR OPEN", msg)
        def test_only_simulation(self):
            from types import SimpleNamespace
            class FakeSession:
                async def call_tool(self, tool, arguments):
                    if tool != "simulate_invocation": raise AssertionError(tool)
                    return SimpleNamespace(structuredContent={"status":"simulated", "sent":False, "would":"cannot"}, isError=False)
            a = MDPAgent(FakeSession())
            self.assertFalse(asyncio.run(a.simulate(COMMANDS["DOOR_REQUEST"][0]))["sent"])
            self.assertEqual(asyncio.run(a.simulate("other"))["error"], "not_allowlisted")
            self.assertEqual(asyncio.run(MDPAgent().simulate(COMMANDS["FAN_ON"][0]))["status"], "local_preview")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["local", "mdp"], default="local")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    try:
        asyncio.run(run(args.mode))
    except KeyboardInterrupt:
        print("Stopped by operator.")
    except Exception as exc:
        # Avoid printing potentially sensitive HTTP request details.
        print(f"Startup/runtime failure: {type(exc).__name__}. Check camera, dependencies, token and server.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
