#!/usr/bin/env python3
"""Usage: face_gate.py [seconds, default 120] [--self-test].

Say "face" to Siri or press f in the menu to start the laptop camera gate.
Holding one face in view for 2 seconds requests team2_uno.usb_serial.servo_set:90
through MDP. The UNO's signed v0.4 rulebook holds the move for human passkey
approval. MDP audits the requests. Face detection checks presence only.
It does not identify anyone or store images.
"""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sentinel"))
from sentinel_v2 import DecisionAgent, Observation

CASCADE = "/usr/share/opencv4/haarcascades/haarcascade_frontalface_default.xml"
WINDOW = "Face gate - MDP Team 2"
INVOCATION = "team2_uno.usb_serial.servo_set:90"
HELD = "ARM REQUEST HELD - approve on your phone"


def result_banner(status, *, expired=False):
    if status == "sent":
        return "APPROVED - arm moved"
    if status == "client_error":
        return "MDP not answering"
    if status == "pending_approval" and not expired:
        return HELD
    return "Not approved - nothing moved"


def log_result(path, result):
    digest = (result.get("constraint") or {}).get("digest")
    line = json.dumps({
        "time": datetime.now().astimezone().isoformat(),
        "event": "DOOR_REQUEST",
        "status": result.get("status"),
        "error": result.get("error"),
        "correlation_id": result.get("correlation_id"),
        "digest": digest,
    })
    print(line, flush=True)
    with path.open("a", encoding="utf-8") as log:
        log.write(line + "\n")
    return digest


class ArmRequest:
    def __init__(self, mdp, log_path, stopping):
        self.mdp = mdp
        self.log_path = log_path
        self.stopping = stopping
        self.thread = None
        self.banner = "No request yet"

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.banner = HELD
        self.thread = threading.Thread(target=self.send, daemon=True)
        self.thread.start()

    def send(self):
        args = {"invocation": INVOCATION}
        deadline = time.monotonic() + 90
        try:
            while not self.stopping.is_set():
                try:
                    response = self.mdp.call("invoke_direct", args)
                except self.mdp.ToolError as exc:
                    log_result(self.log_path, self.payload(exc.result))
                    self.banner = result_banner("client_error")
                    return
                result = self.payload(response)
                digest = log_result(self.log_path, result)
                status = result.get("status")
                if status != "pending_approval" or not digest:
                    self.banner = result_banner(status, expired=True)
                    return

                args["approval"] = digest
                remaining = deadline - time.monotonic()
                if remaining <= 5:
                    if not self.stopping.wait(max(0, remaining)):
                        self.banner = result_banner(status, expired=True)
                    return
                if self.stopping.wait(5):
                    return
                if time.monotonic() >= deadline:
                    self.banner = result_banner(status, expired=True)
                    return
        except Exception as exc:
            self.banner = result_banner("client_error")
            log_result(self.log_path, {"status": "client_error", "error": str(exc)})

    @staticmethod
    def payload(response):
        result = response.get("structuredContent") or response
        if "content" in result:
            return json.loads(result["content"][0]["text"])
        return result


def run_camera(seconds):
    import cv2

    # The station can hold an invoke call for about a minute.
    os.environ.setdefault("MDP_TIMEOUT", "75")
    import mdp

    stopping = threading.Event()
    terminated = False

    def stop_on_term(_signum, _frame):
        nonlocal terminated
        terminated = True

    signal.signal(signal.SIGTERM, stop_on_term)
    detector = cv2.CascadeClassifier(CASCADE)
    if detector.empty():
        raise RuntimeError(f"Face cascade unavailable: {CASCADE}")
    decision = DecisionAgent()
    log_path = ROOT / "station" / time.strftime("face-gate-%Y%m%dT%H%M%S.jsonl")
    arm = ArmRequest(mdp, log_path, stopping)
    # Some OpenCV GUI backends abort before raising if there is no display.
    display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    last_lines = None
    camera = cv2.VideoCapture(0)
    try:
        if not camera.isOpened():
            raise RuntimeError("Camera failed to open")
        deadline = time.monotonic() + seconds
        while not terminated and time.monotonic() < deadline:
            ok, frame = camera.read()
            if not ok:
                raise RuntimeError("Camera frame unavailable")
            if terminated or time.monotonic() >= deadline:
                break

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = detector.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))
            event = decision.step(Observation(faces=len(faces)), time.monotonic())
            if event == "DOOR_REQUEST" and not terminated and time.monotonic() < deadline:
                arm.start()

            lines = ("FACE GATE | through MDP", f"Faces: {len(faces)}", decision.display, arm.banner)
            if display:
                for x, y, w, h in faces:
                    cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
                frame = cv2.flip(frame, 1)
                cv2.rectangle(frame, (0, 0), (frame.shape[1], 112), (22, 22, 22), -1)
                for index, line in enumerate(lines):
                    cv2.putText(frame, line, (12, 24 + 26 * index), cv2.FONT_HERSHEY_SIMPLEX,
                                0.55, (0, 255, 255), 1, cv2.LINE_AA)
                try:
                    cv2.imshow(WINDOW, frame)
                    if cv2.waitKey(1) & 0xff == ord("q"):
                        break
                except cv2.error:
                    display = False
            if not display and lines != last_lines:
                print("\n".join(lines), flush=True)
                last_lines = lines
    finally:
        stopping.set()
        camera.release()
        try:
            cv2.destroyAllWindows()
        except cv2.error:
            pass


def self_test():
    import unittest

    class FaceGateTests(unittest.TestCase):
        def test_face_hold_and_latch(self):
            agent = DecisionAgent()
            face = Observation(faces=1)
            for now in (0, 1, 1.9):
                self.assertIsNone(agent.step(face, now))
            self.assertEqual(agent.step(face, 2), "DOOR_REQUEST")
            for now in (3, 4, 5):
                self.assertIsNone(agent.step(face, now))
            for now in (6, 7):
                self.assertIsNone(agent.step(Observation(), now))
            for now in (8, 9):
                self.assertIsNone(agent.step(face, now))
            self.assertEqual(agent.step(face, 10), "DOOR_REQUEST")

        def test_result_banners(self):
            self.assertEqual(result_banner("sent"), "APPROVED - arm moved")
            self.assertEqual(result_banner("pending_approval"), "ARM REQUEST HELD - approve on your phone")
            self.assertEqual(result_banner("pending_approval", expired=True), "Not approved - nothing moved")
            self.assertEqual(result_banner("client_error"), "MDP not answering")

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FaceGateTests)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=float, nargs="?", default=120)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    run_camera(args.seconds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
