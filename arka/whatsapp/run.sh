#!/usr/bin/env bash
# (Re)build and start the Arka WhatsApp bot on agent-vps. Pairing state lives in ~/arka-wa/auth.
# ~/.config/arka/wa.env (600): BOT_NUMBER, OWNER_NUMBER, ARKA_KEY (a 9Router key made for this bot).
# First run: `sudo docker logs -f arka-wa` shows the pairing code.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
mkdir -p "$HOME/arka-wa/auth"
sudo chown 1000:1000 "$HOME/arka-wa/auth"   # uid of the image's node user
sudo docker build -q -t arka-wa .
sudo docker rm -f arka-wa 2>/dev/null || true
sudo docker run -d --name arka-wa --restart unless-stopped --network host --memory 200m \
  --env-file "$HOME/.config/arka/wa.env" -v "$HOME/arka-wa/auth:/data/auth" arka-wa
