"""Regression and fuzz-style tests for cmafcheck (no external tools needed).

Each hostile input must end in exit code 2 with a one-line message, never a
traceback and never a hang. Hard timeouts guard every subprocess and the
in-process fuzz loop.
"""

import os
import random
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from grainbench import cmafcheck  # noqa: E402
from cmafhelpers import (KEY, NON_KEY, box, init_segment, mdat, moof,  # noqa: E402
                         sidx, simple_segment, traf, trun)

CLI_TIMEOUT = 30
FUZZ_TIMEOUT = 60


class Workdir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cmaf_hard_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "grainbench.cmafcheck", *args],
            cwd=ROOT, capture_output=True, text=True, timeout=CLI_TIMEOUT)

    def assert_rejected(self, proc):
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
        self.assertTrue(proc.stderr.startswith(("cannot parse", "error:")),
                        proc.stderr)


class HostileInputTest(Workdir):
    """A1, A2, A3, A4."""

    def test_a1_huge_trun_count_without_fields_is_rejected(self):
        seg = moof(traf(1, 0, [trun(4_000_000_000)], tfhd_duration=1000)) + mdat()
        proc = self.cli("--timescale", "1000", self.write("a.m4s", seg))
        self.assert_rejected(proc)

    def test_a1_large_trun_count_without_fields_is_arithmetic(self):
        seg = moof(traf(1, 0, [trun(40_000_000, first_flags=KEY)], tfhd_duration=1000)) + mdat()
        proc = self.cli("--timescale", "1000", "--target", "40000000",
                        self.write("a.m4s", seg))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_a1_count_larger_than_box_with_fields_is_rejected(self):
        payload = struct.pack(">II", 0x101, 1_000_000) + struct.pack(">i", 0)
        seg = moof(traf(1, 0, [box(b"trun", payload)])) + mdat()
        self.assert_rejected(self.cli("--timescale", "1000",
                                      self.write("a.m4s", seg)))

    def test_a2_short_tkhd_at_end_of_file_exits_2(self):
        data = box(b"moov", box(b"trak", box(b"tkhd", b"")))
        self.assert_rejected(self.cli("--timescale", "1000",
                                      self.write("a.m4s", data)))

    def test_a2_debug_shows_traceback(self):
        data = box(b"moov", box(b"trak", box(b"tkhd", b"")))
        proc = self.cli("--debug", "--timescale", "1000", self.write("a.m4s", data))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Traceback", proc.stderr)

    def test_a3_oversized_file_is_refused(self):
        path = self.write("a.m4s", simple_segment(0, [1000, 1000]))
        proc = self.cli("--timescale", "1000", "--max-bytes", "16", path)
        self.assert_rejected(proc)
        self.assertIn("--max-bytes", proc.stderr)

    def test_a4_box_count_limit(self):
        old = cmafcheck.MAX_BOXES
        cmafcheck.MAX_BOXES = 50
        self.addCleanup(setattr, cmafcheck, "MAX_BOXES", old)
        data = b"".join(box(b"free", b"") for _ in range(200))
        with self.assertRaises(cmafcheck.SegmentError):
            cmafcheck.check_segments([self.write("a.m4s", data)],
                                     {"timescales": {}, "trex": {}}, 4, .1, 1000)

    def test_missing_file_and_empty_file_exit_2(self):
        self.assert_rejected(self.cli("--timescale", "1000",
                                      os.path.join(self.tmp, "nope.m4s")))
        self.assert_rejected(self.cli("--timescale", "1000",
                                      self.write("empty.m4s", b"")))

    def test_box_size_edge_cases_exit_2(self):
        cases = {
            "huge": struct.pack(">I4s", 0xFFFFFFF0, b"moof"),
            "tiny": struct.pack(">I4s", 3, b"moof"),
            "large64_truncated": struct.pack(">I4s", 1, b"moof") + b"\0\0",
            "large64_huge": struct.pack(">I4sQ", 1, b"moof", 1 << 62),
            "large64_small": struct.pack(">I4sQ", 1, b"moof", 4),
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.assert_rejected(self.cli(
                    "--timescale", "1000", self.write(name + ".m4s", data)))

    def test_size_zero_extends_to_end_of_file(self):
        inner = traf(1, 0, [trun(2, [1000, 1000], first_flags=KEY)])
        moof_open = struct.pack(">I4s", 0, b"moof") + inner
        proc = self.cli("--timescale", "1000", "--target", "2",
                        self.write("a.m4s", moof_open))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_deep_nesting_does_not_crash(self):
        data = b"\0\0\0\x08moof"
        for _ in range(20000):
            data = struct.pack(">I4s", 8 + len(data), b"moof") + data
        self.assert_rejected(self.cli("--timescale", "1000",
                                      self.write("a.m4s", data)))


class FuzzTest(Workdir):
    """Seeded truncation, bit-flip and random-byte fuzzing, in process."""

    def run_case(self, data, path):
        with open(path, "wb") as fh:
            fh.write(data)
        defaults = {"timescales": {1: 1000}, "trex": {}, "handlers": {}}
        try:
            cmafcheck.check_segments([path], defaults, 2.0, 0.1, None)
        except cmafcheck.SegmentError:
            pass  # a clean rejection is the expected outcome

    def test_fuzz_never_raises_unexpected_or_hangs(self):
        seg = (sidx(1000, 0) + simple_segment(0, [1000, 1000])
               + simple_segment(2000, [1000, 1000]))
        path = os.path.join(self.tmp, "f.bin")
        rng = random.Random(1234)
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, lambda *_: self.fail("fuzz timed out"))
            signal.alarm(FUZZ_TIMEOUT)
            self.addCleanup(signal.alarm, 0)
        self.run_case(b"", path)
        for cut in range(len(seg) + 1):
            self.run_case(seg[:cut], path)
        for _ in range(3000):
            b = bytearray(seg)
            for _ in range(rng.randint(1, 6)):
                b[rng.randrange(len(b))] = rng.randrange(256)
            self.run_case(bytes(b), path)
        for _ in range(500):
            self.run_case(bytes(rng.randrange(256)
                                for _ in range(rng.randint(0, 300))), path)


