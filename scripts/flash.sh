#!/usr/bin/env bash
# Regenerate, compile and upload one MDP starter sketch to one board.
# Usage: scripts/flash.sh <lamp|fan|light|alarm|uno|uno_display> <port>
#        scripts/flash.sh <lamp|fan|light|alarm|uno|uno_display> --compile-only
# e.g.   scripts/flash.sh light /dev/ttyUSB0
# Needs no root. If the port is not writable, you need the dialout group.
# Build output goes under $BUILD_ROOT (default /data/tmp/mdp-build), not the repo.
# For lamp and fan, the board address is written to firmware/addresses/<target>.txt.
set -euo pipefail

targets="lamp|fan|light|alarm|uno|uno_display"
usage() {
  echo "usage: $0 <$targets> <port>" >&2
  echo "       $0 <$targets> --compile-only" >&2
  exit 2
}
[[ $# -eq 2 ]] || usage
target=$1
compile_only=0
port=""
if [[ "$2" == --compile-only ]]; then
  compile_only=1
else
  port=$2
fi

case "$target" in
  lamp|fan)    sketch=mdp_starter_wifi; fqbn=esp32:esp32:esp32s3 ;;
  light|alarm) sketch=mdp_starter_ble;  fqbn=esp32:esp32:esp32s3 ;;
  uno)         sketch=mdp_starter_uno;  fqbn=arduino:avr:uno ;;
  uno_display) sketch=team2_uno_display; fqbn=arduino:avr:uno ;;
  *) usage ;;
esac

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cli=$(command -v arduino-cli || true)
[[ -n "$cli" ]] || cli="$HOME/.local/bin/arduino-cli"
[[ -x "$cli" ]] || { echo "flash: arduino-cli not found" >&2; exit 1; }

# Check the port before spending time on a compile.
if [[ $compile_only -eq 0 ]]; then
  if [[ ! -e "$port" ]]; then
    echo "flash: port $port does not exist. Plug the board in and check 'arduino-cli board list'." >&2
    exit 1
  fi
  if [[ ! -r "$port" || ! -w "$port" ]]; then
    echo "flash: $port is not readable and writable by $(id -un)." >&2
    echo "flash: you need to be in the dialout group (then log out and back in). Not changing it here." >&2
    exit 1
  fi
fi

src="$root/firmware/build-src/$target/$sketch"
build_root=${BUILD_ROOT:-/data/tmp/mdp-build}
build_dir="$build_root/$target"
export TMPDIR=${TMPDIR:-/data/tmp}
mkdir -p "$build_dir" "$TMPDIR"
monitor_secs=${MONITOR_SECS:-60}

echo "== generating $target ($sketch) from config.env"
python3 -I "$root/scripts/gen_firmware.py" "$target"

echo "== compiling $target for $fqbn (build output in $build_dir)"
"$cli" compile --fqbn "$fqbn" --build-path "$build_dir" "$src"

if [[ $compile_only -eq 1 ]]; then
  echo "== done (compile only)"
  exit 0
fi

echo "== uploading to $port"
if ! "$cli" upload --fqbn "$fqbn" -p "$port" --input-dir "$build_dir" "$src"; then
  echo "flash: upload to $port failed." >&2
  if [[ "$target" != uno && "$target" != uno_display ]]; then
    echo "hint: if it sticks on \"Connecting...\", hold BOOT, tap RST, release BOOT, then run this again." >&2
    echo "hint: use the USB-C port labelled UART." >&2
  else
    echo "hint: close any serial monitor holding $port, press RST on the UNO, then run this again." >&2
  fi
  exit 1
fi

if [[ "$target" == lamp || "$target" == fan ]]; then
  ready_re='MDP starter \(Wi-Fi\) ready as [A-Za-z0-9_]+ at [0-9.]+:3333'
  echo "== reading serial at 115200 for up to ${monitor_secs}s, waiting for the ready line"
  log=$(mktemp)
  trap 'rm -f "$log"' EXIT
  # The monitor never exits on its own; timeout ends it. Exit 124 is expected.
  timeout "$monitor_secs" "$cli" monitor -p "$port" -c baudrate=115200 >"$log" 2>&1 &
  mon=$!
  ready=""
  while kill -0 "$mon" 2>/dev/null; do
    ready=$(grep -a -m1 -E "$ready_re" "$log" || true)
    [[ -n "$ready" ]] && break
    sleep 1
  done
  kill "$mon" 2>/dev/null || true
  wait "$mon" 2>/dev/null || true
  [[ -n "$ready" ]] || ready=$(grep -a -m1 -E "$ready_re" "$log" || true)
  if [[ -z "$ready" ]]; then
    echo "flash: no ready line within ${monitor_secs}s. Serial output was:" >&2
    tail -n 20 "$log" >&2
    echo "flash: check WIFI_SSID and WIFI_PASSWORD in config.env (the board blinks amber while joining)." >&2
    exit 1
  fi
  echo "$ready"
  addr=$(grep -oE '[0-9.]+:3333' <<<"$ready")
  mkdir -p "$root/firmware/addresses"
  echo "$addr" >"$root/firmware/addresses/$target.txt"
  echo "board address: $addr (saved to firmware/addresses/$target.txt)"
fi

echo "== done"
