#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
pid=
cleanup() {
    if [[ -n "$pid" ]]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    python3 -c 'import shutil, sys; shutil.rmtree(sys.argv[1])' "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

secret=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
printf 'SIRI_BRIDGE_SECRET=%s\n' "$secret" > "$tmp/config.env"
SIRI_BRIDGE_CONFIG="$tmp/config.env" SIRI_BRIDGE_LOG_DIR="$tmp" \
    python3 "$root/scripts/siri_bridge.py" --dry-run --host 127.0.0.1 --port 8799 \
    > "$tmp/server.log" 2>&1 &
pid=$!
url=http://127.0.0.1:8799/ask

for ((attempt = 0; attempt < 50; attempt++)); do
    if grep -q '^Listening at ' "$tmp/server.log"; then
        break
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
        break
    fi
    sleep 0.1
done
if ! grep -q '^Listening at ' "$tmp/server.log"; then
    printf 'FAIL server startup\n'
    cat "$tmp/server.log"
    exit 1
fi

failed=0
check() {
    local label=$1 expected_status=$2 expected_body=$3 request_url=$4 status
    shift 4
    if status=$(curl --noproxy '*' --silent --show-error --max-time 5 \
        --output "$tmp/body" --write-out '%{http_code}' "$@" "$request_url") &&
        [[ "$status" == "$expected_status" ]] &&
        { if [[ -z "$expected_body" ]]; then
              [[ ! -s "$tmp/body" ]]
          else
              grep -Fq -- "$expected_body" "$tmp/body"
          fi; }; then
        printf 'PASS %s\n' "$label"
    else
        printf 'FAIL %s (expected HTTP %s, got %s)\n' "$label" "$expected_status" "$status"
        failed=1
    fi
}

check 'wrong secret' 403 'forbidden' "$url" -H 'X-Bridge-Secret: wrong' --data 'hello'
check 'empty body' 400 'invalid or empty text' "$url" -H "X-Bridge-Secret: $secret" --data ''
check 'good request' 200 'Dry run: I heard hello' "$url" -H "X-Bridge-Secret: $secret" --data 'hello'
check 'GET with header and no text' 400 'invalid or empty text' "$url" -H "X-Bridge-Secret: $secret"
check 'GET with query' 200 'Dry run: I heard hello' "$url?k=$secret&q=hello"
check 'GET with rick roll' 200 'Dry run: menu key 4.' "$url?k=$secret&q=rick%20roll"
check 'GET with stop everything' 200 'Dry run: menu key 0.' "$url?k=$secret&q=Stop%20everything."
check 'GET with seven' 200 'Dry run: menu key 7.' "$url?k=$secret&q=seven"
check 'GET with face' 200 'Dry run: menu key f.' "$url?k=$secret&q=face"
check 'GET with AI parking' 200 'Dry run: menu key a.' "$url?k=$secret&q=ai%20parking"
check 'GET with wrong secret' 403 'forbidden' "$url?k=wrong&q=hello"
check 'GET with no text' 400 'invalid or empty text' "$url?k=$secret"
check 'GET other path' 404 'not found' "${url%/ask}/other"

live_url="${url%/ask}/live"
check 'live with wrong secret' 403 'forbidden' "$live_url?k=wrong"
check 'live green' 200 'Green, all clear.' "$live_url?k=$secret"
check 'live repeated green' 200 '' "$live_url?k=$secret"
check 'live yellow' 200 'Yellow, 40 centimetres.' "$live_url?k=$secret"
check 'live repeated yellow' 200 '' "$live_url?k=$secret"
check 'live red' 200 'Red, 15 centimetres.' "$live_url?k=$secret"
check 'live repeated red' 200 '' "$live_url?k=$secret"
check 'live danger' 200 'Danger, 7 centimetres.' "$live_url?k=$secret"
check 'live forced repeated danger' 200 'Danger, 7 centimetres.' "$live_url?all=1" -H "X-Bridge-Secret: $secret"
check 'live forced no echo' 200 'Nothing in range.' "$live_url?all=1" -H "X-Bridge-Secret: $secret"
check 'live forced green' 200 'Green, all clear.' "$live_url?all=1" -H "X-Bridge-Secret: $secret"
check 'live forced green after cycle wraps' 200 'Green, all clear.' "$live_url?all=1" -H "X-Bridge-Secret: $secret"

log_files=("$tmp"/siri-*.jsonl)
if grep -F -- "$secret" "${log_files[@]}" > /dev/null; then
    printf 'FAIL test secret appears in the log\n'
    failed=1
elif [[ $? -eq 1 ]] && grep -Fq -- '[redacted]' "${log_files[@]}"; then
    printf 'PASS log redaction\n'
else
    printf 'FAIL could not verify log redaction\n'
    failed=1
fi
exit "$failed"
