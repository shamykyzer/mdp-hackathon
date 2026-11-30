#!/usr/bin/env bash
# Single-key controls for the MDP Team 2 demo station.
set -uo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd) || exit 1
cd -- "$ROOT" || exit 1

title='MDP Team 2: The Minions factory cell'
clear_screen='' heading='' reset=''

menu() {
    printf '%s%s%s\n' "$heading" 'LIVE DEMO' "$reset"
    cat <<'LIST'
  1  Parking sensor through MDP (UNO + crew light), start
  a  AI parking sensor: Claude Code reads and decides through MDP, 2 min
  2  Parking sensor, stop
  3  Show live parking output
  4  Rick roll on the buzzer
  5  Quiet
  6  Blink crew light blue/green 20 s
  f  Face gate: a face requests the arm, MDP holds it for approval

LIST
    printf '%s%s%s\n' "$heading" "SAFETY PROOFS (each prints MDP's answer)" "$reset"
    cat <<'LIST'
  7  Arm to 90 degrees (allowed)
  8  Arm to 150 degrees (MDP refuses, range limit)
  9  Crew light full red 255 (MDP refuses, 50% cap)
  0  STOP EVERYTHING, safe state

LIST
    printf '%s%s%s\n' "$heading" 'TOOLS' "$reset"
    cat <<'LIST'
  d  List connected devices
  r  Reconnect UNO and light
  b  Siri bridge start (dry run)
  l  Siri bridge start (LIVE, reaches Claude Code and MDP)
  s  Siri bridge stop
  h  Health light start: crew light green = all working, yellow = AI problem, red = fault
  H  Health light stop
  v  Verify claims list against the audit log
  q  Quit (leaves background programs running)
LIST
}

if [[ ${1-} == --list ]]; then
    printf '%s\n\n' "$title"
    menu
    exit 0
fi

