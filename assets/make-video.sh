#!/usr/bin/env bash
# Render the slide deck into a narrated MP4: chromium screenshots -> ffmpeg slideshow.
# Usage: ./make-video.sh <slides.html> <subtitles.srt> <out.mp4>
set -euo pipefail

SLIDES="${1:?slides html}"
SRT="${2:?subtitles}"
OUT="${3:?output mp4}"
# The Playwright-bundled ffmpeg is a minimal build (VP9 only, no concat demuxer, no subtitle
# filter), so prefer the static build in ~/.local/bin and fall back to whatever is on PATH.
FFMPEG="${FFMPEG:-}"
if [ -z "$FFMPEG" ]; then
  for c in /home/belen/.local/bin/ffmpeg /home/belen/.cache/ms-playwright/ffmpeg-1013/ffmpeg-linux "$(command -v ffmpeg || true)"; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    # No pipe here: under `set -o pipefail` a `| grep -q` closes the stream early and makes
    # ffmpeg exit non-zero, which would reject a perfectly good binary.
    encs="$("$c" -hide_banner -encoders 2>/dev/null || true)"
    case "$encs" in *libx264*) FFMPEG="$c"; break ;; esac
  done
fi
[ -n "$FFMPEG" ] || { echo "no ffmpeg with libx264 found" >&2; exit 1; }
CHROMIUM="${CHROMIUM:-/usr/bin/chromium}"
SLIDE_COUNT="${SLIDE_COUNT:-7}"
DUR="${DUR:-10}"          # seconds per slide
W=1280; H=720

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

for i in $(seq 0 $((SLIDE_COUNT - 1))); do
  "$CHROMIUM" --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --window-size=${W},${H} --virtual-time-budget=4000 \
    --screenshot="$WORK/$(printf '%02d' "$i").png" \
    "file://$(realpath "$SLIDES")?slide=$i" >/dev/null 2>&1
  [ -s "$WORK/$(printf '%02d' "$i").png" ] || { echo "slide $i failed to render" >&2; exit 1; }
done

# One concat entry per frame, each held DUR seconds, then burn the subtitles in.
: > "$WORK/list.txt"
for i in $(seq 0 $((SLIDE_COUNT - 1))); do
  printf "file '%s/%02d.png'\nduration %s\n" "$WORK" "$i" "$DUR" >> "$WORK/list.txt"
done
printf "file '%s/%02d.png'\n" "$WORK" $((SLIDE_COUNT - 1)) >> "$WORK/list.txt"

# Captions are rendered into the slides, so the video reads with the sound off; the .srt is
# kept as a sidecar so YouTube can be given a real caption track.
"$FFMPEG" -y -f concat -safe 0 -i "$WORK/list.txt" \
  -r 30 -c:v libx264 -preset medium -crf 23 -pix_fmt yuv420p -movflags +faststart "$OUT" >/dev/null 2>&1

test -s "$OUT" && echo "wrote $OUT ($(stat -c%s "$OUT") bytes, $((SLIDE_COUNT * DUR))s)"
