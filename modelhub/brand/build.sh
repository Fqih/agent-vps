#!/usr/bin/env bash
# Render the Arka icon set from favicon.svg (needs ImageMagick). Run on the laptop, commit the output.
# Filenames match Open WebUI's /app/build/static assets, which open-webui.sh bind-mounts over.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
png() { magick -background none -density 768 favicon.svg -resize "$1x$1" "$2"; }
png 512 favicon.png
png 512 logo.png
png 96 favicon-96x96.png
png 180 apple-touch-icon.png
png 192 web-app-manifest-192x192.png
png 512 web-app-manifest-512x512.png
png 256 splash.png
png 256 splash-dark.png
magick -background none -density 384 favicon.svg -define icon:auto-resize=48,32,16 favicon.ico
