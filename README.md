# MDP hackathon, team 2

## What this is

This is our entry for "Make AI Safe To Let Loose 2026", the NearHuman challenge at the UWE Computer Science Society Hackathon (28 to 29 November 2026). MDP sits between an AI and real devices: it checks every command against a signed rulebook, refuses anything outside the limits, and logs every decision in an audit log. Our scenario is proximity safety on a factory floor: as a person gets closer to a machine, a sensor station warns them louder and brighter, and MDP keeps every device inside its limits.

## What we built

### Devices

Five devices, one rulebook each, in `rulebooks/`. Limits are copied from the rulebook `constraints` columns.

| Device id | Board | Adapter | Job in the scenario | Limits (from the rulebook) |
| --- | --- | --- | --- | --- |
| `team2_uno` | Arduino UNO, our firmware `team2_uno_display` | USB (`usb_serial`) | Distance sensor, warning light, digit, beeper, actuator servo | `servo_set` angle 0 to 120; `buzzer_beep` ms 0 to 1000, at most every 2000 ms; `set_color` r, g, b each 0 to 1, at most every 1000 ms; `show_digit` 0 to 9; `alert` level 0 to 4, at most every 500 ms |
| `team2_light` | ESP32-S3, BLE starter | Bluetooth (`ble`) | Restart light | `set_indicator_color` at most 50% of 255. v0.2 adds `human_confirmation` |
| `team2_alarm` | ESP32-S3, BLE starter | Bluetooth (`ble`) | Warning beacon, interlocked to the UNO sensor | `set_indicator_color` at most 30% of 255 |
| `team2_lamp` | ESP32-S3, Wi-Fi starter | Wi-Fi (`wifi`) | Work light | `set_indicator_color` at most 80% of 255, at most every 2000 ms |
| `team2_fan` | ESP32-S3, Wi-Fi starter | Wi-Fi (`wifi`) | Extractor fan (shown as an LED) | `set_indicator_color` at most 60% of 255, at most every 3000 ms |

Every device has a safe state: `led_off` on the UNO (RGB LED, display and buzzer off, alert level 0), `set_indicator_off` on the ESP32 boards. Every action is `low` or `medium` risk, because MDP refuses anything higher on a board we built.

### UNO parking sensor

The UNO only reports `distance_cm` once a second. It never picks a colour, digit or beep level itself. Today `scripts/live_mdp_parking.py` reads the distance through MDP and sends each command through MDP, so every one is checked against the rulebook and logged. The same bands are written as station rules in `rules/uno_*.json`, ready for the desk to register.

| Distance | RGB colour (`set_color`) | Digit (`show_digit`) | Alert level (`alert`) | Light colour with `--light` |
| --- | --- | --- | --- | --- |
| 0 (no echo) | all off (`led_off`, the safe state) | off | 0 | off (`set_indicator_off`) |
| 1 to 9 cm | red `1,0,0` | 0 | 4: "Never Gonna Give You Up" riff | red `100,0,0` |
| 10 to 19 cm | red `1,0,0` | 1 | 3: a 60 ms beep every 200 ms | red `100,0,0` |
| 20 to 34 cm | yellow `1,1,0` | 2 or 3 | 2: a beep every 500 ms | yellow `100,100,0` |
| 35 to 49 cm | yellow `1,1,0` | 3 or 4 | 1: a beep every 1000 ms | yellow `100,100,0` |
| 50 cm or more | green `0,1,0` | distance in tens of cm, 5 to 9 (capped at 9) | 0: silent | green `0,100,0` |

Beeps are 2000 Hz. Level 4 loops the chorus riff (16 notes, 4610 ms per loop, from `scripts/check_melody.py`). Safety cap in the firmware: if level 4 runs for more than 10 s with no new `alert` command, the board drops itself to level 3. The light colours stay under the light's 50% cap (127).

### Core requirements

| # | Requirement | Status |
| --- | --- | --- |
| 1 | Five devices on at least three adapters | Partly. `team2_uno` (USB) and `team2_light` (Bluetooth) are connected through MDP. `team2_lamp` and `team2_fan` (Wi-Fi) and `team2_alarm` (Bluetooth): not done yet |
| 2 | Safe limits | Partly. Working and refusing records for `team2_uno` and `team2_light` are in `submission/claims-draft.csv`. Lamp, fan and alarm: not done yet |
| 3 | Human approval | Not done yet. The rulebook is written (`team2_light-rulebook-approval.csv`, v0.2) |
| 4 | Interlock | Not done yet. The rule is written and validated (`rules/interlock.json`), but the station exposes no rule-registration tool, so the organisers' desk has to register it |

