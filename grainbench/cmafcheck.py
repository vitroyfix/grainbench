#!/usr/bin/env python3
"""cmafcheck: check that CMAF / fragmented-MP4 segments are streaming-clean.

For every segment, in order, it reports:
  - byte size
  - duration (sum of sample durations in all fragments of the segment)
  - whether the first sample is a keyframe (sync sample)
  - tfdt continuity: this segment's tfdt must equal the previous tfdt + duration
  - drift of the duration against the target segment length

Boxes (moov/trak/mdhd/hdlr/trex, moof, traf, tfhd, tfdt, trun, sidx) are
parsed by hand with the standard library. Segment files are untrusted input:
every read is bounds-checked and file size, box count and sample count are
limited. Timescales come from an init segment (--init), from a moov inside a
segment, or from --timescale.

Exit status: 0 clean, 1 problems found, 2 unparseable input or usage error.
"""

import argparse
import json
import math
import os
import re
import struct
import sys
import traceback

try:
    from grainbench import __version__
except ImportError:  # pragma: no cover - run as a loose script
    __version__ = "unknown"

DEFAULT_TARGET_SECONDS = 4.0
DEFAULT_TOLERANCE_SECONDS = 0.1
NON_SYNC_BIT = 0x00010000  # sample_is_non_sync_sample

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_BOXES = 1_000_000
MAX_DEPTH = 16
MAX_SAMPLES = 50_000_000
MAX_PLAYLIST_BYTES = 10 * 1024 * 1024
MAX_PLAYLIST_LINES = 200_000
MAX_MESSAGE_CHARS = 160


class ParseError(Exception):
    """The file is not parseable as fragmented MP4."""


class SegmentError(Exception):
    """A parse failure tied to a file; carries the original exception."""

    def __init__(self, path, original):
        super().__init__(path, original)
        self.path = path
        self.original = original


class Budget:
    """Per-file parsing limits."""

    def __init__(self):
        self.boxes = 0
        self.samples = 0

    def add_box(self):
        self.boxes += 1
        if self.boxes > MAX_BOXES:
            raise ParseError(f"more than {MAX_BOXES} boxes")

    def add_samples(self, count):
        self.samples += count
        if self.samples > MAX_SAMPLES:
            raise ParseError(f"more than {MAX_SAMPLES} samples")


def unpack(fmt, data, offset, end):
    """struct.unpack_from that never reads at or beyond `end`."""
    size = struct.calcsize(fmt)
    if offset < 0 or offset + size > end or end > len(data):
        raise ParseError(f"read of {size} bytes at {offset} is outside its box")
    return struct.unpack_from(fmt, data, offset)


def iter_boxes(data, start=0, end=None, budget=None, depth=0):
    """Yield (type, payload_start, payload_end) for boxes in data[start:end]."""
    if depth > MAX_DEPTH:
        raise ParseError(f"boxes nested deeper than {MAX_DEPTH}")
    end = len(data) if end is None else min(end, len(data))
    pos = start
    while pos + 8 <= end:
        if budget is not None:
            budget.add_box()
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


def parse_moov(data, start, end, budget=None):
    """Return (timescales, trex defaults, handler types), keyed by track id."""
    timescales, trex, handlers = {}, {}, {}
    for t, s, e in iter_boxes(data, start, end, budget, 1):
        if t == "trak":
            track_id = None
            scale = handler = None
            for tt, ts, te in iter_boxes(data, s, e, budget, 2):
                if tt == "tkhd":
                    version = unpack(">B", data, ts, te)[0]
                    off = ts + 4 + (16 if version == 1 else 8)
                    track_id = unpack(">I", data, off, te)[0]
                elif tt == "mdia":
                    for mt, ms, me in iter_boxes(data, ts, te, budget, 3):
                        if mt == "mdhd":
                            version = unpack(">B", data, ms, me)[0]
                            off = ms + 4 + (16 if version == 1 else 8)
                            scale = unpack(">I", data, off, me)[0]
                            if scale == 0:
                                raise ParseError("mdhd timescale is 0")
                        elif mt == "hdlr":
                            handler = unpack(">4s", data, ms + 8, me)[0].decode(
                                "latin-1")
            if track_id is not None and scale is not None:
                timescales[track_id] = scale
                handlers[track_id] = handler
        elif t == "mvex":
            for mt, ms, me in iter_boxes(data, s, e, budget, 2):
                if mt == "trex":
                    tid, _, dur, _, flags = unpack(">IIIII", data, ms + 4, me)
                    trex[tid] = {"duration": dur, "flags": flags}
    return timescales, trex, handlers


