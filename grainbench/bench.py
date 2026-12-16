#!/usr/bin/env python3
"""grainbench: measure how many bytes AV1 film grain synthesis saves.

Encodes the input twice with 10-bit SVT-AV1 (via ffmpeg): once as a baseline,
once with film grain synthesis (film-grain=<N>:film-grain-denoise=1), then
compares the output sizes.

Quality is deliberately NOT scored with VMAF: it penalises synthesized grain
and misleads. Judge quality by visual A/B at matched bitrate.

Exit status: 0 success, 1 runtime failure (missing tool, ffmpeg error),
2 usage or validation error (including refusing to overwrite), 130 interrupted.
"""

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from fractions import Fraction

try:
    from grainbench import __version__
except ImportError:  # pragma: no cover - run as a loose script
    __version__ = "unknown"

ENCODER = "libsvtav1"
PIX_FMT = "yuv420p10le"
DEFAULT_CRF = 32
DEFAULT_PRESET = 8
DEFAULT_GRAIN = 8
DEFAULT_GRAIN_DENOISE = 1
DEFAULT_SEGMENT_SECONDS = 4
CRF_RANGE = (0, 63)
GRAIN_RANGE = (0, 50)
GRAIN_WARN_THRESHOLD = 15
FALLBACK_PRESET_RANGE = (0, 13)
STDERR_TAIL_LINES = 15
COLOR_FIELDS = (
    "pix_fmt",
    "color_range",
    "color_space",
    "color_primaries",
    "color_transfer",
)
COLOR_FLAG_MAP = (
    ("color_range", "-color_range"),
    ("color_space", "-colorspace"),
    ("color_primaries", "-color_primaries"),
    ("color_transfer", "-color_trc"),
)
QUALITY_NOTE = (
    "Note: VMAF is not computed because it misleads on grain synthesis. "
    "Judge quality by visual A/B at matched bitrate."
)


class BenchError(Exception):
    """A runtime failure with a clear message (exit status 1)."""


class UsageError(Exception):
    """A usage or validation error (exit status 2)."""


def stderr_tail(text, lines=STDERR_TAIL_LINES):
    """Last few meaningful stderr lines; encoder banner noise is dropped."""
    kept = [ln for ln in text.splitlines()
            if ln.strip() and not ln.startswith("Svt[info]")]
    return "\n".join(kept[-lines:])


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


def detect_preset_range():
    """Preset range the installed encoder reports, else the fallback range."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-h", f"encoder={ENCODER}"],
        capture_output=True, text=True, check=False,
    )
    match = re.search(r"-preset\b.*\(from (-?\d+) to (-?\d+)\)", proc.stdout)
    if match:
        return int(match.group(1)), int(match.group(2))
    return FALLBACK_PRESET_RANGE


def check_range(name, value, low, high, source=""):
    if not low <= value <= high:
        raise UsageError(f"{name} {value} is outside {low}-{high}{source}")


def parse_grain_sweep(spec):
    """Parse a comma-separated list of unique grain levels in GRAIN_RANGE."""
    parts = [p.strip() for p in spec.split(",")]
    if not parts or any(not p for p in parts):
        raise UsageError(
            f"--grain-sweep {spec!r} must be a comma-separated list of integers")
    levels = []
    seen = set()
    for part in parts:
        try:
            val = int(part)
        except ValueError:
            raise UsageError(
                f"--grain-sweep value {part!r} is not an integer")
        check_range("--grain-sweep", val, *GRAIN_RANGE)
        if val in seen:
            raise UsageError(f"--grain-sweep contains duplicate level {val}")
        seen.add(val)
        levels.append(val)
    return levels


def resolve_levels(args):
    """Return (is_sweep, list_of_grain_levels)."""
    if args.grain_sweep is not None:
        return True, parse_grain_sweep(args.grain_sweep)
    level = DEFAULT_GRAIN if args.grain is None else args.grain
    check_range("--grain", level, *GRAIN_RANGE)
    return False, [level]


def validate_args(args, preset_range):
    """Reject out-of-range values with a one-line message."""
    check_range("--crf", args.crf, *CRF_RANGE)
    check_range("--preset", args.preset, *preset_range,
                f" (range reported by the installed {ENCODER})"
                if preset_range != FALLBACK_PRESET_RANGE else "")
    resolve_levels(args)
    if not (math.isfinite(args.segment_seconds) and args.segment_seconds > 0):
        raise UsageError(
            f"--segment-seconds {args.segment_seconds} must be greater than 0")
    if args.target_mbps is not None and not (
            math.isfinite(args.target_mbps) and args.target_mbps > 0):
        raise UsageError(
            f"--target-mbps {args.target_mbps} must be greater than 0")
    if args.start is not None and not (
            math.isfinite(args.start) and args.start >= 0):
        raise UsageError(f"--start {args.start} must be >= 0")
    if args.duration is not None and not (
            math.isfinite(args.duration) and args.duration > 0):
        raise UsageError(f"--duration {args.duration} must be greater than 0")


def probe_path(path):
    """Path form safe to hand to ffmpeg/ffprobe: never starts with '-'."""
    return path if not path.startswith("-") else os.path.join(".", path)


def detect_fps(path):
    """Return the video frame rate of `path` as a Fraction, via ffprobe."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=r_frame_rate", "-of", "json",
         "-i", probe_path(path)],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise BenchError(
            f"ffprobe failed on {path}: {stderr_tail(proc.stderr)}")
    streams = json.loads(proc.stdout).get("streams", [])
    if not streams:
        raise BenchError(f"no video stream found in {path}")
    try:
        fps = Fraction(streams[0].get("r_frame_rate", ""))
    except (ZeroDivisionError, ValueError):
        raise BenchError(
            f"could not determine frame rate of {path} "
            f"(ffprobe reported {streams[0].get('r_frame_rate')!r})")
    if fps <= 0:
        raise BenchError(f"could not determine frame rate of {path}")
    return fps


