#!/usr/bin/env bash
# (Re)create the Cloudflare Tunnel that publishes the chat portal as chat.faqihhakim.tech. Run on agent-vps.
# The tunnel dials out to Cloudflare, so no port is opened on the VPS. Only the portal goes through it:
# the public hostname (Zero Trust > Networks > Tunnels) maps chat.faqihhakim.tech to http://localhost:3010,
# and a Cloudflare Access app on that hostname must exist first, so nobody reaches the login page without
# an allowed email. Model Hub and the 9Router dashboard stay tailnet only.
# ~/.config/cloudflared.env (600) holds TUNNEL_TOKEN, copied from the tunnel's install command.
set -euo pipefail
TAG="${1:-2026.11.2}"
ENV="$HOME/.config/cloudflared.env"
[ -s "$ENV" ] || { echo "missing $ENV with TUNNEL_TOKEN=..."; exit 1; }
sudo docker pull -q "cloudflare/cloudflared:$TAG"
sudo docker rm -f cloudflared 2>/dev/null || true
sudo docker run -d --name cloudflared --restart unless-stopped --network host --memory 96m \
  --env-file "$ENV" "cloudflare/cloudflared:$TAG" tunnel --no-autoupdate run
