#!/usr/bin/env python3
"""Extract the three starter sketches verbatim from docs/mdp-team-guide.md.

Each sketch is the ```cpp block that follows its "**mdp_starter_<name>.ino**"
heading in the "Starter firmware code" section. The only change made to the
guide text is unescaping &lt; &gt; &amp; (if present).

Writes firmware/templates/<sketch>/<sketch>.ino and then re-reads each file
to check it against the guide text.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs" / "mdp-team-guide.md"
OUT = ROOT / "firmware" / "templates"
SKETCHES = ["mdp_starter_ble", "mdp_starter_wifi", "mdp_starter_uno"]


def unescape(text: str) -> str:
    # Only the three entities the guide uses; &amp; last so "&amp;lt;" -> "&lt;".
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def code_block(lines: list[str], sketch: str) -> list[str]:
    marker = f"**{sketch}.ino**"
    starts = [i for i, l in enumerate(lines) if l.startswith(marker)]
    if len(starts) != 1:
        sys.exit(f"ERROR: heading {marker!r} found {len(starts)} times, expected 1")
    i = starts[0] + 1
    while i < len(lines) and lines[i].strip() == "":
        i += 1
    if i >= len(lines) or lines[i].strip() != "```cpp":
        sys.exit(f"ERROR: no ```cpp block right after {marker!r}")
    body_start = i + 1
    for j in range(body_start, len(lines)):
        if lines[j].strip() == "```":
            return lines[body_start:j]
    sys.exit(f"ERROR: unterminated code block for {marker!r}")


def main() -> None:
    raw = GUIDE.read_text(encoding="utf-8")
    lines = raw.split("\n")
    for sketch in SKETCHES:
        body = code_block(lines, sketch)
        text = unescape("\n".join(body)) + "\n"
        dest = OUT / sketch / f"{sketch}.ino"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        # Check: file equals the guide's block with only unescaping applied.
        written = dest.read_text(encoding="utf-8").split("\n")[:-1]
        expected = [unescape(l) for l in body]
        if written != expected:
            sys.exit(f"ERROR: {dest} differs from the guide text")
        changed = sum(1 for a, b in zip(body, written) if a != b)
        print(f"{dest.relative_to(ROOT)}: {len(written)} lines, "
              f"{changed} lines changed by unescaping")


if __name__ == "__main__":
    main()
