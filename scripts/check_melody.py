#!/usr/bin/env python3
"""Parse MELODY_HZ and MELODY_MS from the team 2 UNO firmware and print
the note count and total melody length (one loop) in ms."""
import re
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / "firmware/team2_uno_display/team2_uno_display.ino"


def parse_array(src: str, name: str) -> list[int]:
    m = re.search(name + r"\[\]\s*PROGMEM\s*=\s*\{(.*?)\};", src, re.S)
    if not m:
        sys.exit(f"{name} not found")
    body = re.sub(r"//[^\n]*", "", m.group(1))
    return [int(tok) for tok in re.findall(r"\d+", body)]


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    src = path.read_text()
    hz = parse_array(src, "MELODY_HZ")
    ms = parse_array(src, "MELODY_MS")
    if len(hz) != len(ms):
        sys.exit(f"length mismatch: {len(hz)} notes, {len(ms)} durations")
    notes = sum(1 for f in hz if f > 0)
    print(f"entries: {len(hz)} (notes: {notes}, rests: {len(hz) - notes})")
    print(f"total melody length: {sum(ms)} ms per loop")
    print(f"loops in the 10 s cap: {10000 / sum(ms):.2f}")


if __name__ == "__main__":
    main()