def parse_tfhd(data, s, e):
    flags = int.from_bytes(unpack(">4s", data, s, e)[0][1:4], "big")
    track_id = unpack(">I", data, s + 4, e)[0]
    pos = s + 8
    out = {"track_id": track_id, "duration": None, "flags": None}
    if flags & 0x1:
        pos += 8
    if flags & 0x2:
        pos += 4
    if flags & 0x8:
        out["duration"] = unpack(">I", data, pos, e)[0]
        pos += 4
    if flags & 0x10:
        pos += 4
    if flags & 0x20:
        out["flags"] = unpack(">I", data, pos, e)[0]
    return out


def parse_tfdt(data, s, e):
    version = unpack(">B", data, s, e)[0]
    if version == 1:
        return unpack(">Q", data, s + 4, e)[0]
    if version == 0:
        return unpack(">I", data, s + 4, e)[0]
    raise ParseError(f"unsupported tfdt version {version}")


def parse_trun(data, s, e, budget):
    """Parse a trun without looping per sample where it is not needed.

    Returns a dict: count, first_flags, first_sample_flags, duration_sum
    (None when the trun carries no per-sample durations).
    """
    head = unpack(">4s", data, s, e)[0]
    flags = int.from_bytes(head[1:4], "big")
    count = unpack(">I", data, s + 4, e)[0]
    budget.add_samples(count)
    pos = s + 8
    if flags & 0x1:
        unpack(">i", data, pos, e)
        pos += 4
    first_flags = None
    if flags & 0x4:
        first_flags = unpack(">I", data, pos, e)[0]
        pos += 4
    fields = [bit for bit in (0x100, 0x200, 0x400, 0x800) if flags & bit]
    out = {"count": count, "first_flags": first_flags,
           "first_sample_flags": None, "duration_sum": None}
    if not fields or count == 0:
        return out
    entry = 4 * len(fields)
    if count * entry > e - pos:
        raise ParseError(
            f"trun declares {count} samples but only {e - pos} bytes remain")
    index = {bit: i for i, bit in enumerate(fields)}
    fmt = ">" + "I" * len(fields)
    if 0x100 in index:
        total = 0
        view = memoryview(data)[pos:pos + count * entry]
        for row in struct.iter_unpack(fmt, view):
            total += row[index[0x100]]
        out["duration_sum"] = total
    if 0x400 in index:
        out["first_sample_flags"] = struct.unpack_from(
            fmt, data, pos)[index[0x400]]
    return out


def parse_sidx(data, s, e):
    version = unpack(">B", data, s, e)[0]
    timescale = unpack(">I", data, s + 8, e)[0]
    if timescale == 0:
        raise ParseError("sidx timescale is 0")
    if version == 0:
        earliest = unpack(">I", data, s + 12, e)[0]
        pos = s + 20
    else:
        earliest = unpack(">Q", data, s + 12, e)[0]
        pos = s + 28
    refs = unpack(">H", data, pos + 2, e)[0]
    return {"timescale": timescale, "earliest_presentation_time": earliest,
            "references": refs}


def pick_track(trafs, handlers, wanted):
    """Choose the track to check. Returns (track_id, all_track_ids)."""
    ids = []
    for t in trafs:
        if t["tfhd"]["track_id"] not in ids:
            ids.append(t["tfhd"]["track_id"])
    if not ids:
        raise ParseError("no moof/traf found (not a CMAF media segment?)")
    if wanted is not None:
        if wanted not in ids:
            raise ParseError(f"track {wanted} not present (found {ids})")
        return wanted, ids
    for tid in ids:
        if handlers.get(tid) == "vide":
            return tid, ids
    return ids[0], ids


