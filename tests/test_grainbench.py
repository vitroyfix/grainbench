"""Tests for grainbench (bench + cmafcheck). Standard library only.

Encoder-dependent tests skip with a clear message when ffmpeg or libsvtav1 is
unavailable. The cmafcheck byte-level tests need no external tools.
"""

import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grainbench import bench, cmafcheck  # noqa: E402

FIXTURE_SCRIPT = os.path.join(ROOT, "fixtures", "make_av1_fixtures.sh")


def have_svtav1():
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                         capture_output=True, text=True, check=False).stdout
    return "libsvtav1" in out


SKIP_MSG = "ffmpeg with libsvtav1 is not available; skipping encoder tests"


# ---- hand-built CMAF boxes -------------------------------------------------

def box(btype, payload):
    return struct.pack(">I4s", 8 + len(payload), btype) + payload


def init_segment(track_id=1, timescale=1000):
    tkhd = box(b"tkhd", struct.pack(">I", 0) + b"\0" * 8
               + struct.pack(">I", track_id) + b"\0" * 68)
    mdhd = box(b"mdhd", struct.pack(">IIII", 0, 0, 0, timescale) + b"\0" * 8)
    trak = box(b"trak", tkhd + box(b"mdia", mdhd))
    trex = box(b"trex", struct.pack(">IIIII", 0, track_id, 1, 0, 0) + b"\0" * 4)
    return box(b"ftyp", b"iso6\0\0\0\0iso6") + box(b"moov", trak + box(b"mvex", trex))


def media_segment(tfdt, durations, first_key=True, track_id=1):
    """One moof+mdat. tfdt v1; trun has per-sample durations and first flags."""
    tfhd = box(b"tfhd", struct.pack(">II", 0x020000, track_id))
    tfdt_box = box(b"tfdt", struct.pack(">IQ", 0x01000000, tfdt))
    first_flags = 0x02000000 if first_key else 0x01010000
    # flags 0x105 = data-offset + first-sample-flags + per-sample duration
    trun_payload = (struct.pack(">IIiI", 0x000105, len(durations), 0, first_flags)
                    + b"".join(struct.pack(">I", d) for d in durations))
    trun = box(b"trun", trun_payload)
    moof = box(b"moof", box(b"traf", tfhd + tfdt_box + trun))
    return moof + box(b"mdat", b"\0" * 16)


class CmafcheckBytesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cmaf_")
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def run_check(self, segments, target=2.0):
        init = self.write("init.mp4", init_segment())
        paths = [self.write(f"seg_{i}.m4s", s) for i, s in enumerate(segments)]
        defaults = cmafcheck.load_init(init)
        return cmafcheck.check_segments(paths, defaults, target, 0.1, None)

    def test_clean_segments(self):
        segs = [media_segment(0, [1000, 1000]),
                media_segment(2000, [1000, 1000]),
                media_segment(4000, [1000, 1000])]
        results, problems = self.run_check(segs)
        self.assertEqual(problems, [])
        self.assertTrue(all(r["starts_on_keyframe"] for r in results))

    def test_flags_missing_keyframe(self):
        segs = [media_segment(0, [1000, 1000]),
                media_segment(2000, [1000, 1000], first_key=False)]
        _, problems = self.run_check(segs)
        self.assertTrue(any("keyframe" in p for p in problems), problems)

    def test_flags_tfdt_gap(self):
        segs = [media_segment(0, [1000, 1000]),
                media_segment(2500, [1000, 1000])]
        _, problems = self.run_check(segs)
        self.assertTrue(any("tfdt discontinuity" in p for p in problems), problems)

    def test_flags_duration_drift(self):
        segs = [media_segment(0, [1000, 1000]),
                media_segment(2000, [1500, 1500]),
                media_segment(5000, [1000, 1000])]
        _, problems = self.run_check(segs)
        self.assertTrue(any("drift" in p for p in problems), problems)

    def test_cli_exit_codes_and_json(self):
        init = self.write("init.mp4", init_segment())
        a = self.write("a_1.m4s", media_segment(0, [1000, 1000]))
        b = self.write("a_2.m4s", media_segment(3000, [1000, 1000]))
        cli = [sys.executable, "-m", "grainbench.cmafcheck", "--init", init,
               "--target", "2", "--json", a, b]
        proc = subprocess.run(cli, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["clean"])


# ---- encoder-dependent tests ----------------------------------------------

@unittest.skipUnless(have_svtav1(), SKIP_MSG)
class EncoderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="grainbench_")
        env = dict(os.environ, OUT_DIR=cls.tmp, SIZE="320x180",
                   RATE="24", DURATION="4")
        subprocess.run([FIXTURE_SCRIPT], env=env, check=True,
                       capture_output=True)
        cls.grainy = os.path.join(cls.tmp, "grainy.mp4")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_bench_two_outputs_and_json(self):
        outdir = os.path.join(self.tmp, "bench")
        proc = subprocess.run(
            [sys.executable, "-m", "grainbench.bench", "--input", self.grainy,
             "--output-dir", outdir, "--segment-seconds", "2", "--json"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["gop_frames"], 48)
        for key in ("baseline", "grain_synthesis"):
            self.assertTrue(os.path.getsize(result[key]["path"]) > 0)
            self.assertEqual(os.path.getsize(result[key]["path"]),
                             result[key]["bytes"])
        self.assertEqual(len(glob.glob(os.path.join(outdir, "*.mp4"))), 2)
        self.assertEqual(result["bytes_saved"],
                         result["baseline"]["bytes"]
                         - result["grain_synthesis"]["bytes"])

    def test_cmafcheck_on_real_segments_and_misaligned(self):
        outdir = os.path.join(self.tmp, "bench2")
        result = bench.run_bench(bench.build_parser().parse_args(
            ["--input", self.grainy, "--output-dir", outdir,
             "--segment-seconds", "1"]))
        hls = os.path.join(self.tmp, "hls")
        os.makedirs(hls)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i",
             result["baseline"]["path"], "-c", "copy", "-f", "hls",
             "-hls_time", "1", "-hls_segment_type", "fmp4",
             "-hls_playlist_type", "vod", "-hls_fmp4_init_filename", "init.mp4",
             "-hls_segment_filename", os.path.join(hls, "seg_%d.m4s"),
             os.path.join(hls, "index.m3u8")],
            check=True, capture_output=True)
        init = os.path.join(hls, "init.mp4")
        segs = sorted(glob.glob(os.path.join(hls, "seg_*.m4s")),
                      key=cmafcheck.natural_key)
        self.assertGreaterEqual(len(segs), 3)

        defaults = cmafcheck.load_init(init)
        _, problems = cmafcheck.check_segments(segs, defaults, 1.0, 0.1, None)
        self.assertEqual(problems, [])

        # Deliberately misaligned: drop a middle segment.
        defaults = cmafcheck.load_init(init)
        _, problems = cmafcheck.check_segments(
            [segs[0]] + segs[2:], defaults, 1.0, 0.1, None)
        self.assertTrue(any("tfdt discontinuity" in p for p in problems),
                        problems)


if __name__ == "__main__":
    unittest.main()