def compute_gop(fps, segment_seconds):
    """GOP length in frames: fps x segment_seconds, rounded."""
    return max(1, round(float(fps) * segment_seconds))


def build_command(src, dst, crf, preset, gop, grain,
                  grain_denoise=DEFAULT_GRAIN_DENOISE,
                  start=None, duration=None, color=None):
    """Build the ffmpeg command. grain=None gives the baseline encode.

    `scd=0` is kept as harmless: SVT-AV1 does not insert keyframes at scene
    changes either way; segment alignment comes from the GOP length.
    """
    params = [f"keyint={gop}", "scd=0"]
    if grain is not None:
        params += [f"film-grain={grain}", f"film-grain-denoise={grain_denoise}"]
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:g}"]
    cmd += ["-i", probe_path(src)]
    if duration is not None:
        cmd += ["-t", f"{duration:g}"]
    cmd += [
        "-map", "0:v:0", "-an",
        "-c:v", ENCODER, "-crf", str(crf), "-preset", str(preset),
        "-g", str(gop), "-pix_fmt", PIX_FMT,
    ]
    if color:
        for field, flag in COLOR_FLAG_MAP:
            val = color.get(field)
            if val and val != "unknown":
                cmd += [flag, val]
    cmd += [
        "-svtav1-params", ":".join(params),
        "-f", "mp4", probe_path(dst),
    ]
    return cmd


def plan_outputs(args, levels):
    """All output paths this run will write, as (level|None, path) pairs."""
    stem = os.path.splitext(os.path.basename(args.input))[0]
    plan = [(None, os.path.join(args.output_dir, f"{stem}.baseline.mp4"))]
    for level in levels:
        plan.append((level, os.path.join(args.output_dir, f"{stem}.grain{level}.mp4")))
    return plan


def check_outputs(paths, overwrite):
    """Refuse to overwrite existing outputs unless asked. Checked up front."""
    seen = set()
    for path in paths:
        if path in seen:
            raise UsageError(f"{path} would be written twice")
        seen.add(path)
        if os.path.lexists(path) and not overwrite:
            raise UsageError(f"{path} exists; use --overwrite to replace it")


def partial_name(dst):
    folder, name = os.path.split(dst)
    return os.path.join(folder, f".{name}.{os.getpid()}.partial")