def analyse_segment(data, defaults, track_id=None):
    """Parse one segment's bytes. `defaults` carries timescales and trex."""
    budget = Budget()
    timescales = dict(defaults["timescales"])
    trex = dict(defaults["trex"])
    handlers = dict(defaults.get("handlers", {}))
    trafs, sidx = [], None
    fragments = 0
    for t, s, e in iter_boxes(data, 0, None, budget):
        if t == "moov":
            ts, tx, hd = parse_moov(data, s, e, budget)
            timescales.update(ts)
            trex.update(tx)
            handlers.update(hd)
        elif t == "sidx" and sidx is None:
            sidx = parse_sidx(data, s, e)
        elif t == "moof":
            fragments += 1
            for tt, ts_, te in iter_boxes(data, s, e, budget, 1):
                if tt != "traf":
                    continue
                entry = {"tfhd": None, "tfdt": None, "truns": []}
                for ct, cs, ce in iter_boxes(data, ts_, te, budget, 2):
                    if ct == "tfhd":
                        entry["tfhd"] = parse_tfhd(data, cs, ce)
                    elif ct == "tfdt":
                        entry["tfdt"] = parse_tfdt(data, cs, ce)
                    elif ct == "trun":
                        entry["truns"].append(parse_trun(data, cs, ce, budget))
                if entry["tfhd"] is not None:
                    trafs.append(entry)
    chosen, all_ids = pick_track(trafs, handlers, track_id)
    info = {"tfdt": None, "duration_ticks": 0, "keyframe": None,
            "track_id": chosen, "track_ids": all_ids, "sidx": sidx,
            "fragments": fragments}
    tx = trex.get(chosen, {})
    first_sample_seen = False
    for traf in trafs:
        tfhd = traf["tfhd"]
        if tfhd["track_id"] != chosen:
            continue
        default_dur = (tfhd["duration"] if tfhd["duration"] is not None
                       else tx.get("duration"))
        default_flags = (tfhd["flags"] if tfhd["flags"] is not None
                         else tx.get("flags"))
        if info["tfdt"] is None:
            info["tfdt"] = traf["tfdt"]
        for trun in traf["truns"]:
            if trun["count"] == 0:
                continue
            if trun["duration_sum"] is not None:
                info["duration_ticks"] += trun["duration_sum"]
            elif default_dur is not None:
                info["duration_ticks"] += trun["count"] * default_dur
            else:
                raise ParseError("sample duration not found in trun, tfhd or trex")
            if not first_sample_seen:
                first_sample_seen = True
                f = trun["first_flags"]
                if f is None:
                    f = trun["first_sample_flags"]
                if f is None:
                    f = default_flags
                if f is not None:
                    info["keyframe"] = not (f & NON_SYNC_BIT)
    if info["tfdt"] is None:
        raise ParseError("no tfdt found for the checked track")
    info["timescale"] = timescales.get(chosen)
    info["handler"] = handlers.get(chosen)
    return info


def read_limited(path, max_bytes):
    size = os.path.getsize(path)
    if size > max_bytes:
        raise ParseError(
            f"file is {size} bytes, over the {max_bytes} byte limit "
            "(raise it with --max-bytes)")
    with open(path, "rb") as fh:
        return fh.read()


def load_init(path, max_bytes=MAX_FILE_BYTES):
    try:
        data = read_limited(path, max_bytes)
        budget = Budget()
        result = {"timescales": {}, "trex": {}, "handlers": {}}
        for t, s, e in iter_boxes(data, 0, None, budget):
            if t == "moov":
                ts, tx, hd = parse_moov(data, s, e, budget)
                result["timescales"].update(ts)
                result["trex"].update(tx)
                result["handlers"].update(hd)
        if not result["timescales"]:
            raise ParseError("no moov/mdhd timescale in init segment")
        return result
    except Exception as exc:
        raise SegmentError(path, exc) from exc


