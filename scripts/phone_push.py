#!/usr/bin/env python3
"""Send a calendar event or reminder to the iPhone through ntfy.

Usage: phone_push.py event|reminder "<title>" "YYYY-MM-DD HH:MM"
The notification has an "Add" button that runs the "MDP Add" Shortcut with
the text kind|title|date; the Shortcut adds it to Calendar or Reminders.
NTFY_TOPIC comes from config.env (git-ignored).
"""
import sys, urllib.parse, urllib.request
from pathlib import Path

def topic():
    for line in (Path(__file__).resolve().parents[1] / "config.env").read_text().splitlines():
        k, _, v = line.partition("=")
        if k.strip() == "NTFY_TOPIC":
            return v.strip().strip("\"'")
    sys.exit("phone_push: NTFY_TOPIC not set in config.env")

kind, title, when = sys.argv[1:4]
if kind not in ("event", "reminder"):
    sys.exit("phone_push: kind must be event or reminder")
payload = f"{kind}|{title}|{when}"
url = "shortcuts://run-shortcut?name=MDP%20Add&input=text&text=" + urllib.parse.quote(payload)
req = urllib.request.Request("https://ntfy.sh/" + urllib.parse.quote(topic(), safe=""),
                             f"{title} ({when})".encode(), method="POST",
                             headers={"Title": f"Add {kind}", "Tags": "calendar",
                                      "Actions": f"view, Add, {url}"})
with urllib.request.urlopen(req, timeout=5) as r:
    print(f"phone_push: {kind} '{title}' -> HTTP {r.status}")