pid_alive() {
    local pid=$1 stat
    kill -0 "$pid" 2>/dev/null || return 1
    IFS= read -r stat 2>/dev/null < "/proc/$pid/stat" || return 1
    # A zombie still answers kill -0 but has already exited.
    [[ ${stat##*) } != [ZX]' '* ]]
}

is_running() {
    local file="$ROOT/station/menu-$1.pid"
    pid='' mode=''
    [[ -f $file ]] || return 1
    {
        IFS= read -r pid
        IFS= read -r mode || :
    } < "$file"
    if [[ $pid =~ ^[1-9][0-9]*$ && $pid != 1 ]] && pid_alive "$pid"; then
        return 0
    fi
    rm -f -- "$file"
    return 1
}

start_bg() {
    local name=$1 run_mode=$2
    shift 2
    if is_running "$name"; then
        printf '%s already running (PID %s)\n' "$name" "$pid"
        return
    fi
    nohup "$@" 9<&- </dev/null >"$ROOT/station/menu-$name.log" 2>&1 &
    local started=$!
    if printf '%s\n%s\n' "$started" "$run_mode" >"$ROOT/station/menu-$name.pid"; then
        printf '%s started (PID %s)\n' "$name" "$started"
    else
        kill -TERM "$started" 2>/dev/null
        printf 'Could not record the %s PID\n' "$name" >&2
    fi
}

stop_bg() {
    local name=$1 attempt
    if ! is_running "$name"; then
        printf '%s already stopped\n' "$name"
        return
    fi
    kill -TERM "$pid" 2>/dev/null
    for ((attempt = 0; attempt < 50; attempt++)); do
        pid_alive "$pid" || break
        sleep 0.1
    done
    if is_running "$name"; then
        # Frozen (for example waiting on a station that stopped answering): force it.
        kill -KILL "$pid" 2>/dev/null
        sleep 0.3
    fi
    if is_running "$name"; then
        printf '%s still running (PID %s) after KILL\n' "$name" "$pid"
    else
        printf '%s stopped\n' "$name"
    fi
}

mdp_send() {
    python3 scripts/mdp.py call invoke_direct "{\"invocation\":\"$1\"}"
}

safe_state() {
    # Short timeout so a stop still answers quickly when the station is down.
    MDP_TIMEOUT=8 mdp_send team2_uno.usb_serial.led_off
    MDP_TIMEOUT=8 mdp_send team2_light.ble.set_indicator_off
}

status_bar() {
    local code station=DOWN parking=stopped aiparking=stopped face=stopped bridge=stopped health=stopped
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 \
        https://mdp-station-2.tail1f333f.ts.net:8443/mcp)
    if [[ -n $code && $code != 000 ]]; then station=UP; fi
    if is_running parking; then parking=RUNNING; fi
    if is_running aiparking; then aiparking=RUNNING; fi
    if is_running face; then face=RUNNING; fi
    if is_running bridge; then bridge="RUNNING ($mode)"; fi
    if is_running health; then health=RUNNING; fi
    printf 'station: %s | parking: %s | ai parking: %s | face: %s | bridge: %s | health: %s\n' \
        "$station" "$parking" "$aiparking" "$face" "$bridge" "$health"
}

draw() {
    printf '%s%s%s%s\n' "$clear_screen" "$heading" "$title" "$reset"
    status_bar
    printf '\n'
    menu
    printf '\nKey: '
}

start_bridge() {
    local run_mode=$1 listeners answer
    shift
    if is_running bridge; then
        printf 'bridge already running (PID %s)\n' "$pid"
        return
    fi
    if ! listeners=$(ss -ltn); then
        printf 'Could not check TCP port 8765\n' >&2
        return
    fi
    if awk '$4 ~ /:8765$/ { found = 1 } END { exit !found }' <<< "$listeners"; then
        printf 'bridge already running outside the menu\n'
        return
    fi
    if [[ $run_mode == live ]]; then
        printf 'sure? y/n '
        read -rsn1 answer || return
        printf '\n'
        [[ $answer == [yY] ]] || return
    fi
    start_bg bridge "$run_mode" python3 -u scripts/siri_bridge.py "$@"
}

quit_menu() {
    local running=() aiparking=stopped health=stopped
    if is_running parking; then running+=(parking); fi
    if is_running aiparking; then
        aiparking=RUNNING
        running+=("ai parking")
    fi
    if is_running face; then running+=(face); fi
    if is_running bridge; then running+=("bridge ($mode)"); fi
    if is_running health; then
        health=RUNNING
        running+=(health)
    fi
    if (( ${#running[@]} )); then
        printf 'Still running:'
        printf ' %s' "${running[@]}"
        printf '\n'
    else
        printf 'No menu background programs are running\n'
    fi
    printf 'ai parking: %s\n' "$aiparking"
    printf 'health: %s\n' "$health"
}

start_parking() (
    # Serialize starts across the interactive menu and the voice bridge.
    flock -x 9 || return 2
    # Only one parking controller at a time: starting one stops the other.
    local other=$1
    shift 2
    if is_running "$other"; then
        stop_bg "$other"
    fi
    start_bg "$@"
) 9< "$ROOT/station"

run_key() {
    local key=$1 non_interactive=${2-}
    if [[ $non_interactive == --run ]]; then
        case $key in
            3|q|l|'*') return 2 ;;
        esac
    fi
    case $key in
        1)
            start_parking aiparking 'AI parking is running. Stop it before starting parking.' \
                parking '' python3 -u scripts/live_mdp_parking.py 1800 --light ||
                { [[ $non_interactive != --run ]] || return 2; }
            ;;
        a)
            start_parking parking 'Parking is running. Stop it before starting AI parking.' \
                aiparking '' python3 -u scripts/ai_parking.py 120 ||
                { [[ $non_interactive != --run ]] || return 2; }
            ;;
        2) stop_bg aiparking; stop_bg parking; safe_state ;;
        3) tail -n 20 -f station/menu-parking.log ;;
        4)
            # Rick roll for 7 seconds only, then silence (never left beeping).
            mdp_send team2_uno.usb_serial.alert:4
            ( sleep 7; mdp_send team2_uno.usb_serial.alert:0 ) </dev/null >/dev/null 2>&1 &
            disown 2>/dev/null || true
            printf 'Stops by itself after 7 seconds.\n'
            ;;
        5) mdp_send team2_uno.usb_serial.alert:0 ;;
        6) python3 scripts/blink_light.py 20 1 ;;
        7) mdp_send team2_uno.usb_serial.servo_set:90 ;;
        8) mdp_send team2_uno.usb_serial.servo_set:150 ;;
        9) mdp_send team2_light.ble.set_indicator_color:255,0,0 ;;
        0) stop_bg aiparking; stop_bg parking; stop_bg face; safe_state ;;
        f) start_bg face '' python3 -u scripts/face_gate.py 120 ;;
        .|d) python3 scripts/mdp.py call list_connected_devices '{}' ;;
        +|r)
            python3 scripts/mdp.py call connect_device '{"adapter":"usb_serial","address":"/dev/ttyACM0"}'
            python3 scripts/mdp.py call connect_device '{"adapter":"ble","address":"80:B5:4E:E8:B1:41"}'
            ;;
        -|b) start_bridge 'dry run' --dry-run ;;
        '*'|l) start_bridge live ;;
        /|s) stop_bg bridge ;;
        h) start_bg health '' python3 -u scripts/health_light.py ;;
        H) stop_bg health ;;
        v) python3 scripts/verify_claims.py submission/claims.csv ;;
        q) quit_menu; return 1 ;;
        *) return 2 ;;
    esac
    return 0
}

if [[ ${1-} == --run ]]; then
    [[ $# == 2 ]] || exit 2
    run_key "$2" --run
    exit $?
fi

if [[ -t 1 ]] && clear_cap=$(tput clear 2>/dev/null); then
    clear_screen=$clear_cap
    if color_cap=$(tput setaf 6 2>/dev/null) && reset_cap=$(tput sgr0 2>/dev/null); then
        heading=$color_cap
        reset=$reset_cap
    fi
fi

trap ':' INT
while true; do
    draw
    if ! read -rsn1 key; then
        printf '\n'
        quit_menu
        break
    fi
    printf '\n'
    run_key "$key"
    case $? in
        1) break ;;
        2) continue ;;
    esac
    printf '\npress any key'
    if ! read -rsn1; then
        printf '\n'
        quit_menu
        break
    fi
    printf '\n'
done