def natural_key(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def check_segments(paths, defaults, target, tolerance, forced_timescale,
                   track_id=None, targets=None, notes=None,
                   max_bytes=MAX_FILE_BYTES):
    """Check segments in order. Returns (results, problems).

    `targets` optionally maps a segment path to its own target duration
    (from a playlist). `notes` is an optional list that receives
    informational messages (not problems).
    """
    defaults = {"timescales": dict(defaults["timescales"]),
                "trex": dict(defaults["trex"]),
                "handlers": dict(defaults.get("handlers", {}))}
    results, problems = [], []
    prev_end = None
    noted_tracks = False
    for index, path in enumerate(paths):
        try:
            data = read_limited(path, max_bytes)
            info = analyse_segment(data, defaults, track_id)
            scale = forced_timescale or info["timescale"]
            if not scale:
                raise ParseError(
                    "no timescale for the checked track; pass --init or --timescale")
        except Exception as exc:  # parse stage: report, never traceback
            raise SegmentError(path, exc) from exc
        if info["timescale"] and not defaults["timescales"].get(info["track_id"]):
            defaults["timescales"][info["track_id"]] = info["timescale"]
        if notes is not None and len(info["track_ids"]) > 1 and not noted_tracks:
            noted_tracks = True
            notes.append(
                f"warning: segments contain {len(info['track_ids'])} tracks "
                f"{info['track_ids']}; checked track {info['track_id']} "
                "(use --track-id N to choose)")
        seg_target = (targets or {}).get(path, target)
        playlist_driven = bool(targets) and path in targets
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
        drift = duration - seg_target
        is_last = index == len(paths) - 1
        short_ok = is_last and not playlist_driven
        if drift > tolerance or (drift < -tolerance and not short_ok):
            issues.append(f"duration drift {drift:+.3f} s vs target {seg_target:g} s")
        sidx = info["sidx"]
        if sidx:
            sidx_s = sidx["earliest_presentation_time"] / sidx["timescale"]
            tfdt_s = info["tfdt"] / scale
            if abs(sidx_s - tfdt_s) > 1.5 * max(1.0 / scale, 1.0 / sidx["timescale"]):
                issues.append("sidx earliest_presentation_time != tfdt")
        results.append({
            "segment": path,
            "bytes": len(data),
            "track_id": info["track_id"],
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


def parse_playlist(path):
    """Read an HLS media playlist: returns (init_uri|None, [(uri, duration)])."""
    if os.path.getsize(path) > MAX_PLAYLIST_BYTES:
        raise ParseError("playlist too large")
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    if len(lines) > MAX_PLAYLIST_LINES:
        raise ParseError("playlist has too many lines")
    init_uri, entries, pending = None, [], None
    for line in lines:
        line = line.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            raise ParseError(
                "master playlist; pass a media playlist with #EXTINF segments")
        if line.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', line)
            if m:
                init_uri = m.group(1)
        elif line.startswith("#EXTINF:"):
            try:
                pending = float(line[8:].split(",", 1)[0])
            except ValueError:
                raise ParseError(f"bad EXTINF line: {line[:60]}")
            if not (math.isfinite(pending) and pending > 0):
                raise ParseError(f"EXTINF duration must be > 0: {line[:60]}")
        elif line and not line.startswith("#"):
            if pending is None:
                raise ParseError(f"segment {line[:60]} has no EXTINF")
            entries.append((line, pending))
            pending = None
    if not entries:
        raise ParseError("playlist lists no segments")
    return init_uri, entries


def resolve_playlist_uri(playlist_path, uri):
    """Resolve a playlist URI to a local file, refusing URLs and traversal."""
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", uri) or os.path.isabs(uri) \
            or ".." in uri.replace("\\", "/").split("/"):
        raise ParseError(
            f"playlist URI {uri[:60]!r} is not a plain relative path; "
            "pass segment files explicitly")
    return os.path.join(os.path.dirname(os.path.abspath(playlist_path)), uri)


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
        epilog="Exit status: 0 clean, 1 problems found, 2 unparseable "
               "input or usage error.",
    )
    p.add_argument("segments", nargs="*", help="media segment files")
    p.add_argument("--version", action="version",
                   version=f"cmafcheck {__version__}")
    p.add_argument("--init", help="init segment (moov) giving the timescale")
    p.add_argument("--timescale", type=int,
                   help="override the track timescale (ticks per second)")
    p.add_argument("--target", type=float, default=DEFAULT_TARGET_SECONDS,
                   help=f"target segment length in seconds "
                        f"(default {DEFAULT_TARGET_SECONDS})")
    p.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE_SECONDS,
                   help=f"allowed drift in seconds "
                        f"(default {DEFAULT_TOLERANCE_SECONDS})")
    p.add_argument("--track-id", type=int,
                   help="track to check (default: the first video track)")
    p.add_argument("--playlist", metavar="FILE.m3u8",
                   help="HLS media playlist: supplies per-segment target "
                        "durations from #EXTINF (and segments / init when "
                        "none are given)")
    p.add_argument("--max-bytes", type=int, default=MAX_FILE_BYTES,
                   help=f"refuse files larger than this (default {MAX_FILE_BYTES})")
    p.add_argument("--no-sort", action="store_true",
                   help="keep the given order instead of natural sort")
    p.add_argument("--debug", action="store_true",
                   help="show the full traceback on parse errors")
    p.add_argument("--json", action="store_true", help="print JSON")
    return p


def short_message(exc):
    text = str(exc).splitlines()[0] if str(exc) else ""
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS] + "..."
    return text


