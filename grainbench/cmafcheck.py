#!/usr/bin/env python3
"""cmafcheck: check that CMAF / fragmented-MP4 segments are streaming-clean.

For every segment, in order, it reports:
  - byte size
  - duration (sum of sample durations in all fragments of the segment)
  - whether the first sample is a keyframe (sync sample)
  - tfdt continuity: this segment's tfdt must equal the previous tfdt + duration
  - drift of the duration against the target segment length

Boxes (moov/trex/mdhd, moof, traf, tfhd, tfdt, trun, sidx) are parsed by hand
with the standard library. Timescales come from an init segment (--init), from
a moov inside the first segment, or from --timescale.

Exit status: 0 clean, 1 problems found, 2 unreadable input.
"""

import argparse
import json
import re
import struct
import sys

DEFAULT_TARGET_SECONDS = 4.0
DEFAULT_TOLERANCE_SECONDS = 0.1
NON_SYNC_BIT = 0x00010000  # sample_is_non_sync_sample


class ParseError(Exception):
    """The file is not parseable as fragmented MP4."""


def iter_boxes(data, start=0, end=None):
    """Yield (type, payload_start, payload_end) for boxes in data[start:end]."""
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, btype = struct.unpack_from(">I4s", data, pos)
        header = 8
        if size == 1:
            if pos + 16 > end:
                raise ParseError("truncated 64-bit box header")
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise ParseError(
                f"bad box size {size} for {btype!r} at offset {pos}")
        yield btype.decode("latin-1"), pos + header, pos + size
        pos += size


def find_children(data, start, end, wanted):
    return [(s, e) for t, s, e in iter_boxes(data, start, end) if t == wanted]


def parse_moov(data, start, end):
    """Return ({track_id: timescale}, {track_id: trex defaults})."""
    timescales, trex = {}, {}
    for t, s, e in iter_boxes(data, start, end):
        if t == "trak":
            track_id = None
            for tt, ts, te in iter_boxes(data, s, e):
                if tt == "tkhd":
                    version = data[ts]
                    off = ts + 4 + (16 if version == 1 else 8)
                    track_id = struct.unpack_from(">I", data, off)[0]
                elif tt == "mdia":
                    for mt, ms, me in iter_boxes(data, ts, te):
                        if mt == "mdhd" and track_id is not None:
                            version = data[ms]
                            off = ms + 4 + (16 if version == 1 else 8)
                            timescales[track_id] = struct.unpack_from(
                                ">I", data, off)[0]
        elif t == "mvex":
            for mt, ms, me in iter_boxes(data, s, e):
                if mt == "trex":
                    tid, _, dur, size, flags = struct.unpack_from(
                        ">IIIII", data, ms + 4)
                    trex[tid] = {"duration": dur, "flags": flags}
    return timescales, trex


def parse_tfhd(data, s, e):
    flags = int.from_bytes(data[s + 1:s + 4], "big")
    track_id = struct.unpack_from(">I", data, s + 4)[0]
    pos = s + 8
    out = {"track_id": track_id, "duration": None, "flags": None}
    if flags & 0x1:
        pos += 8
    if flags & 0x2:
        pos += 4
    if flags & 0x8:
        out["duration"] = struct.unpack_from(">I", data, pos)[0]
        pos += 4
    if flags & 0x10:
        pos += 4
    if flags & 0x20:
        out["flags"] = struct.unpack_from(">I", data, pos)[0]
    return out


def parse_tfdt(data, s, e):
    if data[s] == 1:
        return struct.unpack_from(">Q", data, s + 4)[0]
    return struct.unpack_from(">I", data, s + 4)[0]


