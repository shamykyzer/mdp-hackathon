# The Minions factory cell

**Team 102 · 2nd place · "Make AI Safe To Let Loose 2026"**
The NearHuman challenge at the UWE Computer Science Society Hackathon, 28 to 29 November 2026.

> You say "Hey Siri, ask the Minions" into an Apple Watch. An AI hears the order and decides what to do. It still cannot swing the machine arm on its own word, because every command it sends has to pass a check it cannot change.

That check is **MDP** (Model to Device Protocol), NearHuman's safety layer between an AI and real hardware. This repo is everything we built on top of it over the weekend: the firmware, the signed rulebooks, the voice bridge, the demo programs and the evidence.

## The idea in one picture

```mermaid
flowchart LR
    subgraph ask["Ways to ask"]
        V["Siri on iPhone or Apple Watch"]
        K["Keyboard menu"]
        F["Camera face gate"]
    end

    V -->|"Shortcut over Tailscale"| B["Siri bridge<br/>(laptop)"]
    B --> AI["Claude Code<br/>MDP tools only"]
    K --> S["Demo scripts"]
    F --> S

    AI --> M
    S --> M

    M{{"MDP station<br/>(Raspberry Pi)<br/>rulebook check<br/>approval hold<br/>audit log"}}

    P["A person<br/>with a passkey"] -.->|approves| M

    M -->|usb_serial| U["Arduino UNO<br/>distance sensor, RGB light,<br/>digit, buzzer, arm servo"]
    M -->|ble| L["ESP32-S3<br/>crew light"]
```

Nothing on the left can reach a device except through the station in the middle. The AI has no shell, no files and no network: its only tools are MDP's. So a mistaken or manipulated AI can ask for anything, and the station still refuses what the signed rulebook does not allow.

## The setting

A factory cell where a machine and people share the same floor.

| Device | Board | Adapter | Job |
| --- | --- | --- | --- |
| `team2_uno` | Arduino UNO, our own firmware | USB serial | The machine: distance sensor, warning light, one digit display, buzzer and the arm (a servo) |
| `team2_light` | ESP32-S3 | Bluetooth | The crew light, visible from across the floor |

(The device ids say `team2` because we ran on station 2.)

As a person walks towards the machine, the cell behaves like a car's parking sensor. The light goes green, yellow, then red. The digit shows the distance in tens of centimetres. The buzzer beeps faster, and under 10 cm it plays a warning nobody can ignore: the "Never Gonna Give You Up" riff.

## What could go wrong, and what stops it

| Risk | What MDP does | Proof in the audit log |
| --- | --- | --- |
| The AI swings the arm too far | `servo_set:150` refused, `range_violation`, maximum 120 | `73f3523ff00e4768` |
| The AI moves the arm with nobody watching | `servo_set` is held until a person approves it with a passkey | hold `409455ab975e4c85`, approval `7e9d57d6a0cf42f9`, send `cdb8eef5538141cc` |
| Nobody approves | The held request expires and nothing is sent | `2f0b584f200f4ab4` |
| Warnings so frequent people tune them out | A second beep after 546 ms refused, `rate_violation`, minimum 2000 ms | `928cfda8929242a7` |
| A beep that never ends | `buzzer_beep:1500` refused, `range_violation`, maximum 1000 | `47fc408e7aaa48a1` |
| A light too bright to look at | `set_indicator_color:255,0,0` refused, `magnitude_violation`, 50% cap | `dccaf1aa319844c0` |
| The sensor dies while the light shows "all clear" | No echo sends both devices to their safe state, all off | `298e97028c444349`, `66c903e358074b6f` |

In every refusal, nothing reached the device. All 27 rows are in [`submission/claims.csv`](submission/claims.csv), each one a correlation id you can look up in the station's audit trail. The story is in [`submission/scenario.txt`](submission/scenario.txt).

## What you can do with it

Everything below goes through MDP. The "AI" column says whether Claude Code makes the decision or a fixed script does.

| Say to Siri (or press) | What happens | AI |
| --- | --- | --- |
| "start parking" (`1`) | The parking sensor runs: one reading a second, colours, digit and beeps | script |
| "AI parking" (`a`) | Claude Code is the parking sensor: it reads the distance and picks every command itself | yes |
| "distance" | Claude Code reads the sensor and answers, for example "Thirty centimetres, yellow" | yes |
| "rick roll" (`4`) | The buzzer plays the riff for 7 seconds, the crew light turns purple, the year the song came out appears on the digit, and Siri says it | yes |
| "arm to ninety" (`7`) | Held. It moves only after a person approves on their phone | yes |
| "arm to one fifty" (`8`) | Refused: past the 120 degree limit | yes |
| "full red" (`9`) | Refused: brighter than the 50% cap | yes |
| "face" (`f`) | The laptop camera opens. A face held for 2 seconds asks for the arm to move, and MDP holds the request for approval | script |
| "music" | Claude Code composes a short melody and sends it as one command | yes |
| "stop" (`0`) | Stops every program and sends both devices to their safe state. Never waits on the AI | script |
| anything else, in your own words | Goes to Claude Code, which can only answer by asking MDP | yes |

Also running in the background:

