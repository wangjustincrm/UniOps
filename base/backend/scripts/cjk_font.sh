#!/usr/bin/env bash
# The CJK font a PDF embeds (uniops_base/pdf.py): WenQuanYi Zen Hei, from Debian's own package (fonts-wqy-zenhei,
# GPLv2 with the font embedding exception: embedding it in a document is allowed). Fetched once by a throwaway
# python:3.12-slim container (as root there, for apt) into base/backend/.fonts/ (git-ignored), owned by the caller.
# Prints the folder. The test and serve containers mount it read-only and get PDF_CJK_FONT.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)/.fonts"
FILE="wqy-zenhei.ttc"
if [ ! -s "$DIR/$FILE" ]; then
  mkdir -p "$DIR"
  echo "[cjk_font] fetching fonts-wqy-zenhei (once)" >&2
  docker run --rm -e DEBIAN_FRONTEND=noninteractive -v "$DIR:/out" python:3.12-slim sh -c \
    "apt-get update -qq >/dev/null && apt-get install -y -qq --no-install-recommends fonts-wqy-zenhei >/dev/null \
     && cp /usr/share/fonts/truetype/wqy/$FILE /out/$FILE && chown $(id -u):$(id -g) /out/$FILE" >&2
fi
echo "$DIR"
