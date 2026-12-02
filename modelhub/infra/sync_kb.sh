#!/usr/bin/env bash
# Push the Obsidian KB notes into the Arka Infra model. Run on the laptop after editing ~/vault/20-Areas/KB.
set -euo pipefail
KB="$HOME/vault/20-Areas/KB"
HERE="$(dirname "$(readlink -f "$0")")"
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
for f in "$KB"/*.md; do printf '\n\n===== %s =====\n\n' "$(basename "$f" .md)"; cat "$f"; done > "$TMP"
if grep -qiE '(api[_-]?key|token|password|secret)[[:space:]]*[:=][[:space:]]*[^[:space:]&]{8,}' "$TMP"; then
  echo "KB looks like it contains a secret; not uploading" >&2; exit 1
fi
scp -q "$TMP" agent-vps:/tmp/arka-kb.md
scp -q "$HERE/setup_infra.py" agent-vps:hermes_automation/modelhub/infra/setup_infra.py
ssh agent-vps 'cd ~/hermes_automation/modelhub/infra && python3 setup_infra.py /tmp/arka-kb.md; rm -f /tmp/arka-kb.md'