def parse_trun(data, s, e):
    """Return (sample_count, first_sample_flags|None, [(duration|None, flags|None)])."""
    flags = int.from_bytes(data[s + 1:s + 4], "big")
    count = struct.unpack_from(">I", data, s + 4)[0]
    pos = s + 8
    if flags & 0x1:
        pos += 4
    first_flags = None
    if flags & 0x4:
        first_flags = struct.unpack_from(">I", data, pos)[0]
        pos += 4
    samples = []
    for _ in range(count):
        dur = sflags = None
        if flags & 0x100:
            dur = struct.unpack_from(">I", data, pos)[0]
            pos += 4
        if flags & 0x200:
            pos += 4
        if flags & 0x400:
            sflags = struct.unpack_from(">I", data, pos)[0]
            pos += 4
        if flags & 0x800:
            pos += 4
        samples.append((dur, sflags))
    return count, first_flags, samples


def parse_sidx(data, s, e):
    version = data[s]
    timescale = struct.unpack_from(">I", data, s + 8)[0]
    pos = s + 12
    if version == 0:
        earliest = struct.unpack_from(">I", data, pos)[0]
        pos += 8
    else:
        earliest = struct.unpack_from(">Q", data, pos)[0]
        pos += 16
    pos += 2  # reserved
    refs = struct.unpack_from(">H", data, pos)[0]
    return {"timescale": timescale, "earliest_presentation_time": earliest,
            "references": refs}


def analyse_segment(data, defaults):
    """Parse one segment's bytes. `defaults` carries timescales and trex."""
    timescales = dict(defaults["timescales"])
    trex = dict(defaults["trex"])
    info = {"tfdt": None, "duration_ticks": 0, "keyframe": None,
            "track_id": None, "sidx": None, "fragments": 0}
    for t, s, e in iter_boxes(data):
        if t == "moov":
            ts, tx = parse_moov(data, s, e)
            timescales.update(ts)
            trex.update(tx)
        elif t == "sidx" and info["sidx"] is None:
            info["sidx"] = parse_sidx(data, s, e)
        elif t == "moof":
            info["fragments"] += 1
            for tt, ts_, te in iter_boxes(data, s, e):
                if tt != "traf":
                    continue
                tfhd = tfdt = None
                truns = []
                for ct, cs, ce in iter_boxes(data, ts_, te):
                    if ct == "tfhd":
                        tfhd = parse_tfhd(data, cs, ce)
                    elif ct == "tfdt":
                        tfdt = parse_tfdt(data, cs, ce)
                    elif ct == "trun":
                        truns.append(parse_trun(data, cs, ce))
                if tfhd is None:
                    continue
                if info["track_id"] is None:
                    info["track_id"] = tfhd["track_id"]
                if tfhd["track_id"] != info["track_id"]:
                    continue  # only the first track is checked
                tx = trex.get(tfhd["track_id"], {})
                default_dur = (tfhd["duration"] if tfhd["duration"] is not None
                               else tx.get("duration"))
                default_flags = (tfhd["flags"] if tfhd["flags"] is not None
                                 else tx.get("flags"))
                if info["tfdt"] is None:
                    info["tfdt"] = tfdt
                for count, first_flags, samples in truns:
                    for i, (dur, sflags) in enumerate(samples):
                        d = dur if dur is not None else default_dur
                        if d is None:
                            raise ParseError("sample duration not found")
                        info["duration_ticks"] += d
                        if info["keyframe"] is None and i == 0:
                            f = first_flags if first_flags is not None else (
                                sflags if sflags is not None else default_flags)
                            if f is not None:
                                info["keyframe"] = not (f & NON_SYNC_BIT)
    if info["track_id"] is None or info["tfdt"] is None:
        raise ParseError("no moof/traf/tfdt found (not a CMAF media segment?)")
    info["timescale"] = timescales.get(info["track_id"])
    return info


def load_init(path):
    with open(path, "rb") as fh:
        data = fh.read()
    timescales, trex = {}, {}
    for t, s, e in iter_boxes(data):
        if t == "moov":
            timescales, trex = parse_moov(data, s, e)
    if not timescales:
        raise ParseError(f"no moov/mdhd timescale in init segment {path}")
    return {"timescales": timescales, "trex": trex}


