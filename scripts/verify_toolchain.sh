#!/usr/bin/env bash
# Zero-privilege check of the Arduino toolchain the MDP starters need.
# Prints PASS/FAIL per item; exits 1 if anything failed.
set -uo pipefail

fails=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; fails=$((fails + 1)); }

cli=$(command -v arduino-cli || true)
[[ -n "$cli" ]] || cli="$HOME/.local/bin/arduino-cli"
if [[ -x "$cli" ]]; then
  pass "arduino-cli: $("$cli" version 2>&1)"
else
  fail "arduino-cli not found on PATH or in ~/.local/bin"
  echo "1 or more checks failed"; exit 1
fi

cores=$("$cli" core list 2>&1)
libs=$("$cli" lib list 2>&1)

esp=$(awk '$1=="esp32:esp32"{print $2}' <<<"$cores")
if [[ "$esp" == "3.3.13" ]]; then
  pass "core esp32:esp32 is 3.3.13"
elif [[ -n "$esp" ]]; then
  fail "core esp32:esp32 is $esp, need exactly 3.3.13 (not 4.0, it breaks Bluetooth)"
else
  fail "core esp32:esp32 not installed (need 3.3.13)"
fi

avr=$(awk '$1=="arduino:avr"{print $2}' <<<"$cores")
if [[ -n "$avr" ]]; then pass "core arduino:avr $avr"; else fail "core arduino:avr not installed"; fi

check_lib() {
  local name=$1 ver
  ver=$(awk -v n="$name" 'index($0, n" ")==1 {sub("^" n " +", ""); split($0, a, " "); print a[1]}' <<<"$libs")
  if [[ -n "$ver" ]]; then pass "library $name $ver"; else fail "library $name not installed"; fi
}
check_lib "Adafruit NeoPixel"
check_lib "ESP32Servo"
# Arduino IDE 2 bundles Servo; arduino-cli needs it installed for the UNO sketch.
check_lib "Servo"

if [[ $fails -eq 0 ]]; then echo "all checks passed"; else echo "$fails check(s) failed"; exit 1; fi