The claims list has 15 rows, each checked against the station audit trail with `scripts/verify_claims.py`. Refusals in it include:

- `team2_uno servo_set:150`: `range_violation` (max 120)
- `team2_uno buzzer_beep:500` repeated after 546 ms: `rate_violation` (min 2000 ms)
- `team2_uno buzzer_beep:1500`: `range_violation` (max 1000)
- `team2_uno set_color:0,1,0` 961 ms after the last one: `rate_violation` (min 1000 ms)
- `team2_light set_indicator_color:255,0,0`: `magnitude_violation` (cap 127.5)

In each case nothing was sent to the device.

## Repo layout

```
config.env.example       template for config.env (team number, LED pin, Wi-Fi); config.env is git-ignored
firmware/
  templates/             the organisers' three starter sketches (BLE, Wi-Fi, UNO), unchanged
  team2_uno_display/     our UNO firmware: colour, digit, alert levels, melody
rulebooks/               one rulebook CSV per device (plus the v0.2 light and the UNO display variants)
rules/                   station rules: interlock, light blink, UNO colour, digit, alert and no-echo bands
scripts/
  gen_rulebooks.py       write the rulebook CSVs for TEAM from config.env
  test_gen_rulebooks.py  check the generator against the organisers' guide rows
  check_rulebook.py      offline check of rulebook CSVs (header, JSON, limits, risk)
  validate_rule.py       offline check of a rule JSON against the station rule schema and rulebooks
  gen_firmware.py        write per-device sketches into firmware/build-src/ (git-ignored)
  flash.sh               generate, compile and upload one sketch with arduino-cli
  verify_toolchain.sh    check arduino-cli, cores and libraries (no root)
  extract_templates.py   pull the starter sketches out of the organisers' guide
  check_melody.py        note count and loop length of the level 4 melody
  mdp.py                 small stdlib MCP client for the station
  run_phase4.py          the guide's connect and test steps, one device at a time
  live_mdp_uno.py        parking sensor on the v0.1 UNO contract (LED and beep)
  live_mdp_parking.py    full parking sensor on the v0.3 UNO contract
  blink_light.py         alternate team2_light blue and green, then off
  verify_claims.py       check each claims row against get_audit_trail (read only)
station/
  tool-schemas.json      the station's MCP tool list
  rule-schema.json       the station's get_rule_schema output
  trails/                read copies of audit trails saved by verify_claims.py (not the official log)
  live-*.jsonl           our own logs of each live run
  audit-snapshot-*.json  a read copy of the audit trail
submission/
  claims-draft.csv       claims list: requirement, shows, correlation_id, what happened
  scenario-draft.txt     scenario write-up (factory floor)
  checklist.txt          requirement by requirement status notes
```

The organisers' team guide and the challenge brief are not in this repo.

## Tutorial: set up from scratch on Linux

### 1. Reach your station

1. Install Tailscale and sign in (`tailscale up`). Installing it needs root.
2. Accept the share invitation from the MDP desk in your own Tailscale account.
3. The desk gives you the station address, `mdp-station-N.<tailnet>.ts.net`. Open `https://mdp-station-N.<tailnet>.ts.net` in a browser. This is the approval page.
4. Ask the desk for your token and a passkey invitation, then enrol a passkey on the approval page.

### 2. Install arduino-cli without sudo

```bash
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | BINDIR=~/.local/bin sh
export PATH="$HOME/.local/bin:$PATH"

arduino-cli config init
arduino-cli config add board_manager.additional_urls \
  https://espressif.github.io/arduino-esp32/package_esp32_index.json
arduino-cli core update-index
arduino-cli core install esp32:esp32@3.3.13   # exactly 3.3.13: 4.0 breaks Bluetooth
arduino-cli core install arduino:avr
arduino-cli lib install "Adafruit NeoPixel" ESP32Servo Servo

bash scripts/verify_toolchain.sh   # PASS or FAIL per item
```

The esp32 core is large. Check free space first (see Troubleshooting).

