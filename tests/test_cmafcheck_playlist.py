"""Tests for cmafcheck --playlist (HLS media playlist per-segment targets)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cmafhelpers import init_segment, simple_segment  # noqa: E402


class PlaylistTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cmaf_pl_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, data):
        path = os.path.join(self.tmp, name)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode) as fh:
            fh.write(data)
        return path

    def cli(self, *args):
        env = dict(os.environ, PYTHONPATH=ROOT)
        return subprocess.run(
            [sys.executable, "-m", "grainbench.cmafcheck", *args],
            cwd=ROOT, capture_output=True, text=True, timeout=30, env=env)

    def test_playlist_supplies_variable_per_segment_targets_and_init(self):
        self.write("init.mp4", init_segment())
        self.write("seg_0.m4s", simple_segment(0, [1000, 1000]))
        self.write("seg_1.m4s", simple_segment(2000, [1500, 1500]))
        self.write("seg_2.m4s", simple_segment(5000, [500, 500]))
        pl = self.write(
            "index.m3u8",
            "#EXTM3U\n"
            "#EXT-X-VERSION:7\n"
            '#EXT-X-MAP:URI="init.mp4"\n'
            "#EXTINF:2.000,\nseg_0.m4s\n"
            "#EXTINF:3.000,\nseg_1.m4s\n"
            "#EXTINF:1.000,\nseg_2.m4s\n"
            "#EXT-X-ENDLIST\n",
        )
        proc = self.cli("--playlist", pl, "--json")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["clean"])
        self.assertEqual([s["duration_s"] for s in data["segments"]], [2.0, 3.0, 1.0])
        self.assertEqual([s["drift_s"] for s in data["segments"]], [0.0, 0.0, 0.0])

    def test_playlist_flags_drift_against_extinf_even_on_last_segment(self):
        self.write("init.mp4", init_segment())
        self.write("seg_0.m4s", simple_segment(0, [1000, 1000]))
        self.write("seg_1.m4s", simple_segment(2000, [1000, 1000]))
        pl = self.write(
            "index.m3u8",
            "#EXTM3U\n"
            '#EXT-X-MAP:URI="init.mp4"\n'
            "#EXTINF:2.000,\nseg_0.m4s\n"
            "#EXTINF:3.000,\nseg_1.m4s\n",
        )
        proc = self.cli("--playlist", pl, "--json")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertFalse(data["clean"])
        self.assertTrue(any("drift" in p for p in data["problems"]))

    def test_playlist_with_explicit_segment_paths(self):
        init = self.write("init.mp4", init_segment())
        s0 = self.write("seg_0.m4s", simple_segment(0, [1000, 1000]))
        s1 = self.write("seg_1.m4s", simple_segment(2000, [1500, 1500]))
        pl = self.write(
            "index.m3u8",
            "#EXTM3U\n"
            "#EXTINF:2.000,\nseg_0.m4s\n"
            "#EXTINF:3.000,\nseg_1.m4s\n",
        )
        proc = self.cli("--init", init, "--playlist", pl, s0, s1)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("CLEAN", proc.stdout)

    def test_rejects_unsafe_uris_master_and_bad_extinf(self):
        cases = {
            "traversal": "#EXTM3U\n#EXTINF:2.0,\n../etc/passwd\n",
            "absolute": "#EXTM3U\n#EXTINF:2.0,\n/etc/passwd\n",
            "url": "#EXTM3U\n#EXTINF:2.0,\nhttps://example.com/seg_0.m4s\n",
            "master": "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\nlow.m3u8\n",
            "neg_extinf": "#EXTM3U\n#EXTINF:-2.0,\nseg_0.m4s\n",
            "nan_extinf": "#EXTM3U\n#EXTINF:nan,\nseg_0.m4s\n",
            "empty": "#EXTM3U\n",
        }
        for name, body in cases.items():
            with self.subTest(name=name):
                pl = self.write(f"{name}.m3u8", body)
                proc = self.cli("--playlist", pl)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)

    def test_cli_numeric_validation(self):
        seg = self.write("seg_0.m4s", simple_segment(0, [1000, 1000]))
        for extra in (["--target", "0"], ["--tolerance", "-1"],
                      ["--timescale", "0"], ["--max-bytes", "0"]):
            with self.subTest(extra=extra):
                proc = self.cli(*extra, seg)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
