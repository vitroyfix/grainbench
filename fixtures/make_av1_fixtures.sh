#!/usr/bin/env bash
# Generate two short synthetic clips into fixtures/out/ (override with OUT_DIR).
#
#   grainy.mp4  testsrc2 plus the ffmpeg noise filter
#   clean.mp4   testsrc2 only
#
# NOTE: synthetic noise is not real film grain. These clips test the tooling,
# not the real savings you would see on a grainy film source.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${OUT_DIR:-$HERE/out}"
SIZE="${SIZE:-480x270}"
RATE="${RATE:-24}"
DURATION="${DURATION:-8}"

command -v ffmpeg >/dev/null || { echo "ffmpeg not found" >&2; exit 1; }
mkdir -p "$OUT_DIR"

SRC="testsrc2=size=$SIZE:rate=$RATE:duration=$DURATION"
ENC=(-c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p -an)

ffmpeg -hide_banner -loglevel error -y -f lavfi -i "$SRC"   -vf "noise=alls=14:allf=t+u" "${ENC[@]}" "$OUT_DIR/grainy.mp4"
ffmpeg -hide_banner -loglevel error -y -f lavfi -i "$SRC"   "${ENC[@]}" "$OUT_DIR/clean.mp4"

ls -l "$OUT_DIR/grainy.mp4" "$OUT_DIR/clean.mp4"