def natural_key(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def check_segments(paths, defaults, target, tolerance, forced_timescale):
    results, problems = [], []
    prev_end = None
    for index, path in enumerate(paths):
        with open(path, "rb") as fh:
            data = fh.read()
        info = analyse_segment(data, defaults)
        scale = forced_timescale or info["timescale"]
        if not scale:
            raise ParseError(
                f"{path}: no timescale; pass --init or --timescale")
        # A moov inside the first segment also supplies defaults for the rest.
        if info["timescale"] and not defaults["timescales"]:
            defaults["timescales"][info["track_id"]] = info["timescale"]
        duration = info["duration_ticks"] / scale
        issues = []
        if info["keyframe"] is False:
            issues.append("segment does not start on a keyframe")
        elif info["keyframe"] is None:
            issues.append("keyframe flag could not be determined")
        gap = None
        if prev_end is not None:
            gap = (info["tfdt"] - prev_end) / scale
            if abs(gap) > 1.0 / scale * 1.5:
                issues.append(f"tfdt discontinuity of {gap:+.3f} s")
        drift = duration - target
        is_last = index == len(paths) - 1
        if drift > tolerance or (drift < -tolerance and not is_last):
            issues.append(f"duration drift {drift:+.3f} s vs target {target} s")
        sidx = info["sidx"]
        if sidx and sidx["earliest_presentation_time"] != info["tfdt"]:
            issues.append("sidx earliest_presentation_time != tfdt")
        results.append({
            "segment": path,
            "bytes": len(data),
            "duration_s": round(duration, 6),
            "starts_on_keyframe": info["keyframe"],
            "tfdt": info["tfdt"],
            "timescale": scale,
            "tfdt_gap_s": None if gap is None else round(gap, 6),
            "drift_s": round(drift, 6),
            "fragments": info["fragments"],
            "has_sidx": sidx is not None,
            "issues": issues,
        })
        problems.extend(f"{path}: {i}" for i in issues)
        prev_end = info["tfdt"] + info["duration_ticks"]
    return results, problems


def print_table(results):
    print(f"{'segment':<32} {'bytes':>9} {'dur(s)':>8} {'key':>4} "
          f"{'tfdt gap(s)':>12} {'drift(s)':>9}  status")
    for r in results:
        key = {True: "yes", False: "NO", None: "?"}[r["starts_on_keyframe"]]
        gap = "-" if r["tfdt_gap_s"] is None else f"{r['tfdt_gap_s']:+.3f}"
        status = "ok" if not r["issues"] else "; ".join(r["issues"])
        name = r["segment"][-32:]
        print(f"{name:<32} {r['bytes']:>9} {r['duration_s']:>8.3f} {key:>4} "
              f"{gap:>12} {r['drift_s']:>+9.3f}  {status}")


def build_parser():
    p = argparse.ArgumentParser(
        prog="cmafcheck",
        description="Check CMAF / fragmented-MP4 segments for keyframe "
                    "alignment, tfdt continuity and duration drift.",
    )
    p.add_argument("segments", nargs="+", help="media segment files")
    p.add_argument("--init", help="init segment (moov) giving the timescale")
    p.add_argument("--timescale", type=int,
                   help="override the track timescale (ticks per second)")
    p.add_argument("--target", type=float, default=DEFAULT_TARGET_SECONDS,
                   help=f"target segment length in seconds "
                        f"(default {DEFAULT_TARGET_SECONDS})")
    p.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE_SECONDS,
                   help=f"allowed drift in seconds "
                        f"(default {DEFAULT_TOLERANCE_SECONDS})")
    p.add_argument("--no-sort", action="store_true",
                   help="keep the given order instead of natural sort")
    p.add_argument("--json", action="store_true", help="print JSON")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    paths = args.segments if args.no_sort else sorted(
        args.segments, key=natural_key)
    try:
        defaults = {"timescales": {}, "trex": {}}
        if args.init:
            defaults = load_init(args.init)
        results, problems = check_segments(
            paths, defaults, args.target, args.tolerance, args.timescale)
    except (ParseError, OSError, struct.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"clean": not problems, "segments": results,
                          "problems": problems}, indent=2))
    else:
        print_table(results)
        print("\nCLEAN" if not problems else f"\n{len(problems)} problem(s) found")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