class CorrectnessTest(Workdir):
    def check(self, segments, init=None, target=2.0, **kw):
        paths = [self.write(f"seg_{i}.m4s", s) for i, s in enumerate(segments)]
        defaults = ({"timescales": {}, "trex": {}, "handlers": {}} if init is None
                    else cmafcheck.load_init(self.write("init.mp4", init)))
        notes = []
        results, problems = cmafcheck.check_segments(
            paths, defaults, target, 0.1, kw.pop("timescale", None),
            notes=notes, **kw)
        return results, problems, notes

    def test_tfdt_version_0(self):
        segs = [moof(traf(1, 0, [trun(2, [1000, 1000], first_flags=KEY)],
                          tfdt_version=0)) + mdat(),
                moof(traf(1, 2000, [trun(2, [1000, 1000], first_flags=KEY)],
                          tfdt_version=0)) + mdat()]
        _, problems, _ = self.check(segs, init_segment())
        self.assertEqual(problems, [])

    def test_duration_falls_back_to_tfhd_then_trex(self):
        tfhd_seg = moof(traf(1, 0, [trun(2, first_flags=KEY)],
                             tfhd_duration=1000)) + mdat()
        trex_seg = moof(traf(1, 2000, [trun(2, first_flags=KEY)])) + mdat()
        results, problems, _ = self.check(
            [tfhd_seg, trex_seg], init_segment(trex_duration=1000))
        self.assertEqual([r["duration_s"] for r in results], [2.0, 2.0])
        self.assertEqual(problems, [])

    def test_keyframe_from_per_sample_flags(self):
        key = moof(traf(1, 0, [trun(2, [1000, 1000],
                                    sample_flags=[KEY, NON_KEY])])) + mdat()
        nonkey = moof(traf(1, 2000, [trun(2, [1000, 1000],
                                          sample_flags=[NON_KEY, NON_KEY])])) + mdat()
        results, problems, _ = self.check([key, nonkey], init_segment())
        self.assertEqual([r["starts_on_keyframe"] for r in results], [True, False])
        self.assertTrue(any("keyframe" in p for p in problems))

    def test_multiple_traf_trun_and_moof_are_summed(self):
        seg = (moof(traf(1, 0, [trun(1, [500], first_flags=KEY),
                                trun(1, [500])]))
               + mdat()
               + moof(traf(1, 1000, [trun(2, [500, 500])])) + mdat())
        results, _, _ = self.check([seg], init_segment())
        self.assertEqual(results[0]["duration_s"], 2.0)
        self.assertEqual(results[0]["fragments"], 2)

    def test_muxed_segment_defaults_to_first_video_track(self):
        init = init_segment(((2, 48000, b"soun"), (1, 1000, b"vide")))
        seg = (moof(traf(2, 0, [trun(1, [96000], first_flags=KEY)]),
                    traf(1, 0, [trun(2, [1000, 1000], first_flags=KEY)])) + mdat())
        results, problems, notes = self.check([seg], init)
        self.assertEqual(results[0]["track_id"], 1)
        self.assertEqual(results[0]["duration_s"], 2.0)
        self.assertEqual(problems, [])
        self.assertTrue(any("2 tracks" in n for n in notes), notes)
        results, _, _ = self.check([seg], init, track_id=2)
        self.assertEqual(results[0]["track_id"], 2)
        self.assertEqual(results[0]["duration_s"], 2.0)

    def test_unknown_track_id_is_rejected(self):
        with self.assertRaises(cmafcheck.SegmentError):
            self.check([simple_segment(0, [1000, 1000])], init_segment(),
                       track_id=9)

    def test_segment_without_init_needs_timescale(self):
        seg = simple_segment(0, [1000, 1000])
        proc = self.cli(self.write("a.m4s", seg))
        self.assert_rejected(proc)
        self.assertIn("--timescale", proc.stderr)

    def test_a6_sidx_uses_its_own_timescale(self):
        seg = sidx(90000, 180000) + simple_segment(2000, [1000, 1000])
        _, problems, _ = self.check([seg], init_segment(), target=2.0)
        self.assertEqual(problems, [])
        bad = sidx(90000, 90000) + simple_segment(2000, [1000, 1000])
        _, problems, _ = self.check([bad], init_segment(), target=2.0)
        self.assertTrue(any("sidx" in p for p in problems), problems)

    def test_sidx_version_0(self):
        seg = sidx(1000, 2000, version=0) + simple_segment(2000, [1000, 1000])
        _, problems, _ = self.check([seg], init_segment(), target=2.0)
        self.assertEqual(problems, [])

    def test_natural_sort_in_cli(self):
        init = self.write("init.mp4", init_segment())
        names = []
        for i in range(12):
            names.append(self.write(f"seg_{i}.m4s",
                                    simple_segment(i * 2000, [1000, 1000])))
        proc = self.cli("--init", init, "--target", "2", "--json", *sorted(names))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
