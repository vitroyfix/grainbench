"""Regression tests for the grainbench CLI hardening (B1-B8). Stdlib only.

Tests that run a real encode use a tiny synthetic clip and skip with a clear
message when ffmpeg or libsvtav1 is unavailable.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grainbench import bench  # noqa: E402


def have_svtav1():
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                         capture_output=True, text=True, check=False).stdout
    return "libsvtav1" in out


SKIP_MSG = "ffmpeg with libsvtav1 is not available; skipping encoder tests"


def make_tiny_clip(path, seconds=2):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", f"testsrc2=size=160x96:rate=24:duration={seconds}",
         "-c:v", "ffv1", "-f", "matroska", path],
        check=True, capture_output=True)


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


class Workdir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gb_hard_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def cli(self, *args, cwd=None):
        env = dict(os.environ, PYTHONPATH=ROOT)
        return subprocess.run(
            [sys.executable, "-m", "grainbench.bench", *args],
            cwd=cwd or self.tmp, capture_output=True, text=True,
            timeout=180, env=env)

    def assert_usage_error(self, proc, *needles):
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        for n in needles:
            self.assertIn(n, proc.stderr)


class UnitTest(Workdir):
    def test_stderr_tail_drops_banner_and_limits_lines(self):
        text = "Svt[info]: banner\n" + "\n".join(f"line {i}" for i in range(40))
        tail = bench.stderr_tail(text)
        self.assertNotIn("Svt[info]", tail)
        self.assertEqual(len(tail.splitlines()), bench.STDERR_TAIL_LINES)
        self.assertTrue(tail.endswith("line 39"))

    def test_b6_zero_over_zero_frame_rate_is_a_clean_error(self):
        fake = SimpleNamespace(returncode=0, stderr="",
                               stdout=json.dumps(
                                   {"streams": [{"r_frame_rate": "0/0"}]}))
        with mock.patch.object(bench.subprocess, "run", return_value=fake):
            with self.assertRaises(bench.BenchError) as ctx:
                bench.detect_fps("x.mkv")
        self.assertIn("frame rate", str(ctx.exception))

    def _fake_run(self, tmp_content, returncode=0, raises=None):
        def run(cmd, **kwargs):
            out = cmd[-1]
            with open(out, "wb") as fh:
                fh.write(tmp_content)
            if raises:
                raise raises
            return SimpleNamespace(returncode=returncode, stdout="",
                                   stderr="Svt[info]: x\nboom")
        return run

    def _dst_with_good_file(self):
        dst = os.path.join(self.tmp, "out.mp4")
        with open(dst, "wb") as fh:
            fh.write(b"GOOD")
        return dst

    def _leftovers(self):
        return [n for n in os.listdir(self.tmp) if n.endswith(".partial")]

    def test_b5_failed_encode_keeps_previous_file_and_removes_temp(self):
        dst = self._dst_with_good_file()
        with mock.patch.object(bench.subprocess, "run",
                               self._fake_run(b"BAD", returncode=1)):
            with self.assertRaises(bench.BenchError) as ctx:
                bench.encode_to(lambda out: ["ffmpeg", out], dst, True)
        self.assertEqual(read_bytes(dst), b"GOOD")
        self.assertEqual(self._leftovers(), [])
        self.assertIn("boom", str(ctx.exception))
        self.assertNotIn("Svt[info]", str(ctx.exception))

    def test_b5_interrupted_encode_keeps_previous_file_and_removes_temp(self):
        dst = self._dst_with_good_file()
        with mock.patch.object(bench.subprocess, "run",
                               self._fake_run(b"BAD", raises=KeyboardInterrupt())):
            with self.assertRaises(KeyboardInterrupt):
                bench.encode_to(lambda out: ["ffmpeg", out], dst, True)
        self.assertEqual(read_bytes(dst), b"GOOD")
        self.assertEqual(self._leftovers(), [])

    def test_successful_overwrite_replaces_file(self):
        dst = self._dst_with_good_file()
        with mock.patch.object(bench.subprocess, "run",
                               self._fake_run(b"NEW")):
            bench.encode_to(lambda out: ["ffmpeg", out], dst, True)
        self.assertEqual(read_bytes(dst), b"NEW")
        self.assertEqual(self._leftovers(), [])

    def test_no_overwrite_refuses_when_file_appears_mid_run(self):
        dst = self._dst_with_good_file()
        with mock.patch.object(bench.subprocess, "run",
                               self._fake_run(b"NEW")):
            with self.assertRaises(bench.UsageError):
                bench.encode_to(lambda out: ["ffmpeg", out], dst, False)
        self.assertEqual(read_bytes(dst), b"GOOD")
        self.assertEqual(self._leftovers(), [])


@unittest.skipUnless(have_svtav1(), SKIP_MSG)
class ValidationTest(Workdir):
    def test_out_of_range_values_exit_2_with_one_line(self):
        cases = [
            (["--crf", "64"], "--crf 64"),
            (["--crf", "-1"], "--crf -1"),
            (["--grain", "51"], "--grain 51"),
            (["--segment-seconds", "0"], "--segment-seconds 0"),
            (["--segment-seconds", "-4"], "--segment-seconds -4"),
            (["--segment-seconds", "nan"], "--segment-seconds nan"),
            (["--preset", "99"], "--preset 99"),
        ]
        for extra, needle in cases:
            with self.subTest(extra):
                proc = self.cli("--input", "whatever.mkv", *extra)
                self.assert_usage_error(proc, needle)
                self.assertEqual(len(proc.stderr.strip().splitlines()), 1)

    def test_preset_range_comes_from_the_encoder(self):
        low, high = bench.detect_preset_range()
        self.assertLess(low, high)
        self.assertGreaterEqual(high, 12)


@unittest.skipUnless(have_svtav1(), SKIP_MSG)
class EncodeBehaviourTest(Workdir):
    def setUp(self):
        super().setUp()
        self.clip = os.path.join(self.tmp, "clip.mkv")
        make_tiny_clip(self.clip)
        self.out = os.path.join(self.tmp, "out")

    def run_bench(self, *extra):
        return self.cli("--input", self.clip, "--output-dir", self.out,
                        "--preset", "13", "--segment-seconds", "1", *extra)

    def test_b4_refuses_to_overwrite_then_overwrite_works(self):
        first = self.run_bench("--json")
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.run_bench()
        self.assert_usage_error(second, "clip.baseline.mp4", "--overwrite")
        self.assertEqual(len(second.stderr.strip().splitlines()), 1)
        third = self.run_bench("--overwrite")
        self.assertEqual(third.returncode, 0, third.stderr)
        self.assertEqual([n for n in os.listdir(self.out)
                          if n.endswith(".partial")], [])

    def test_b4_checks_every_output_before_any_encode(self):
        os.makedirs(self.out)
        existing = os.path.join(self.out, "clip.grain8.mp4")
        with open(existing, "wb") as fh:
            fh.write(b"KEEP")
        proc = self.run_bench()
        self.assert_usage_error(proc, "clip.grain8.mp4", "--overwrite")
        self.assertFalse(os.path.exists(
            os.path.join(self.out, "clip.baseline.mp4")),
            "baseline must not be encoded when a later output is blocked")
        self.assertEqual(read_bytes(existing), b"KEEP")

    def test_b3_output_dir_that_is_a_file(self):
        path = os.path.join(self.tmp, "afile")
        with open(path, "w", encoding="utf-8"):
            pass
        proc = self.cli("--input", self.clip, "--output-dir", path)
        self.assert_usage_error(proc, "not a directory")
        self.assertEqual(len(proc.stderr.strip().splitlines()), 1)

    def test_b1_input_path_starting_with_dash(self):
        dashed = os.path.join(self.tmp, "-dash clip.mkv")
        shutil.copy(self.clip, dashed)
        proc = self.cli("--input=-dash clip.mkv", "--output-dir", self.out,
                        "--preset", "13", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["input"], "-dash clip.mkv")

    def test_unicode_quotes_and_spaces_in_names(self):
        name = os.path.join(self.tmp, "clïp \"q\" 'x'.mkv")
        shutil.copy(self.clip, name)
        proc = self.cli("--input", name, "--output-dir", self.out,
                        "--preset", "13", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_input_is_exit_1_one_line(self):
        proc = self.cli("--input", "nope.mkv")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