def encode_to(build, dst, overwrite):
    """Encode to a temporary name, then move into place only on success.

    A failed or interrupted encode removes its temporary file and never
    touches an existing good `dst`.
    """
    tmp = partial_name(dst)
    try:
        proc = subprocess.run(build(tmp), capture_output=True, text=True,
                              check=False)
        if proc.returncode != 0:
            raise BenchError(f"ffmpeg failed:\n{stderr_tail(proc.stderr)}")
        if overwrite:
            os.replace(tmp, dst)
        else:
            try:
                os.link(tmp, dst)  # atomic, refuses to clobber
            except FileExistsError:
                raise UsageError(f"{dst} exists; use --overwrite to replace it")
            except OSError:
                if os.path.lexists(dst):
                    raise UsageError(
                        f"{dst} exists; use --overwrite to replace it")
                os.replace(tmp, dst)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def probe_duration(path):
    """Return duration of `path` in seconds via ffprobe, or None."""
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=duration:format=duration", "-of", "json",
         "-i", probe_path(path)],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise BenchError(
            f"ffprobe failed on {path}: {stderr_tail(proc.stderr)}")
    data = json.loads(proc.stdout)
    candidates = []
    streams = data.get("streams", [])
    if streams:
        candidates.append(streams[0].get("duration"))
    candidates.append(data.get("format", {}).get("duration"))
    for raw in candidates:
        if raw is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(val) and val > 0:
            return val
    return None


def compute_mbps(size_bytes, duration_s):
    """Average bitrate in megabits per second (10^6 bits/s), or None."""
    if not duration_s or duration_s <= 0:
        return None
    return size_bytes * 8.0 / duration_s / 1_000_000.0


def probe_color(path):
    """Read pixel format and colour tags for the first video stream."""
    entries = ",".join(COLOR_FIELDS)
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", f"stream={entries}", "-of", "json",
         "-i", probe_path(path)],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise BenchError(
            f"ffprobe failed on {path}: {stderr_tail(proc.stderr)}")
    streams = json.loads(proc.stdout).get("streams", [])
    if not streams:
        raise BenchError(f"no video stream found in {path}")
    stream = streams[0]
    return {field: stream.get(field) or "unknown" for field in COLOR_FIELDS}


def color_warnings(label, input_color, output_color):
    """Warn if a known input colour tag is lost or changed on the output.

    Unknown input tags do not trigger warnings, and the intended 8-bit to
    10-bit conversion (yuv420p -> yuv420p10le) is informational only.
    """
    diffs = []
    for field in COLOR_FIELDS:
        src_val = input_color.get(field, "unknown")
        dst_val = output_color.get(field, "unknown")
        if src_val == "unknown":
            continue
        if field == "pix_fmt" and src_val == "yuv420p" and dst_val == PIX_FMT:
            continue
        if src_val != dst_val:
            diffs.append(f"{field} {src_val} -> {dst_val}")
    if not diffs:
        return []
    return [f"warning: {label} colour metadata differs from input: "
            + ", ".join(diffs)]


def format_color(color):
    return " / ".join(color.get(field, "unknown") for field in COLOR_FIELDS)


def measure_output(path):
    """Collect byte size, duration, average Mbps and colour metadata."""
    size_bytes = os.path.getsize(path)
    duration_s = probe_duration(path)
    mbps = compute_mbps(size_bytes, duration_s)
    return {
        "path": path,
        "bytes": size_bytes,
        "duration_s": round(duration_s, 3) if duration_s is not None else None,
        "mbps": round(mbps, 3) if mbps is not None else None,
        "color": probe_color(path),
    }


def grain_warnings(levels):
    """Warn (do not refuse) on film-grain levels above GRAIN_WARN_THRESHOLD."""
    out = []
    for level in levels:
        if level > GRAIN_WARN_THRESHOLD:
            out.append(
                f"warning: film-grain={level} is above {GRAIN_WARN_THRESHOLD}; "
                "high levels can cause noise stacking and waxy faces")
    return out


def compare(baseline_bytes, grain_bytes):
    saved = baseline_bytes - grain_bytes
    percent = (saved / baseline_bytes * 100.0) if baseline_bytes else 0.0
    return saved, percent


def prepare_output_dir(path):
    if os.path.exists(path) and not os.path.isdir(path):
        raise UsageError(f"--output-dir {path} exists and is not a directory")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        raise BenchError(f"cannot create output directory {path}: {exc.strerror}")