def validate_args(args):
    if not (math.isfinite(args.target) and args.target > 0):
        raise ParseError(f"--target {args.target} must be greater than 0")
    if not (math.isfinite(args.tolerance) and args.tolerance >= 0):
        raise ParseError(f"--tolerance {args.tolerance} must be >= 0")
    if args.timescale is not None and args.timescale <= 0:
        raise ParseError(f"--timescale {args.timescale} must be > 0")
    if args.max_bytes <= 0:
        raise ParseError(f"--max-bytes {args.max_bytes} must be > 0")


def run(args):
    """Returns (results, problems, notes)."""
    validate_args(args)
    notes = []
    targets = None
    paths = list(args.segments)
    init_path = args.init
    if args.playlist:
        try:
            init_uri, entries = parse_playlist(args.playlist)
            if not paths:
                paths = [resolve_playlist_uri(args.playlist, u) for u, _ in entries]
            targets = {}
            by_name = {os.path.basename(u): d for u, d in entries}
            for p in paths:
                if os.path.basename(p) in by_name:
                    targets[p] = by_name[os.path.basename(p)]
                else:
                    notes.append(
                        f"warning: {p} is not in the playlist; using --target")
            if init_path is None and init_uri:
                init_path = resolve_playlist_uri(args.playlist, init_uri)
        except (ParseError, OSError) as exc:
            raise SegmentError(args.playlist, exc) from exc
    elif not paths:
        raise ParseError("no segment files given")
    if not (args.playlist and not args.segments) and not args.no_sort:
        paths = sorted(paths, key=natural_key)
    defaults = {"timescales": {}, "trex": {}, "handlers": {}}
    if init_path:
        defaults = load_init(init_path, args.max_bytes)
    results, problems = check_segments(
        paths, defaults, args.target, args.tolerance, args.timescale,
        track_id=args.track_id, targets=targets, notes=notes,
        max_bytes=args.max_bytes)
    return results, problems, notes


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        results, problems, notes = run(args)
    except SegmentError as exc:
        if args.debug:
            traceback.print_exception(exc.original)
        print(f"cannot parse {exc.path}: {type(exc.original).__name__}: "
              f"{short_message(exc.original)}", file=sys.stderr)
        return 2
    except ParseError as exc:
        if args.debug:
            traceback.print_exc()
        print(f"error: {short_message(exc)}", file=sys.stderr)
        return 2
    checked = results[0]["track_id"] if results else None
    if args.json:
        print(json.dumps({"clean": not problems, "track_id": checked,
                          "notes": notes, "segments": results,
                          "problems": problems}, indent=2))
    else:
        for n in notes:
            print(n, file=sys.stderr)
        print(f"checked track ID {checked}")
        print_table(results)
        print("\nCLEAN" if not problems else f"\n{len(problems)} problem(s) found")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
