#!/usr/bin/env python3
import argparse
from datetime import datetime
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from itertools import cycle
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, unquote, unquote_plus


ROOT = Path(__file__).resolve().parents[1]
SYSTEM = (
    "You are the voice assistant for MDP hackathon team 2. The user speaks through Siri. "
    "Act only through the mdp tools on devices team2_uno (usb_serial) and team2_light (ble). "
    "Never try to get around a refusal, a limit or an approval hold: report it. "
    "Answer in one or two short plain sentences that will be read aloud, saying what was "
    "sent, refused or held for approval, with no markdown, no lists and no ids."
    " Fixed phrases: if the user says rick roll, send team2_uno.usb_serial.alert:4 "
    "with invoke_direct, which plays the melody on the buzzer for about ten seconds. "
    "If the user says quiet or stop the music, send team2_uno.usb_serial.alert:0. "
    "If the user says stop everything, send team2_uno.usb_serial.led_off and "
    "team2_light.ble.set_indicator_off."
)
ERROR = "Something went wrong on zuko."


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


def run_claude(text):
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
                    "claude", "-p", text, "--mcp-config", str(path),
                    "--strict-mcp-config", "--tools", "",
                    "--allowedTools", "mcp__mdp__*", "--permission-mode", "dontAsk",
                    "--output-format", "json", "--no-session-persistence",
                    "--max-budget-usd", "0.50", "--setting-sources", "",
                    "--append-system-prompt", SYSTEM,
                ],
                cwd=ROOT, timeout=50, capture_output=True, stdin=subprocess.DEVNULL,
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
        exit_code = cost = None
        header = self.headers.get("X-Bridge-Secret")
        if header is None:
            supplied = query.get("k", [""])[0].encode("utf-8", errors="surrogateescape")
        else:
            supplied = header.encode("latin-1")
        if not hmac.compare_digest(supplied, self.server.secret.encode("utf-8")):
            status, answer = 403, "forbidden"
        elif live:
            self.reply_live(query.get("all", [""])[0] == "1", started)
            return
        elif not self.server.request_lock.acquire(blocking=False):
            status, answer = 200, "Busy, try again in a moment."
        else:
            try:
                if self.command == "GET":
                    status, text = self.read_query_text(query_text)
                else:
                    status, text = self.read_text(query_text)
                if status == 200:
                    if self.server.dry_run:
                        answer = f"Dry run: I heard {text}."
                    else:
                        answer, exit_code, cost = run_claude(text)
                else:
                    answer = "body too large" if status == 413 else "invalid or empty text"
            finally:
                self.server.request_lock.release()

        self.log_request_result(status, answer, text, exit_code, cost, started)
        self.reply(status, answer[:400])

    do_POST = do_GET

    def reply_live(self, force, started):
        server = self.server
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
        *, distance=None, band=None,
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