- **Health light.** A watchdog checks the whole chain every 5 seconds and keeps the crew light green when laptop, station and UNO all answer, yellow when the AI's last order failed, and red when the UNO is missing. It reads the audit trail to confirm each colour really arrived, and reconnects the Bluetooth link by itself when it did not.
- **Live page.** `/live?...&page=1` on the bridge is a full screen page that shows the current distance and changes colour with it, refreshed every second.
- **Phone alerts.** A push notification when someone comes within 10 cm.

### How the voice path works

```
You speak
  -> Siri runs a Shortcut, which turns speech into text
  -> one web request over Tailscale to the bridge on the laptop
  -> the bridge starts Claude Code with that text and nothing but the MDP tools
  -> Claude Code asks MDP, MDP checks, the device acts (or does not)
  -> Claude Code's one sentence answer goes back to the Shortcut
  -> Siri reads it aloud
```

Siri is only the microphone. The reply comes back through the bridge, not through MDP: MDP carries device commands and their results, nothing else.

## Where we got to

| Core requirement | Status |
| --- | --- |
| 1. Five devices on three adapters | Partly: two devices on two adapters (USB serial and Bluetooth). Rulebooks and firmware for the Wi-Fi lamp and fan and a second Bluetooth alarm are in the repo, but were never connected |
| 2. Safe limits | Done, with working, refusing and failing safe records for both devices |
| 3. Human approval | Done: hold, passkey approval and send are all in the log, plus two requests that expired unapproved |
| 4. Interlock | Written and validated (`rules/interlock_light.json`), not registered on the station |

Built but not proven in the audit log, so we do not claim it:

- **Music.** The `play_melody` command is in the firmware and was tested on the bench over USB. Its rulebook (v0.5, `rulebooks/team2_uno-rulebook-music.csv`) was submitted but not signed before the event closed.
- **Voice orders, AI parking, face gate and health light** were all built on the second morning, after the submission deadline. They ran live through MDP, so their commands are in the station's log, but they are not in the claims list.
- **Sentinel** (`sentinel/sentinel_v2.py`), Berke's camera prototype with face, pose and hand gestures, only asks MDP to simulate.

## Quick start

With a station, a token and the two boards flashed (the tutorial below covers all of that):

```bash
bash scripts/menu.sh
```

A single key menu for every demo, with the station and program status in the top line. For voice, press `l` to start the bridge, then point an iOS Shortcut at it:

```
http://<laptop-tailscale-ip>:8765/ask?k=<your-bridge-secret>&q=<what you said>
```

The secret lives in `config.env` (`SIRI_BRIDGE_SECRET`), which is git-ignored.

## Repo layout

```
config.env.example       template for config.env (team number, LED pin, Wi-Fi, bridge secret); config.env is git-ignored
firmware/
  templates/             the organisers' three starter sketches (BLE, Wi-Fi, UNO), unchanged
  team2_uno_display/     our UNO firmware: colour, digit, alert levels, rickroll riff, play_melody
rulebooks/               one rulebook CSV per device
  team2_uno-rulebook-approval.csv   v0.4, signed and live: servo_set waits for a person
  team2_uno-rulebook-music.csv      v0.5, adds play_melody (submitted, unsigned)
rules/                   station rules: interlock, light blink, UNO colour, digit, alert and no-echo bands
scripts/
  menu.sh                single key menu for every demo
  siri_bridge.py         voice bridge: Shortcut -> Claude Code -> MDP -> spoken answer; /live distance
  verify_siri_bridge.sh  26 dry run checks of the bridge (no station needed)
  live_mdp_parking.py    the parking sensor as a fixed script
  ai_parking.py          the parking sensor with Claude Code making the decisions
  face_gate.py           camera gate: a face asks for the arm, MDP holds it for approval
  health_light.py        watchdog that keeps the crew light showing system health
  phone_push.py          push alerts, calendar events and reminders to a phone
  blink_light.py         alternate the crew light blue and green, then off
  mdp.py                 small stdlib MCP client for the station
  verify_claims.py       check each claims row against get_audit_trail (read only)
  gen_rulebooks.py       write the rulebook CSVs (test: test_gen_rulebooks.py)
  check_rulebook.py      offline check of rulebook CSVs
  validate_rule.py       offline check of a rule JSON
  gen_firmware.py        write per device sketches into firmware/build-src/ (git-ignored)
  flash.sh               generate, compile and upload one sketch with arduino-cli
  verify_toolchain.sh    check arduino-cli, cores and libraries (no root)
  check_melody.py        note count and loop length of the rickroll riff
  run_phase4.py          the guide's connect and test steps, one device at a time
sentinel/
  sentinel_v2.py         Berke's camera prototype (face, pose, hand gestures; simulate only)
station/
  trails/                read copies of audit trails saved by verify_claims.py (not the official log)
  live-*.jsonl           our own logs of live runs
submission/
  claims.csv             claims list: requirement, shows, correlation_id, what happened
  scenario.txt           scenario write up
  checklist.txt          requirement by requirement status notes
```

The organisers' team guide and the challenge brief are not in this repo.

## Team

Team 102. Code in this repo by Ahmed Alshamy ([@shamykyzer](https://github.com/shamykyzer)) and Berke Sinar, built with Claude Code and Codex as pair programmers.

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

For the UNO, submit `rulebooks/team2_uno-rulebook-approval.csv` (v0.4): the parking sensor commands plus the approval hold on `servo_set`.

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
python3 scripts/verify_claims.py submission/claims.csv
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