def run_bench(args):
    check_tools()
    validate_args(args, detect_preset_range())
    is_sweep, levels = resolve_levels(args)
    if not os.path.isfile(args.input):
        raise BenchError(f"input not found: {args.input}")
    if os.path.exists(args.output_dir) and not os.path.isdir(args.output_dir):
        raise UsageError(
            f"--output-dir {args.output_dir} exists and is not a directory")

    plan = plan_outputs(args, levels)
    check_outputs([p for _, p in plan], args.overwrite)
    prepare_output_dir(args.output_dir)
    baseline_path = plan[0][1]

    fps = detect_fps(args.input)
    input_color = probe_color(args.input)
    gop = compute_gop(fps, args.segment_seconds)

    encode_to(lambda out: build_command(args.input, out, args.crf, args.preset,
                                        gop, None, start=args.start,
                                        duration=args.duration,
                                        color=input_color), baseline_path,
              args.overwrite)
    baseline_info = measure_output(baseline_path)

    warnings = grain_warnings(levels)
    warnings.extend(color_warnings("baseline", input_color,
                                   baseline_info["color"]))
    if args.target_mbps is not None and baseline_info["mbps"] is not None \
            and baseline_info["mbps"] > args.target_mbps:
        warnings.append(
            f"warning: baseline bitrate {baseline_info['mbps']:.3f} Mbps "
            f"exceeds --target-mbps {args.target_mbps:g}")

    entries = []
    for level, grain_path in plan[1:]:
        encode_to(lambda out, lv=level: build_command(
            args.input, out, args.crf, args.preset, gop, lv,
            args.grain_denoise, start=args.start, duration=args.duration,
            color=input_color), grain_path, args.overwrite)
        info = measure_output(grain_path)
        saved, percent = compare(baseline_info["bytes"], info["bytes"])
        warnings.extend(color_warnings(f"film-grain={level}", input_color,
                                       info["color"]))
        if args.target_mbps is not None and info["mbps"] is not None \
                and info["mbps"] > args.target_mbps:
            warnings.append(
                f"warning: film-grain={level} bitrate {info['mbps']:.3f} Mbps "
                f"exceeds --target-mbps {args.target_mbps:g}")
        entries.append({
            "grain": level,
            **info,
            "bytes_saved": saved,
            "percent_saved": round(percent, 2),
        })

    result = {
        "input": args.input,
        "input_color": input_color,
        "fps": float(fps),
        "gop_frames": gop,
        "segment_seconds": args.segment_seconds,
        "crf": args.crf,
        "preset": args.preset,
        "grain_denoise": args.grain_denoise,
        "start_seconds": args.start,
        "duration_seconds": args.duration,
        "target_mbps": args.target_mbps,
        "baseline": baseline_info,
        "warnings": warnings,
        "note": QUALITY_NOTE,
    }
    if is_sweep:
        result["sweep"] = entries
    else:
        only = entries[0]
        result["grain"] = only["grain"]
        result["grain_synthesis"] = {
            k: only[k] for k in ("path", "bytes", "duration_s", "mbps", "color")
        }
        result["bytes_saved"] = only["bytes_saved"]
        result["percent_saved"] = only["percent_saved"]
    return result


def _fmt_bitrate(info):
    if info.get("mbps") is None:
        return "n/a"
    return f"{info['mbps']:.3f} Mbps"