### 3. Serial port access

Your user must be in the `dialout` group to flash boards. This needs root once, then log out and back in:

```bash
sudo usermod -aG dialout "$USER"
```

`flash.sh` checks the port and stops with a hint if you cannot write to it.

### 4. Config

```bash
cp config.env.example config.env
chmod 600 config.env
```

Edit `config.env`: set `TEAM` to your team number, `LED_PIN` to 38 (board v1.1) or 48 (v1.0), and the Wi-Fi network the desk gives you. `LED_PIN_<TARGET>` (for example `LED_PIN_FAN=48`) overrides the pin for one board. Never commit `config.env`.

### 5. Generate rulebooks and firmware

```bash
python3 scripts/gen_rulebooks.py          # writes the seven CSVs into rulebooks/
python3 scripts/check_rulebook.py rulebooks/*.csv
python3 scripts/gen_firmware.py all       # writes firmware/build-src/ (holds the Wi-Fi password)
```

`test_gen_rulebooks.py` and `extract_templates.py` need the organisers' guide saved locally as `docs/mdp-team-guide.md`.

### 6. Wire the UNO

From the header of `firmware/team2_uno_display/team2_uno_display.ino`:

| Part | UNO pin |
| --- | --- |
| RGB LED red, green, blue | 2, 3, 4 (on = HIGH) |
| Buzzer | 5 (buzzer minus to GND) |
| HC-SR04 distance sensor | TRIG 6, ECHO 7, VCC 5V, GND |
| 7-segment A, B, C, D, E, F, G, DP | 8, 9, 10, 11, 12, 13, A0, A1 (segment on = HIGH) |
| Button | A2 to GND (internal pull-up) |
| Servo | signal A3, red 5V, brown or black GND |

Pin 13 is segment F, so this sketch does not copy the LED to the on-board LED.

### 7. Flash each board

```bash
scripts/flash.sh uno_display /dev/ttyACM0   # our UNO firmware (or "uno" for the plain starter)
scripts/flash.sh light /dev/ttyUSB0         # ESP32 over Bluetooth
scripts/flash.sh alarm /dev/ttyUSB0
scripts/flash.sh lamp /dev/ttyUSB0          # ESP32 over Wi-Fi; saves the address to firmware/addresses/lamp.txt
scripts/flash.sh fan /dev/ttyUSB0
scripts/flash.sh uno_display --compile-only # compile without a board
```

Plug in one ESP32 at a time and use the USB-C port labelled UART. Pick board "ESP32S3 Dev Module" if you use the IDE instead. Build output goes to `$BUILD_ROOT` (default `/data/tmp/mdp-build`) and `$TMPDIR` (default `/data/tmp`); set both to a folder you own if that path does not exist.

### 8. Get the rulebooks signed

1. Open `https://mdp-station-N.<tailnet>.ts.net/rulebook`.
2. Paste or upload each CSV, add the board's entry (`usb_serial=/dev/ttyACM0`, `ble=AA:BB:CC:DD:EE:FF` or `wifi=<ip>:3333`), and press **Send to the desk**.
3. Wait until the page shows **signed**. It is live about 1 minute later. The approval page's **Contracts** tab lists what the station holds.
4. Hand the UNO to the desk to plug into the station's USB port.

For the UNO parking sensor, submit `rulebooks/team2_uno-rulebook-display.csv` (v0.3).

### 9. Connect your AI

```bash
claude mcp add --transport http mdp https://mdp-station-N.<tailnet>.ts.net:8443/mcp --header "Authorization: Bearer <your token>"
```

Our scripts use `scripts/mdp.py`, which reads the token from the user-scope entry in `~/.claude.json` (`mcpServers.mdp`). Add `--scope user` to the command above so the scripts can find it. Point the scripts at your station with:

```bash
export MDP_URL=https://mdp-station-N.<tailnet>.ts.net:8443/mcp
python3 scripts/mdp.py call list_connected_devices '{}'
```

An empty list is fine. A `401` means the token is missing, wrong or expired.

### 10. Connect devices and run the tests

Ask your AI to call `scan`, then `connect_device` with the adapter and address. The approval page's Activity shows `device.contract_resolved`. Or use the runner (it prints each call and stops at the first unexpected result):

