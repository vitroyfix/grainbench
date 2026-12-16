"""Tests for grainbench v0.2.0 features (bitrate, grain guidance, denoise,
sweep, start/duration, colour metadata, version/entrypoint). Stdlib only.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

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


def make_clip(path, seconds=3, hdr=False):
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
        "-i", f"testsrc2=size=160x96:rate=24:duration={seconds}",
    ]
    if hdr:
        cmd += [
            "-vf", "setparams=range=tv:color_primaries=bt2020:"
                   "color_trc=smpte2084:colorspace=bt2020nc",
            "-pix_fmt", "yuv420p10le",
            "-color_range", "tv", "-colorspace", "bt2020nc",
            "-color_primaries", "bt2020", "-color_trc", "smpte2084",
            "-c:v", "libx264", "-crf", "18", path,
        ]
    else:
        cmd += ["-c:v", "ffv1", "-f", "matroska", path]
    subprocess.run(cmd, check=True, capture_output=True)


def run_cli(*args, cwd=None):
    env = dict(os.environ, PYTHONPATH=ROOT)
    return subprocess.run(
        [sys.executable, "-m", "grainbench.bench", *args],
        cwd=cwd or ROOT, capture_output=True, text=True,
        timeout=180, env=env)


class BitrateUnitTest(unittest.TestCase):
    def test_compute_mbps(self):
        self.assertAlmostEqual(bench.compute_mbps(125_000, 1.0), 1.0)
        self.assertIsNone(bench.compute_mbps(1000, 0.0))
        self.assertIsNone(bench.compute_mbps(1000, None))

    def test_target_mbps_validation(self):
        for bad in ("0", "-1", "nan", "inf"):
            with self.subTest(bad=bad):
                args = bench.build_parser().parse_args(
                    ["--input", "x.mp4", "--target-mbps", bad])
                with self.assertRaises(bench.UsageError):
                    bench.validate_args(args, (0, 13))

    def test_grain_guidance_help_and_warning(self):
        help_text = bench.build_parser().format_help()
        self.assertIn("10-15", help_text)
        self.assertIn("2D animation", help_text)
        self.assertEqual(bench.grain_warnings([8, 15]), [])
        warns = bench.grain_warnings([16, 25])
        self.assertEqual(len(warns), 2)
        self.assertIn("noise stacking", warns[0])
        self.assertIn("waxy faces", warns[0])

    def test_grain_denoise_command_flag(self):
        cmd0 = bench.build_command("in.mp4", "out.mp4", 32, 8, 96, 8, 0)
        self.assertTrue(any("film-grain=8:film-grain-denoise=0" in x for x in cmd0))
        cmd1 = bench.build_command("in.mp4", "out.mp4", 32, 8, 96, 8, 1)
        self.assertTrue(any("film-grain=8:film-grain-denoise=1" in x for x in cmd1))
        cmd_base = bench.build_command("in.mp4", "out.mp4", 32, 8, 96, None, 0)
        self.assertFalse(any("film-grain" in x for x in cmd_base))

    def test_grain_sweep_parsing_and_mutual_exclusion(self):
        self.assertEqual(bench.parse_grain_sweep("4,8,12"), [4, 8, 12])
        self.assertEqual(bench.parse_grain_sweep("0, 15, 50"), [0, 15, 50])
        for bad in ("", "4,,8", "a,8", "4,4", "4,51", "-1,8"):
            with self.subTest(bad=bad):
                with self.assertRaises(bench.UsageError):
                    bench.parse_grain_sweep(bad)
        proc = run_cli("--input", "x.mp4", "--grain", "8", "--grain-sweep", "4,8")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not allowed with argument", proc.stderr)

    def test_start_and_duration_validation(self):
        for extra in (["--start", "-1"], ["--start", "nan"],
                      ["--duration", "-2"], ["--duration", "0"],
                      ["--duration", "inf"]):
            with self.subTest(extra=extra):
                args = bench.build_parser().parse_args(
                    ["--input", "x.mp4", *extra])
                with self.assertRaises(bench.UsageError):
                    bench.validate_args(args, (0, 13))
        cmd = bench.build_command("in.mp4", "out.mp4", 32, 8, 96, None,
                                  start=1.5, duration=2.0)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertGreater(cmd.index("-t"), cmd.index("-i"))

    def test_color_warnings_and_explicit_flags(self):
        hdr = {
            "pix_fmt": "yuv420p10le",
            "color_range": "tv",
            "color_space": "bt2020nc",
            "color_primaries": "bt2020",
            "color_transfer": "smpte2084",
        }
        self.assertEqual(bench.color_warnings("baseline", hdr, dict(hdr)), [])
        # Losing a known HDR tag warns
        dropped = dict(hdr, color_transfer="unknown")
        warns = bench.color_warnings("baseline", hdr, dropped)
        self.assertEqual(len(warns), 1)
        self.assertIn("color_transfer smpte2084 -> unknown", warns[0])
        # Changing a known HDR tag to a different value warns
        changed = dict(hdr, color_primaries="bt709", color_space="bt709")
        warns2 = bench.color_warnings("baseline", hdr, changed)
        self.assertEqual(len(warns2), 1)
        self.assertIn("color_primaries bt2020 -> bt709", warns2[0])
        self.assertIn("color_space bt2020nc -> bt709", warns2[0])
        # Untagged input (unknown tags + yuv420p -> yuv420p10le) produces no warning
        untagged = {
            "pix_fmt": "yuv420p",
            "color_range": "unknown",
            "color_space": "unknown",
            "color_primaries": "unknown",
            "color_transfer": "unknown",
        }
        out_untagged = dict(untagged, pix_fmt="yuv420p10le", color_range="tv")
        self.assertEqual(
            bench.color_warnings("baseline", untagged, out_untagged), [])
        # Unexpected pix_fmt loss (e.g. 4:2:2 -> 4:2:0) still warns
        src_422 = dict(hdr, pix_fmt="yuv422p10le")
        self.assertTrue(bench.color_warnings("baseline", src_422, hdr))
        cmd = bench.build_command("in.mp4", "out.mp4", 32, 8, 96, None, color=hdr)
        self.assertIn("-color_primaries", cmd)
        self.assertIn("bt2020", cmd)
        self.assertIn("-color_trc", cmd)
        self.assertIn("smpte2084", cmd)

    def test_version_and_module_entrypoint(self):
        from grainbench import __version__
        env = dict(os.environ, PYTHONPATH=ROOT)
        for mod, name in (("grainbench", "grainbench"),
                          ("grainbench.bench", "grainbench"),
                          ("grainbench.cmafcheck", "cmafcheck")):
            with self.subTest(mod=mod):
                proc = subprocess.run(
                    [sys.executable, "-m", mod, "--version"],
                    cwd=ROOT, capture_output=True, text=True, env=env)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), f"{name} {__version__}")


@unittest.skipUnless(have_svtav1(), SKIP_MSG)
class FeaturesEncodeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.mkdtemp(prefix="gb_feat_shared_")
        cls.clip = os.path.join(cls.shared, "clip.mkv")
        make_clip(cls.clip, seconds=3)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gb_feat_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_bitrate_and_target_mbps_warning(self):
        out = os.path.join(self.tmp, "br")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--target-mbps", "0.001", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        for key in ("baseline", "grain_synthesis"):
            self.assertGreater(data[key]["duration_s"], 2.0)
            self.assertGreater(data[key]["mbps"], 0.0)
            expected = round(data[key]["bytes"] * 8.0 / data[key]["duration_s"]
                             / 1_000_000.0, 3)
            self.assertAlmostEqual(data[key]["mbps"], expected, places=2)
        self.assertEqual(data["target_mbps"], 0.001)
        self.assertGreaterEqual(len(data["warnings"]), 2)
        self.assertIn("exceeds --target-mbps", proc.stderr)

        # Text report prints Mbps too
        out2 = os.path.join(self.tmp, "br_txt")
        proc2 = run_cli(
            "--input", self.clip, "--output-dir", out2,
            "--preset", "10", "--segment-seconds", "1",
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertIn("Mbps", proc2.stdout)

    def test_high_grain_warns_without_refusing(self):
        out = os.path.join(self.tmp, "hi_grain")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--grain", "20", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["grain"], 20)
        self.assertIn("noise stacking", proc.stderr)
        self.assertIn("waxy faces", proc.stderr)
        self.assertTrue(any("waxy faces" in w for w in data["warnings"]))

    def test_grain_denoise_zero_cli(self):
        out = os.path.join(self.tmp, "dn0")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--grain-denoise", "0", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["grain_denoise"], 0)
        bad = run_cli("--input", self.clip, "--grain-denoise", "2")
        self.assertEqual(bad.returncode, 2)

    def test_grain_sweep_checks_last_output_before_baseline(self):
        out = os.path.join(self.tmp, "sweep_blocked")
        os.makedirs(out)
        blocker = os.path.join(out, "clip.grain12.mp4")
        with open(blocker, "wb") as fh:
            fh.write(b"KEEP")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--grain-sweep", "4,8,12",
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("clip.grain12.mp4", proc.stderr)
        self.assertIn("--overwrite", proc.stderr)
        self.assertFalse(os.path.exists(os.path.join(out, "clip.baseline.mp4")),
                         "baseline must not be encoded when any sweep file exists")

    def test_grain_sweep_table_and_json(self):
        out = os.path.join(self.tmp, "sweep_json")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--grain-sweep", "4,8,16", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual([r["grain"] for r in data["sweep"]], [4, 8, 16])
        self.assertIn("waxy faces", proc.stderr)
        files = sorted(os.listdir(out))
        self.assertEqual(
            files,
            ["clip.baseline.mp4", "clip.grain16.mp4", "clip.grain4.mp4", "clip.grain8.mp4"],
        )
        # Re-run text mode with --overwrite to verify comparison table
        proc2 = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--grain-sweep", "4,8", "--overwrite",
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertIn("level", proc2.stdout)
        self.assertIn("baseline", proc2.stdout)
        self.assertIn("Mbps", proc2.stdout)

    def test_start_and_duration_slice(self):
        out = os.path.join(self.tmp, "slice")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--start", "1", "--duration", "1", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["start_seconds"], 1.0)
        self.assertEqual(data["duration_seconds"], 1.0)
        self.assertAlmostEqual(data["baseline"]["duration_s"], 1.0, delta=0.15)
        self.assertAlmostEqual(data["grain_synthesis"]["duration_s"], 1.0, delta=0.15)

    def test_hdr10_color_metadata_preserved(self):
        hdr_clip = os.path.join(self.tmp, "hdr.mp4")
        make_clip(hdr_clip, seconds=1, hdr=True)
        out = os.path.join(self.tmp, "hdr_out")
        proc = run_cli(
            "--input", hdr_clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        expected = {
            "pix_fmt": "yuv420p10le",
            "color_range": "tv",
            "color_space": "bt2020nc",
            "color_primaries": "bt2020",
            "color_transfer": "smpte2084",
        }
        self.assertEqual(data["input_color"], expected)
        self.assertEqual(data["baseline"]["color"], expected)
        self.assertEqual(data["grain_synthesis"]["color"], expected)
        self.assertEqual(data["warnings"], [])

    def test_untagged_input_emits_no_color_warning(self):
        out = os.path.join(self.tmp, "untagged")
        proc = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--duration", "1", "--json",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["warnings"], [])
        self.assertNotIn("warning:", proc.stderr)

        # Text report prints yuv420p -> yuv420p10le as an informational line
        proc_txt = run_cli(
            "--input", self.clip, "--output-dir", out,
            "--preset", "10", "--segment-seconds", "1",
            "--duration", "1", "--overwrite",
        )
        self.assertEqual(proc_txt.returncode, 0, proc_txt.stderr)
        self.assertNotIn("warning:", proc_txt.stderr)
        self.assertIn("yuv420p -> yuv420p10le", proc_txt.stdout)


if __name__ == "__main__":
    unittest.main()
