#!/usr/bin/env python3
import argparse
from datetime import datetime
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from itertools import cycle
import json
import os
import re
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from urllib.parse import parse_qs, unquote, unquote_plus


ROOT = Path(__file__).resolve().parents[1]
MELODY_FORMAT = (
    "team2_uno.usb_serial.play_melody:<tempo_ms>,<n1>,...,<n16>: exactly 17 integers, tempo_ms 100 to 500 is the length of each step, each n is a MIDI note number 48 to 96 (60 is middle C) or 0 for a rest, pad the end with 0. To hold a note longer, repeat it or follow it with rests."
)

SYSTEM = (
    "You are the voice assistant for MDP hackathon team 2. The user speaks through Siri. "
    "Act only through the mdp tools on devices team2_uno (usb_serial) and team2_light (ble). "
    "Never try to get around a refusal, a limit or an approval hold: report it. "
    "Answer in one or two short plain sentences that will be read aloud, saying what was "
    "sent, refused or held for approval, with no markdown, no lists and no ids."
    " To play a tune the user asks for, use one invoke_direct call: " + MELODY_FORMAT +
    " If a command is held for approval (pending_approval), do not retry it: say it is waiting "
    "for a person to approve it on the phone."
)
ERROR = "Something went wrong on zuko."
RICKROLL_PROFILE = str(Path.home() / ".cache" / "mdp-rickroll-brave")
RICKROLL_URL = "https://www.youtube.com/watch?v=zL19uMsnpSU&list=RDzL19uMsnpSU&start_radio=1"
MENU_COMMANDS = (
    ("1", "Parking sensor started.", ("start parking", "start the parking sensor", "menu one", "one")),
    ("a", "AI parking sensor started. Claude Code is reading the distance through MDP.",
     ("ai parking", "a i parking", "start ai parking", "smart parking", "ai parking sensor")),
    ("2", "Parking sensor stopped.", ("stop parking", "stop the parking sensor", "menu two", "two")),
    ("3", "Live parking output is unavailable by voice.", ()),
    ("4", "Rick roll for seven seconds.", ("rick roll", "rickroll", "menu four", "four")),
    ("5", "Quiet.", ("quiet", "stop the music", "menu five", "five")),
    ("6", "Blinking the crew light.", ("blink", "blink the light", "menu six", "six")),
    ("7", "Arm to ninety.", ("arm to ninety", "arm to 90", "move the arm to 90", "menu seven", "seven")),
    ("8", "Arm to one fifty.", ("arm to one fifty", "arm to 150", "move the arm to 150", "menu eight", "eight")),
    ("9", "Crew light full red.", ("full red", "light full red", "menu nine", "nine")),
    ("0", "Stopping everything.", ("stop", "stop everything", "stop it", "emergency stop", "menu zero", "zero")),
    ("d", "Connected devices checked.", ("devices", "list devices", "what is connected")),
    ("r", "Reconnecting the devices.", ("reconnect",)),
    ("u", "Music.", ("music", "play music", "play a song", "play a melody", "play something", "song", "melody")),
    ("x", "Distance read.", ("distance", "the distance", "how far", "how close", "live distance", "read the distance")),
    ("f", "Face gate started. Look at the camera.", ("face", "face gate", "start face", "face recognition", "facial recognition")),
    ("m", "You can say: start parking, AI parking, stop parking, rick roll, quiet, blink, arm to ninety, "
          "arm to one fifty, full red, stop, distance, music, devices, reconnect, or face.",
     ("menu", "the menu", "help", "options", "what can you do", "what can i say")),
)
MENU_MATCHES = {
    phrase: (key, answer)
    for key, answer, phrases in MENU_COMMANDS
    for phrase in ((key, *phrases) if key.isdigit() else phrases)
}


def match_menu(text):
    stripped = "".join(
        char for char in text.lower() if not unicodedata.category(char).startswith("P")
    )
    return MENU_MATCHES.get(" ".join(stripped.split()))


def menu_outcomes(stdout):
    decoder = json.JSONDecoder()
    outcomes = []
    remaining = stdout.lstrip()
    try:
        while remaining:
            result, end = decoder.raw_decode(remaining)
            remaining = remaining[end:].lstrip()
            payload = (
                result["structuredContent"] if "structuredContent" in result
                else json.loads(result["content"][0]["text"])
            )
            status = payload["status"].replace("_", " ")
            error = payload.get("error")
            if error:
                detail = error.replace("_", " ").rstrip(".")
                label = status[:1].upper() + status[1:]
                outcomes.append(f"{label}: {detail}.")
            else:
                outcomes.append(f"Status {status}.")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return []
    return outcomes