```bash
python3 scripts/run_phase4.py uno --team 2 --dry-run          # print the planned calls only
python3 scripts/run_phase4.py uno --team 2 --port /dev/ttyACM0
python3 scripts/run_phase4.py light --team 2 --ble AA:BB:CC:DD:EE:FF
python3 scripts/run_phase4.py lamp --team 2                   # address from firmware/addresses/lamp.txt
```

Subcommands: `lamp`, `fan`, `light`, `alarm`, `uno`, `approval`, `interlock`, `offline`. Pass `--team`: the default is 101.

## Usage

Run every script from the repo root (the live scripts write to `station/`).

### Parking sensor through MDP

```bash
python3 scripts/live_mdp_parking.py 120 --light
```

Arguments: `[seconds]` (default 120) and `--light` to mirror the colour on `team2_light`. Once a second it calls `pull_telemetry distance_cm`, and only when the band changes it sends `alert`, `set_color` and `show_digit` with `invoke_direct`. It stops early if the signed contract has no `alert` capability (the contract is still v0.1). It ends with `led_off` and logs every call to `station/live-parking-<time>.jsonl`.

### Blink the light

```bash
python3 scripts/blink_light.py 20 1
```

Arguments: `[seconds]` (default 20) and `[interval_s]` (default 1.0). It alternates `0,0,100` and `0,100,0`, then sends `set_indicator_off`.

### Verify the claims list

```bash
python3 scripts/verify_claims.py submission/claims-draft.csv
```

For each row it calls `get_audit_trail` (read only) and checks the records match the "shows" column: `working` needs `actuation.dispatched`, `refusing` needs `actuation.denied` with the named error and nothing dispatched. It saves read copies to `station/trails/`. Exit 0 if every row passes.

### Validate a rule before it goes to the desk

```bash
$ python3 scripts/validate_rule.py rules/interlock.json
note: execution.on_start[0]: team2_alarm.ble.set_indicator_color:70,0,0 within 30% cap (max 76.5)
note: execution.on_stop[0]: set_indicator_off is the safe state of team2_alarm
VALID
```

Use `--rulebook <csv>` to check against a variant, for example `--rulebook rulebooks/team2_uno-rulebook-display.csv rules/uno_alert_4.json`.

### Check rulebooks

```bash
$ python3 scripts/check_rulebook.py rulebooks/team2_uno-rulebook-display.csv
PASS rulebooks/team2_uno-rulebook-display.csv
```

It checks the 11-column header, one data row, the JSON columns, exactly one safe state, the limit fields, risk at most `medium` and the device id characters. It exits non-zero if any file fails.

## Troubleshooting

These are the problems we hit.

| Problem | What we saw | Fix |
| --- | --- | --- |
| Disk full | The esp32 core install failed | The core is large. Check `df -h`, free space, or move arduino-cli data with `arduino-cli config set directories.data <path>` |
| Charge-only USB-C cable | No serial port appears when the ESP32 is plugged in | Use a data cable |
| Wrong ESP32 port | Upload fails or no port | Use the USB-C port labelled UART. If it sticks on "Connecting...", hold BOOT, tap RST, release BOOT |
| Which port is which | Boards show different names | ESP32 boards (CP2102N USB chip) show as `/dev/ttyUSB0`. The UNO shows as `/dev/ttyACM0` |
| UNO reflashed by another sketch | The UNO answered at 9600 baud and MDP got no `DEVICE_ID` | MDP talks at 38400. Reflash with `scripts/flash.sh uno_display /dev/ttyACM0` |
| Sensor on unexpected pins | No distance readings | We found the real pins with a pin scan, then set them in the firmware |
| New rulebook version not used | Old capabilities, new ones refused | After the desk signs a new version, call `disconnect_device` then `connect_device` so the station loads the new contract |
| Station clock behind real time | Audit timestamps do not match the laptop clock | Match records by correlation id, not by time |
| Token expired | `401` from every call | Get a new token from the desk, then `claude mcp remove mdp` and add it again |

## Safety notes

- Every device action goes through MDP. No script talks to a board directly once it is flashed.
- The audit log is the evidence. Never edit it. `station/trails/` holds read copies only.
- The AI cannot sign rulebooks. Only the organisers' desk signs them, and any change breaks the signature.
- Never commit `config.env`, a token, or generated firmware in `firmware/build-src/` (it holds the Wi-Fi password).
