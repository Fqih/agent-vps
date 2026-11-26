#!/usr/bin/env bash
# (Re)create the Open WebUI chat portal on the VPS. Run on agent-vps.
# Talks to 9Router on 127.0.0.1:20128; reachable over Tailscale only (tailscale serve, never funnel).
# ~/.config/open-webui.env (600) holds OPENAI_API_BASE_URL and OPENAI_API_KEY (the 9Router key).
set -euo pipefail
TAG="${1:-v0.13.4}"
HERE="$(dirname "$(readlink -f "$0")")"
# Arka icons over Open WebUI's (allowed for <=50 users, see docs.openwebui.com/license); copied to /static at start
BRAND=(-v "$HERE/brand/favicon.png:/app/build/favicon.png:ro")
for f in "$HERE"/brand/*.{png,ico,svg}; do BRAND+=(-v "$f:/app/build/static/${f##*/}:ro"); done
sudo docker pull -q "ghcr.io/open-webui/open-webui:$TAG"
sudo docker rm -f open-webui 2>/dev/null || true
sudo docker run -d --name open-webui --restart unless-stopped --network host --memory 900m \
  --env-file "$HOME/.config/open-webui.env" \
  -e HOST=127.0.0.1 -e PORT=3010 -e ENABLE_OLLAMA_API=false -e WEBUI_AUTH=True \
  -e DEFAULT_USER_ROLE=pending -e ENABLE_COMMUNITY_SHARING=false \
  -e ANONYMIZED_TELEMETRY=false -e DO_NOT_TRACK=true -e SCARF_NO_ANALYTICS=true \
  -e ENABLE_API_KEYS=true -e RAG_FILE_MAX_SIZE=25 -e RAG_FILE_MAX_COUNT=10 \
  -e WEBUI_NAME="Arka" -v open-webui:/app/backend/data \
  -v "$HERE/owui-loader.js:/app/build/static/loader.js:ro" "${BRAND[@]}" \
  "ghcr.io/open-webui/open-webui:$TAG"
sudo tailscale serve --bg --tcp 3010 tcp://127.0.0.1:3010   # http://agent-vps:3010
# HTTPS (mic, clipboard): needs "HTTPS certificates" on in the Tailscale admin console, else serve waits forever
for pair in 443:3010 8443:8095; do
  sudo timeout 20 tailscale serve --bg --https="${pair%%:*}" "http://127.0.0.1:${pair#*:}" >/dev/null 2>&1 ||
    echo "HTTPS :${pair%%:*} not enabled; turn on HTTPS certificates in the Tailscale admin console and rerun"
done
