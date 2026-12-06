#!/bin/sh
# Renders carousel.html to slides/bolo-1.png ... bolo-7.png (1080 x 1350) with headless Chrome,
# then joins them into bolo-carousel.pdf, the file LinkedIn takes as a document post.
# Usage: sh docs/submission/linkedin-carousel/render.sh
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
chrome="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
mkdir -p "$here/slides"
for n in 1 2 3 4 5 6 7; do
  "$chrome" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=1 \
    --window-size=1080,1350 --virtual-time-budget=3000 \
    --screenshot="$here/slides/bolo-$n.png" "file://$here/carousel.html?s=$n" >/dev/null 2>&1
done
cd "$here"
uv run -q --with pillow python -c '
from PIL import Image
ims = [Image.open(f"slides/bolo-{n}.png").convert("RGB") for n in range(1, 8)]
ims[0].save("bolo-carousel.pdf", save_all=True, append_images=ims[1:], resolution=72.0)
'
ls slides bolo-carousel.pdf