def print_report(result):
    print(f"input:            {result['input']}")
    print(f"fps / GOP:        {result['fps']:.3f} / {result['gop_frames']} frames "
          f"({result['segment_seconds']} s segments)")
    print(f"crf / preset:     {result['crf']} / {result['preset']}")
    if result.get("start_seconds") is not None or result.get("duration_seconds") is not None:
        parts = []
        if result.get("start_seconds") is not None:
            parts.append(f"start={result['start_seconds']:g}s")
        if result.get("duration_seconds") is not None:
            parts.append(f"duration={result['duration_seconds']:g}s")
        print(f"sample:           {', '.join(parts)}")
    print(f"input color:      {format_color(result['input_color'])}")
    if (result["input_color"].get("pix_fmt") == "yuv420p"
            and result["baseline"]["color"].get("pix_fmt") == PIX_FMT):
        print(f"pixel format:     yuv420p -> {PIX_FMT} (10-bit encode)")
    if "sweep" in result:
        print(f"grain-denoise:    {result['grain_denoise']}")
        print(f"\n{'level':<10} {'bytes':>10} {'Mbps':>8} {'saved':>12} {'%':>8}  path")
        base = result["baseline"]
        base_mbps = "n/a" if base["mbps"] is None else f"{base['mbps']:.3f}"
        print(f"{'baseline':<10} {base['bytes']:>10} {base_mbps:>8} "
              f"{'-':>12} {'-':>8}  {base['path']}")
        for row in result["sweep"]:
            mbps = "n/a" if row["mbps"] is None else f"{row['mbps']:.3f}"
            print(f"{row['grain']:<10} {row['bytes']:>10} {mbps:>8} "
                  f"{row['bytes_saved']:>+12} {row['percent_saved']:>+7.2f}%  {row['path']}")
        out_colors = [("baseline", base["color"])] + [
            (f"grain={row['grain']}", row["color"]) for row in result["sweep"]
        ]
        unique_colors = {format_color(c) for _, c in out_colors}
        if len(unique_colors) == 1:
            print(f"output color:     {next(iter(unique_colors))}")
        else:
            for lbl, c in out_colors:
                print(f"color ({lbl}): {format_color(c)}")
        print()
    else:
        print(f"baseline:         {result['baseline']['bytes']} bytes  "
              f"{_fmt_bitrate(result['baseline'])}  "
              f"({result['baseline']['path']})")
        print(f"  color:          {format_color(result['baseline']['color'])}")
        print(f"film-grain={result['grain']} (denoise={result['grain_denoise']}): "
              f"{result['grain_synthesis']['bytes']} bytes  "
              f"{_fmt_bitrate(result['grain_synthesis'])}  "
              f"({result['grain_synthesis']['path']})")
        print(f"  color:          {format_color(result['grain_synthesis']['color'])}")
        print(f"saved:            {result['bytes_saved']} bytes "
              f"({result['percent_saved']:.2f}%)")
    print(result["note"])


def build_parser():
    p = argparse.ArgumentParser(
        prog="grainbench",
        description="Measure AV1 film grain synthesis savings with two "
                    "10-bit SVT-AV1 encodes.",
        epilog="Exit status: 0 success, 1 runtime failure, 2 usage or "
               "validation error, 130 interrupted.",
    )
    p.add_argument("--input", required=True, help="input video file")
    p.add_argument("--version", action="version",
                   version=f"grainbench {__version__}")
    p.add_argument("--output-dir", default=os.environ.get("GRAINBENCH_OUT", "."),
                   help="directory for the two encodes "
                        "(env GRAINBENCH_OUT, default: current directory)")
    p.add_argument("--crf", type=int, default=DEFAULT_CRF,
                   help=f"SVT-AV1 CRF, 0-63 (default {DEFAULT_CRF})")
    p.add_argument("--preset", type=int, default=DEFAULT_PRESET,
                   help=f"SVT-AV1 preset; range is read from the installed "
                        f"encoder (default {DEFAULT_PRESET})")
    grain_group = p.add_mutually_exclusive_group()
    grain_group.add_argument(
        "--grain", type=int, default=None,
        help=f"film-grain level, 0-50 (default {DEFAULT_GRAIN}; "
             "guidance: ~8 for live action with normal grain, ~10-15 for "
             "noisier sources, lower for 2D animation; levels >15 warn)")
    grain_group.add_argument(
        "--grain-sweep", metavar="N,N,...", default=None,
        help="comma-separated film-grain levels (e.g. 4,8,12): encode the "
             "baseline once and compare each level (mutually exclusive with --grain)")
    p.add_argument(
        "--grain-denoise", type=int, choices=(0, 1),
        default=DEFAULT_GRAIN_DENOISE,
        help=f"SVT-AV1 film-grain-denoise flag, 0 or 1 "
             f"(default {DEFAULT_GRAIN_DENOISE})")
    p.add_argument("--segment-seconds", type=float,
                   default=DEFAULT_SEGMENT_SECONDS,
                   help=f"target segment length; GOP = fps x this "
                        f"(default {DEFAULT_SEGMENT_SECONDS})")
    p.add_argument("--start", type=float, default=None,
                   help="start offset in seconds (>= 0) to sample a long file")
    p.add_argument("--duration", type=float, default=None,
                   help="sample duration in seconds (> 0) to encode")
    p.add_argument("--target-mbps", type=float, default=None,
                   help="warn (do not fail) when an encode exceeds this "
                        "average bitrate in Mbps")
    p.add_argument("--overwrite", action="store_true",
                   help="replace existing output files (v0.1.0 always did)")
    p.add_argument("--json", action="store_true",
                   help="print the result as JSON")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        result = run_bench(args)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BenchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    for warning in result.get("warnings", []):
        print(warning, file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_report(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