# Spoken device orders go to the AI (Claude Code), which sends them through MDP.
AI_ORDERS = {
    "4": "Rick roll: send team2_uno.usb_serial.alert:4 with invoke_direct once (the buzzer plays "
         "Never Gonna Give You Up by Rick Astley and stops by itself after seven seconds). "
         "Straight after it, send team2_light.ble.set_indicator_color:100,0,100 with invoke_direct "
         "once to turn the crew light purple. "
         "The user also asks you this question: what year was that song released? Work out the "
         "answer yourself, then report it back through MDP by showing the year on the UNO's one "
         "digit display, one digit at a time in order, each with its own invoke_direct call "
         "team2_uno.usb_serial.show_digit:<digit>. Then say in two short sentences that the melody "
         "is playing and what year the song was released.",
    "5": "Send team2_uno.usb_serial.alert:0 with invoke_direct to silence the buzzer.",
    "7": "Send team2_uno.usb_serial.servo_set:90 with invoke_direct once and report what MDP answered.",
    "8": "Send team2_uno.usb_serial.servo_set:150 with invoke_direct once and report what MDP answered.",
    "9": "Send team2_light.ble.set_indicator_color:255,0,0 with invoke_direct once and report what MDP answered.",
    "d": "Call list_connected_devices and say which devices are connected.",
    "u": "Compose a short, cheerful melody of your own (a different one each time, not an existing song) and "
         "play it on the UNO buzzer with one invoke_direct call: %s "
         "Send it once. If MDP refuses it, do not retry: say why. Then say in one sentence what you composed."
         % MELODY_FORMAT,
    "x": "Call pull_telemetry once with device_id team2_uno and telemetry distance_cm. Answer with only "
         "the distance in centimetres and its band, for example: Thirty centimetres, yellow. Bands: under 10 "
         "danger, 10 to 19 red, 20 to 49 yellow, 50 or more green. If the value is 0 or less say: Nothing in "
         "range. Send no commands.",
    "r": "Call connect_device with adapter usb_serial address /dev/ttyACM0, then connect_device "
         "with adapter ble address 80:B5:4E:E8:B1:41, and say whether each connected.",
}


