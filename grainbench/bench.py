#!/usr/bin/env python3
"""grainbench: measure how many bytes AV1 film grain synthesis saves.

Encodes the input twice with 10-bit SVT-AV1 (via ffmpeg): once as a baseline,
once with film grain synthesis (film-grain=<N>:film-grain-denoise=1), then
compares the output sizes.

Quality is deliberately NOT scored with VMAF: it penalises synthesized grain
and misleads. Judge quality by visual A/B at matched bitrate.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from fractions import Fraction

ENCODER = "libsvtav1"
PIX_FMT = "yuv420p10le"
DEFAULT_CRF = 32
DEFAULT_PRESET = 8
DEFAULT_GRAIN = 8
DEFAULT_SEGMENT_SECONDS = 4
QUALITY_NOTE = (
    "Note: VMAF is not computed because it misleads on grain synthesis. "
    "Judge quality by visual A/B at matched bitrate."
)


class BenchError(Exception):
    """A user-facing error with a clear message."""


def check_tools():
    """Fail early and clearly if ffmpeg, ffprobe or libsvtav1 are missing."""
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise BenchError(f"{tool} not found on PATH. Install ffmpeg.")
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        capture_output=True, text=True, check=False,
    )
    if ENCODER not in proc.stdout:
        raise BenchError(
            f"ffmpeg has no {ENCODER} encoder. On Fedora, install an ffmpeg "
            "build with SVT-AV1 (for example ffmpeg from RPM Fusion: "
            "'sudo dnf install ffmpeg --allowerasing')."
        )


def detect_fps(path):
    """Return the video frame rate of `path` as a Fraction, via ffprobe."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=r_frame_rate", "-of", "json", path],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise BenchError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    streams = json.loads(proc.stdout).get("streams", [])
    if not streams:
        raise BenchError(f"no video stream found in {path}")
    fps = Fraction(streams[0]["r_frame_rate"])
    if fps <= 0:
        raise BenchError(f"could not determine frame rate of {path}")
    return fps


def compute_gop(fps, segment_seconds):
    """GOP length in frames: fps x segment_seconds, rounded."""
    return max(1, round(float(fps) * segment_seconds))


def build_command(src, dst, crf, preset, gop, grain):
    """Build the ffmpeg command. grain=None gives the baseline encode."""
    params = [f"keyint={gop}", "scd=0"]
    if grain is not None:
        params += [f"film-grain={grain}", "film-grain-denoise=1"]
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
        "-map", "0:v:0", "-an",
        "-c:v", ENCODER, "-crf", str(crf), "-preset", str(preset),
        "-g", str(gop), "-pix_fmt", PIX_FMT,
        "-svtav1-params", ":".join(params),
        dst,
    ]


def run_encode(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise BenchError(f"ffmpeg failed:\n{proc.stderr.strip()}")


def compare(baseline_bytes, grain_bytes):
    saved = baseline_bytes - grain_bytes
    percent = (saved / baseline_bytes * 100.0) if baseline_bytes else 0.0
    return saved, percent


def run_bench(args):
    check_tools()
    if not os.path.isfile(args.input):
        raise BenchError(f"input not found: {args.input}")
    os.makedirs(args.output_dir, exist_ok=True)

    stem = os.path.splitext(os.path.basename(args.input))[0]
    baseline_path = os.path.join(args.output_dir, f"{stem}.baseline.mp4")
    grain_path = os.path.join(args.output_dir, f"{stem}.grain{args.grain}.mp4")

    fps = detect_fps(args.input)
    gop = compute_gop(fps, args.segment_seconds)

    run_encode(build_command(args.input, baseline_path, args.crf,
                             args.preset, gop, None))
    run_encode(build_command(args.input, grain_path, args.crf,
                             args.preset, gop, args.grain))

    baseline_bytes = os.path.getsize(baseline_path)
    grain_bytes = os.path.getsize(grain_path)
    saved, percent = compare(baseline_bytes, grain_bytes)
    return {
        "input": args.input,
        "fps": float(fps),
        "gop_frames": gop,
        "segment_seconds": args.segment_seconds,
        "crf": args.crf,
        "preset": args.preset,
        "grain": args.grain,
        "baseline": {"path": baseline_path, "bytes": baseline_bytes},
        "grain_synthesis": {"path": grain_path, "bytes": grain_bytes},
        "bytes_saved": saved,
        "percent_saved": round(percent, 2),
        "note": QUALITY_NOTE,
    }


def print_report(result):
    print(f"input:            {result['input']}")
    print(f"fps / GOP:        {result['fps']:.3f} / {result['gop_frames']} frames "
          f"({result['segment_seconds']} s segments, scd=0)")
    print(f"crf / preset:     {result['crf']} / {result['preset']}")
    print(f"baseline:         {result['baseline']['bytes']} bytes  "
          f"({result['baseline']['path']})")
    print(f"film-grain={result['grain']}:    "
          f"{result['grain_synthesis']['bytes']} bytes  "
          f"({result['grain_synthesis']['path']})")
    print(f"saved:            {result['bytes_saved']} bytes "
          f"({result['percent_saved']:.2f}%)")
    print(result["note"])


def build_parser():
    p = argparse.ArgumentParser(
        prog="grainbench",
        description="Measure AV1 film grain synthesis savings with two "
                    "10-bit SVT-AV1 encodes.",
    )
    p.add_argument("--input", required=True, help="input video file")
    p.add_argument("--output-dir", default=os.environ.get("GRAINBENCH_OUT", "."),
                   help="directory for the two encodes "
                        "(env GRAINBENCH_OUT, default: current directory)")
    p.add_argument("--crf", type=int, default=DEFAULT_CRF,
                   help=f"SVT-AV1 CRF (default {DEFAULT_CRF})")
    p.add_argument("--preset", type=int, default=DEFAULT_PRESET,
                   help=f"SVT-AV1 preset (default {DEFAULT_PRESET})")
    p.add_argument("--grain", type=int, default=DEFAULT_GRAIN,
                   help=f"film-grain level (default {DEFAULT_GRAIN})")
    p.add_argument("--segment-seconds", type=float,
                   default=DEFAULT_SEGMENT_SECONDS,
                   help=f"target segment length; GOP = fps x this "
                        f"(default {DEFAULT_SEGMENT_SECONDS})")
    p.add_argument("--json", action="store_true",
                   help="print the result as JSON")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = run_bench(args)
    except BenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_report(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
