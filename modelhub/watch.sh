#!/usr/bin/env bash
# Every 5 min (modelhub-watch.timer): check 9Router, the model hub and the chat portal.
# Telegram only when something changes state (down, back up, Open WebUI killed for memory),
# so a long outage sends one message, not one every 5 minutes.
set -uo pipefail
state_dir="${MODELHUB_STATE:-$HOME/.local/state/modelhub}"
mkdir -p "$state_dir"
state="$state_dir/watch.state"
touch "$state"

up() {  # any HTTP answer below 500 counts: 9Router replies 401 without a key and that is fine
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$1")
  [ "$code" != 000 ] && [ "$code" -lt 500 ]
}
check() {  # check <name> <ok?>
  local name=$1 now=$2 before
  before=$(grep -m1 "^$name=" "$state" | cut -d= -f2-)
  if [ "$now" != "${before:-up}" ]; then
    if [ "$now" = up ]; then tg-notify "✅ $name kembali normal"; else tg-notify "⚠️ $name: $now"; fi
  fi
  grep -v "^$name=" "$state" > "$state.tmp"; echo "$name=$now" >> "$state.tmp"; mv "$state.tmp" "$state"
}

up http://127.0.0.1:20128/v1/models && r=up || r="9Router tidak merespons (port 20128)"
check 9router "$r"
up http://127.0.0.1:8095/ && r=up || r="Model Hub mati. Cek: journalctl -u modelhub"
check modelhub "$r"
up http://127.0.0.1:3010/health && r=up || r="portal chat (Open WebUI) tidak merespons. Cek: docker logs open-webui"
check portal "$r"

# a container restart with OOMKilled set means the 900 MB limit was hit
restarts=$(docker inspect -f '{{.RestartCount}} {{.State.OOMKilled}}' open-webui 2>/dev/null || echo "? ?")
last=$(grep -m1 '^restarts=' "$state" | cut -d= -f2-)
if [ -n "$last" ] && [ "$restarts" != "$last" ] && [ "${restarts#* }" = true ]; then
  tg-notify "⚠️ Open WebUI dimatikan karena kehabisan memori (limit 900 MB) lalu restart. Cek: docker stats open-webui"
fi
grep -v '^restarts=' "$state" > "$state.tmp"; echo "restarts=$restarts" >> "$state.tmp"; mv "$state.tmp" "$state"