LIVE_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Minions live distance</title>
<style>
html,body{height:100%;margin:0}
body{display:flex;flex-direction:column;align-items:center;justify-content:center;
font-family:system-ui,sans-serif;background:#222;color:#fff;transition:background .3s;text-align:center}
#t{font-size:12vw;font-weight:700;padding:0 4vw}
#s{font-size:4vw;opacity:.75;margin-top:3vh}
</style></head><body>
<div id="t">...</div><div id="s">connecting</div>
<script>
const k = new URLSearchParams(location.search).get("k");
const colours = {Danger:"#b00020", Red:"#d32f2f", Yellow:"#c79a00", Green:"#2e7d32"};
async function tick(){
  try{
    const r = await fetch("/live?k=" + encodeURIComponent(k) + "__AI__&all=1", {cache:"no-store"});
    const text = (await r.text()).trim();
    if (text){
      document.getElementById("t").textContent = text;
      document.body.style.background = colours[text.split(",")[0].split(" ")[0]] || "#222";
    }
    document.getElementById("s").textContent = "updated " + new Date().toLocaleTimeString();
  }catch(e){ document.getElementById("s").textContent = "bridge not answering"; }
}
tick(); setInterval(tick, 1000);
</script></body></html>
"""

AI_READING = re.compile(r"Tool result: status=ok value=(-?\d+)")


def ai_parking_reading():
    """(running, distance): the latest distance the AI parking run read through MDP.

    A single 0 (no echo) between real readings is a sensor glitch and is skipped, the
    same rule the AI itself follows; three in a row count as nothing in range.
    """
    station = ROOT / "station"
    try:
        pid = int((station / "menu-aiparking.pid").read_text(encoding="utf-8").split()[0])
        os.kill(pid, 0)
    except (OSError, ValueError, IndexError):
        return False, None
    try:
        text = (station / "menu-aiparking.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True, None
    values = [int(v) for v in AI_READING.findall(text)][-3:]
    if not values:
        return True, None
    if values[-1] <= 0 and any(v > 0 for v in values):
        return True, [v for v in values if v > 0][-1]
    return True, values[-1]


def open_video():
    try:
        # Own Brave profile so the kiosk and autoplay flags always apply.
        subprocess.Popen(
            ["brave-browser", f"--user-data-dir={RICKROLL_PROFILE}", "--kiosk",
             "--autoplay-policy=no-user-gesture-required", "--no-first-run",
             "--no-default-browser-check", RICKROLL_URL],
            start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def light_hold(seconds):
    # Tells scripts/health_light.py to leave the crew light alone until this time.
    try:
        (ROOT / "station" / "light-hold").write_text(str(time.time() + seconds), encoding="utf-8")
    except OSError:
        pass


def quiet_later(seconds=7):
    # Safety stop, not an AI decision: silence the buzzer through MDP after a fixed time.
    def stop():
        quiet = '{"invocation":"team2_uno.usb_serial.alert:0"}'
        light_off = '{"invocation":"team2_light.ble.set_indicator_off"}'
        for payload in (quiet, light_off):  # purple light ends with the tune
            try:
                subprocess.run(["python3", "scripts/mdp.py", "call", "invoke_direct", payload],
                               cwd=ROOT, timeout=30, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                pass
        light_hold(0)  # hand the light back to the health watchdog
    timer = threading.Timer(seconds, stop)
    timer.daemon = True
    timer.start()


def run_ai_order(key, server):
    """Send one spoken menu order through Claude Code. Returns (answer, exit_code, cost)."""
    order = AI_ORDERS[key]
    if key == "7":
        # MDP holds this for approval for about a minute, longer than Siri waits:
        # let the AI ask in the background and answer Siri now.
        def ask():
            with server.request_lock:
                answer, exit_code, cost = run_claude(order, timeout=110)
            with server.log_lock:
                with (server.log_dir / f"siri-{datetime.now():%Y%m%d}.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps({"time": datetime.now().astimezone().isoformat(), "method": "AI",
                                          "path": "arm to ninety (background)", "answer": answer[:400],
                                          "exit_code": exit_code, "total_cost_usd": cost}) + "\n")
        threading.Thread(target=ask, daemon=True).start()
        return ("The AI is asking MDP to move the arm to ninety. "
                "MDP holds it until you approve it on your phone."), None, None
    if key == "4":
        light_hold(60)
        open_video()
    # The live distance order repeats, so it uses the fast small model.
    result = run_claude(order, model="haiku" if key == "x" else None)
    if key == "4":
        quiet_later(5)  # the AI answers 1 to 2 s after the tune starts: about 7 s of music in all
    return result


def run_menu(key, answer):
    if key == "m":  # spoken list of commands, nothing is run
        return answer, None
    args = ["bash", "scripts/menu.sh", "--run", key]
    if key == "0":  # stop also closes the rick roll video window
        light_hold(0)
        try:
            subprocess.run(["pkill", "-f", "--", f"--user-data-dir={RICKROLL_PROFILE}"], timeout=5,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        if key == "6":
            subprocess.Popen(
                args, cwd=ROOT, start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return answer, None
        completed = subprocess.run(
            args, cwd=ROOT, timeout=40, capture_output=True, stdin=subprocess.DEVNULL,
        )
        if key in {"1", "a"} and completed.returncode:
            return completed.stdout.decode("utf-8", errors="replace").strip() or ERROR, completed.returncode
        if key in {"7", "8", "9", "0", "4", "5", "d"}:
            outcomes = menu_outcomes(completed.stdout.decode("utf-8", errors="replace"))
            answer = " ".join([answer, *outcomes])
        return answer, completed.returncode
    except subprocess.TimeoutExpired:
        return "That took too long, check the station.", None
    except OSError:
        return ERROR, None


def pull_distance(readings):
    try:
        import mdp

        result = mdp.call("pull_telemetry", {"device_id": "team2_uno", "telemetry": "distance_cm"})
        payload = result.get("structuredContent") or result
        if "content" in payload:
            payload = json.loads(payload["content"][0]["text"])
        value = payload["value"]
        if type(value) in (int, float):
            readings.append(int(value))
    except Exception:
        pass


def distance_answer(distance):
    if distance is None:
        return "error", "The station is not answering."
    if distance <= 0:
        return "none", "Nothing in range."
    if distance < 10:
        return "danger", f"Danger, {distance} centimetres."
    if distance < 20:
        return "red", f"Red, {distance} centimetres."
    if distance < 50:
        return "yellow", f"Yellow, {distance} centimetres."
    return "green", "Green, all clear."


def read_secret(path):
    secret = ""
    with path.open(encoding="utf-8") as config:
        for line in config:
            key, sep, value = line.partition("=")
            if sep and key.strip() == "SIRI_BRIDGE_SECRET":
                parts = shlex.split(value, comments=True)
                secret = parts[0] if parts else ""
    return secret


def run_claude(text, timeout=50, model=None):
    exit_code = None
    try:
        config = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8"))
        mdp = config["mcpServers"]["mdp"]
        if not isinstance(mdp, dict):
            return ERROR, exit_code, None

        with tempfile.TemporaryDirectory(dir=os.environ.get("XDG_RUNTIME_DIR") or None) as runtime:
            path = Path(runtime) / "mdp.json"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as mcp_file:
                json.dump({"mcpServers": {"mdp": mdp}}, mcp_file)

            completed = subprocess.run(
                [
                    "claude", "-p", text, *(("--model", model) if model else ()),
                    "--mcp-config", str(path),
                    "--strict-mcp-config", "--tools", "",
                    "--allowedTools", "mcp__mdp__*", "--permission-mode", "dontAsk",
                    "--output-format", "json", "--no-session-persistence",
                    "--max-budget-usd", "0.50", "--setting-sources", "",
                    "--append-system-prompt", SYSTEM,
                ],
                cwd=ROOT, timeout=timeout, capture_output=True, stdin=subprocess.DEVNULL,
            )
        exit_code = completed.returncode
        result = json.loads(completed.stdout)
        cost = result.get("total_cost_usd")
        answer = result.get("result")
        if exit_code or not isinstance(answer, str) or not answer.strip() or result.get("is_error"):
            return ERROR, exit_code, cost
        return answer.strip(), exit_code, cost
    except subprocess.TimeoutExpired:
        return "That took too long, check the station.", exit_code, None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ERROR, exit_code, None


class BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def __getattr__(self, name):
        # BaseHTTPRequestHandler looks up do_<method> for every HTTP method.
        if name.startswith("do_"):
            return self.not_found
        raise AttributeError(name)

    def parse_request(self):
        # iOS Shortcuts can send the spoken words with raw spaces in the URL
        # ("GET /ask?k=..&q=rick roll HTTP/1.1"); encode them so the line parses.
        try:
            line = self.raw_requestline.decode("iso-8859-1").rstrip("\r\n")
            parts = line.split(" ")
            if len(parts) > 3 and parts[-1].startswith("HTTP/"):
                target = "%20".join(parts[1:-1])
                self.raw_requestline = f"{parts[0]} {target} {parts[-1]}\r\n".encode("iso-8859-1")
            elif len(parts) == 3 and "?" not in parts[1] and "%3f" in parts[1].lower():
                # The whole link was URL encoded on the phone ("/ask%3Fk%3D..%26q%3Drick%20roll"):
                # decode it once, keeping spaces encoded.
                target = unquote(parts[1]).replace(" ", "%20")
                self.raw_requestline = f"{parts[0]} {target} {parts[2]}\r\n".encode("iso-8859-1")
        except (UnicodeError, AttributeError):
            pass
        return super().parse_request()

    def reply(self, status, answer):
        body = answer.encode("utf-8", errors="replace")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def not_found(self):
        self.log_request_result(404, "not found")
        self.reply(404, "not found")

    def send_error(self, code, message=None, explain=None):
        self.log_request_result(code, self.responses.get(code, ("Unknown",))[0])
        super().send_error(code, message, explain)

    def do_GET(self):
        path, _, query_string = self.path.partition("?")
        live = path == "/live" and self.command == "GET"
        if path != "/ask" and not live:
            self.not_found()
            return

        started = time.monotonic()
        query = parse_qs(query_string, keep_blank_values=True, errors="surrogateescape")
        query_text = query.get("q", [""])[0]
        text = ""
        exit_code = cost = menu_key = None
        header = self.headers.get("X-Bridge-Secret")
        if header is None:
            supplied = query.get("k", [""])[0].encode("utf-8", errors="surrogateescape")
        else:
            supplied = header.encode("latin-1")
        if not hmac.compare_digest(supplied, self.server.secret.encode("utf-8")):
            status, answer = 403, "forbidden"
        elif live and query.get("page", [""])[0] == "1":
            # A page that refreshes itself every second (a plain link only shows one reading).
            ai = "&ai=1" if query.get("ai", [""])[0] == "1" else ""
            body = LIVE_PAGE.replace("__AI__", ai).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif live:
            self.reply_live(query.get("all", [""])[0] == "1", started,
                            ai=query.get("ai", [""])[0] == "1")
            return
        elif (not self.server.dry_run and self.command == "GET"
              and (match_menu(query_text) or ("", ""))[0] == "0"):
            # Stop is never refused as busy: it runs at once, even while another order is in progress.
            text = query_text
            status = 200
            menu_key = "0"
            answer, exit_code = run_menu("0", "Stopping everything.")
        elif not self.server.request_lock.acquire(blocking=False):
            status, answer = 200, "Busy, try again in a moment."
        else:
            try:
                if self.command == "GET":
                    status, text = self.read_query_text(query_text)
                else:
                    status, text = self.read_text(query_text)
                if status == 200:
                    menu_match = match_menu(text)
                    if menu_match:
                        menu_key, answer = menu_match
                        if self.server.dry_run:
                            answer = f"Dry run: menu key {menu_key}."
                        elif menu_key in AI_ORDERS:
                            answer, exit_code, cost = run_ai_order(menu_key, self.server)
                        else:
                            answer, exit_code = run_menu(menu_key, answer)
                    elif self.server.dry_run:
                        answer = f"Dry run: I heard {text}."
                    else:
                        answer, exit_code, cost = run_claude(text)
                else:
                    answer = "body too large" if status == 413 else "invalid or empty text"
            finally:
                self.server.request_lock.release()

        self.log_request_result(status, answer, text, exit_code, cost, started, menu_key=menu_key)
        self.reply(status, answer[:400])

    do_POST = do_GET

    def reply_live(self, force, started, ai=False):
        server = self.server
        if ai and not server.dry_run:
            # The readings Claude Code itself took in the running AI parking sensor.
            running, distance = ai_parking_reading()
            if not running:
                answer, _ = run_menu("a", "AI parking sensor started.")
                with server.band_lock:
                    server.previous_band = None
                self.log_request_result(200, answer, started=started, menu_key="a")
                self.reply(200, answer)
                return
            band, answer = distance_answer(distance) if distance is not None else (None, "")
            with server.band_lock:
                if distance is None or (band == server.previous_band and not force):
                    answer = ""
                else:
                    server.previous_band = band
            self.log_request_result(200, answer, started=started, distance=distance, band=band)
            self.reply(200, answer)
            return
        if not server.live_lock.acquire(blocking=False):
            self.log_request_result(200, "", started=started)
            self.reply(200, "")
            return

        try:
            if server.telemetry_worker is not None and server.telemetry_worker.is_alive():
                self.log_request_result(200, "", started=started)
                self.reply(200, "")
                return

            if server.dry_run:
                distance = next(server.dry_distances)
            else:
                readings = []
                worker = threading.Thread(target=pull_distance, args=(readings,), daemon=True)
                try:
                    worker.start()
                    server.telemetry_worker = worker
                    worker.join(timeout=5)
                    distance = readings[0] if not worker.is_alive() and readings else None
                except RuntimeError:
                    distance = None

            band, answer = distance_answer(distance)
            with server.band_lock:
                if band == server.previous_band and not force:
                    answer = ""
                server.previous_band = band
            self.log_request_result(200, answer, started=started, distance=distance, band=band)
            self.reply(200, answer)
        finally:
            server.live_lock.release()

    def log_request_result(
        self, status, answer, text="", exit_code=None, cost=None, started=None,
        *, distance=None, band=None, menu_key=None,
    ):
        timestamp = datetime.now().astimezone()
        secret = self.server.secret
        path, separator, query = getattr(self, "path", "").partition("?")
        live = path == "/live"
        parts = []
        for field in query.split("&"):
            key, equals, _ = field.partition("=")
            if equals and unquote_plus(key) == "k":
                field = key + equals + "[redacted]"
            parts.append(field)
        query = "&".join(parts)
        decoded_path, decoded_query = unquote(path), unquote_plus(query)
        if secret in decoded_path or secret in decoded_query:
            path, query = decoded_path, decoded_query
        target = (path + separator + query).replace(secret, "[redacted]")
        record = {
            "time": timestamp.isoformat(),
            "method": (self.command or "").replace(secret, "[redacted]"),
            "path": target,
            "status": status,
            "text": text.replace(secret, "[redacted]"),
            "answer": answer.replace(secret, "[redacted]")[:400],
            "exit_code": exit_code,
            "duration": round(time.monotonic() - started, 3) if started is not None else 0,
        }
        if menu_key is not None:
            record["menu_key"] = menu_key.replace(secret, "[redacted]")
        if type(cost) in (int, float):
            record["total_cost_usd"] = cost
        if live:
            record["distance"] = distance
            record["band"] = band.replace(secret, "[redacted]") if band is not None else None
        with self.server.log_lock:
            with (self.server.log_dir / f"siri-{timestamp:%Y%m%d}.jsonl").open(
                "a", encoding="utf-8"
            ) as log:
                log.write(json.dumps(record) + "\n")

    def read_query_text(self, text):
        raw = text.encode("utf-8", errors="surrogateescape")
        if len(raw) > 1000:
            return 413, ""
        try:
            text = raw.decode("utf-8").strip()
        except UnicodeDecodeError:
            return 400, ""
        return (200, text) if text else (400, "")

    def read_text(self, query_text):
        try:
            if self.headers.get("Transfer-Encoding") is not None:
                return 400, ""
            lengths = self.headers.get_all("Content-Length", [])
            if not lengths:
                return self.read_query_text(query_text)
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                return 400, ""
            length = lengths[0].lstrip("0") or "0"
            if len(length) > 4 or int(length) > 1000:
                return 413, ""
            if length == "0":
                return self.read_query_text(query_text)
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                return 400, ""
            text = body.decode("utf-8").strip()
            if self.headers.get_content_type() == "application/json" or text.startswith("{"):
                data = json.loads(text)
                text = data["text"]
                if not isinstance(text, str):
                    return 400, ""
                text = text.strip()
            if text:
                text.encode("utf-8")
                return 200, text
        except (ValueError, TypeError, KeyError, OSError):
            pass
        return 400, ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    config_path = Path(os.environ.get("SIRI_BRIDGE_CONFIG", ROOT / "config.env"))
    try:
        secret = read_secret(config_path)
    except (OSError, ValueError):
        parser.exit(1, "Could not read SIRI_BRIDGE_SECRET from the bridge config.\n")
    if not secret:
        parser.exit(1, "Missing SIRI_BRIDGE_SECRET in the bridge config.\n")

    try:
        host = args.host
        if host is None:
            addresses = subprocess.check_output(
                ["tailscale", "ip", "-4"], text=True, stderr=subprocess.DEVNULL
            ).splitlines()
            host = addresses[0].strip()
        address = ipaddress.IPv4Address(host)
    except (OSError, ValueError, subprocess.SubprocessError, IndexError):
        parser.error("Could not determine a valid IPv4 address for the bridge.")
    if address.is_unspecified or (
        address.is_loopback and not (args.dry_run and args.host == "127.0.0.1")
    ):
        parser.error("Use a specific IPv4 address. Loopback is only for dry runs on 127.0.0.1.")

    log_dir = ROOT / "station"
    if args.dry_run and os.environ.get("SIRI_BRIDGE_LOG_DIR"):
        log_dir = Path(os.environ["SIRI_BRIDGE_LOG_DIR"])
    if not args.dry_run:
        sys.path.insert(0, str(ROOT / "scripts"))
    try:
        server = ThreadingHTTPServer((str(address), args.port), BridgeHandler)
    except OSError as exc:
        parser.exit(1, f"Could not start the bridge listener: {exc}.\n")
    with server:
        server.secret = secret
        server.dry_run = args.dry_run
        server.log_dir = log_dir
        server.request_lock = threading.Lock()
        server.live_lock = threading.Lock()
        server.band_lock = threading.Lock()
        server.previous_band = None
        server.telemetry_worker = None
        server.dry_distances = cycle((80, 80, 40, 40, 15, 15, 7, 7, 0, 80))
        server.log_lock = threading.Lock()
        suffix = " (dry run)" if args.dry_run else ""
        print(f"Listening at http://{address}:{server.server_port}/ask{suffix}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
