# grainbench

Two small command-line tools for AV1 streaming work:

- `grainbench` encodes a clip twice with 10-bit SVT-AV1, with and without film grain synthesis, and reports the size difference.
- `cmafcheck` reads CMAF / fragmented-MP4 segments and checks they are streaming-clean: a keyframe at every segment start, continuous timestamps, no duration drift.

Python 3.10+, standard library only. `ffmpeg` and `ffprobe` are the only external tools.

## Why it exists

Film grain synthesis lets an encoder strip grain, code the cleaner picture, and have the decoder re-synthesize grain. That can save bytes, but how many depends heavily on the clip. `grainbench` measures it on your own material. Segment problems (a segment that does not start on a keyframe, a timestamp gap, drifting durations) cause stalls and glitches in players, and `cmafcheck` finds them.

## Install

Nothing is published to PyPI. Clone and run:

```sh
git clone https://github.com/vitroyfix/grainbench.git
cd grainbench
python3 -m grainbench.bench --help
python3 -m grainbench.cmafcheck --help
```

Optionally `pip install .` to get the `grainbench` and `cmafcheck` commands.

You need ffmpeg built with `libsvtav1`. Check with `ffmpeg -hide_banner -encoders | grep svtav1`. On Fedora, use ffmpeg from RPM Fusion (`sudo dnf install ffmpeg --allowerasing`).

## Quick start

```sh
make fixtures     # synthetic clips into fixtures/out/
python3 -m grainbench.bench --input fixtures/out/grainy.mp4 --output-dir fixtures/out/bench
make test
```

## Usage

### grainbench

```
grainbench --input VIDEO [--output-dir DIR] [--crf N] [--preset N]
           [--grain N] [--segment-seconds S] [--json]
```

- Two encodes, both `-pix_fmt yuv420p10le`: a baseline, and one with `-svtav1-params film-grain=<N>:film-grain-denoise=1`.
- fps is detected with ffprobe; GOP = fps x `--segment-seconds`, which keeps keyframes segment-aligned (SVT-AV1 does not insert keyframes at scene changes regardless of `scd`; `scd=0` is kept as harmless).
- Defaults: `--crf 32`, `--preset 8`, `--grain 8`, `--segment-seconds 4`. The output directory defaults to the `GRAINBENCH_OUT` environment variable, then the current directory.
- VMAF is deliberately not computed: it misleads on grain synthesis. Judge quality by visual A/B at matched bitrate.

Real run on the synthetic grainy fixture (480x270, 8 s, 24 fps):

```
$ python3 -m grainbench.bench --input fixtures/out/grainy.mp4 --output-dir fixtures/out/bench
input:            fixtures/out/grainy.mp4
fps / GOP:        24.000 / 96 frames (4 s segments, scd=0)
crf / preset:     32 / 8
baseline:         565198 bytes  (fixtures/out/bench/grainy.baseline.mp4)
film-grain=8:    566193 bytes  (fixtures/out/bench/grainy.grain8.mp4)
saved:            -995 bytes (-0.18%)
Note: VMAF is not computed because it misleads on grain synthesis. Judge quality by visual A/B at matched bitrate.
```

Here grain synthesis saved nothing (slightly larger output). That is expected for this clip: it is `testsrc2` plus uniform noise, which is not film grain, so the grain model does not fit it. This is a tooling test, not a measure of real savings.

### cmafcheck

```
cmafcheck SEGMENT [SEGMENT ...] [--init init.mp4] [--timescale N]
          [--target SECONDS] [--tolerance SECONDS] [--no-sort] [--json]
```

Per segment it reports byte size, duration, whether it starts on a keyframe, the `tfdt` gap to the previous segment, and drift against the target length. Segments are naturally sorted unless `--no-sort`. Exit status is 0 when clean, 1 when problems are found, 2 when a file cannot be parsed.

Real run on four 2-second fMP4 segments (cut with ffmpeg `-f hls -hls_segment_type fmp4`), then with `seg_1` left out to simulate a lost segment:

```
$ cmafcheck --init init.mp4 --target 2 seg_*.m4s
segment                              bytes   dur(s)  key  tfdt gap(s)  drift(s)  status
fixtures/out/hls/seg_0.m4s          126464    2.000  yes            -    +0.000  ok
fixtures/out/hls/seg_1.m4s          134899    2.000  yes       +0.000    +0.000  ok
fixtures/out/hls/seg_2.m4s          131235    2.000  yes       +0.000    +0.000  ok
fixtures/out/hls/seg_3.m4s          136743    2.000  yes       +0.000    +0.000  ok

CLEAN

$ cmafcheck --init init.mp4 --target 2 --no-sort seg_0.m4s seg_2.m4s
segment                              bytes   dur(s)  key  tfdt gap(s)  drift(s)  status
fixtures/out/hls/seg_0.m4s          126464    2.000  yes            -    +0.000  ok
fixtures/out/hls/seg_2.m4s          131235    2.000  yes       +2.000    +0.000  tfdt discontinuity of +2.000 s

1 problem(s) found
```

Boxes (`moov`/`trex`/`mdhd`, `moof`, `traf`, `tfhd`, `tfdt`, `trun`, `sidx`) are parsed by hand. Only the first track in each segment is checked.

## Limitations

- Savings from grain synthesis are largest on grainy film sources and small on clean or animated content. It can even be negative.
- The fixtures use synthetic noise. They are not real film grain, so they test the tooling and not real savings.
- Synthesized grain is not pixel-identical to the source grain; it only looks statistically similar.
- No quality metric is computed. Compare visually at matched bitrate.
- `cmafcheck` checks the first track only, and does not read HLS playlists or DASH manifests.

## Prior art

Netflix has deployed AV1 film grain synthesis in production, SVT-AV1 supports it, and Av1an supports grain tables. grainbench is a small open tool for measuring savings and checking segment cleanliness on your own clips. It is not a new codec technique.

## Roadmap

- [ ] Prefetching web player
- [ ] Native player
- [ ] Per-title grain level sweep

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Standard library only, `argparse` CLIs, synthetic fixtures only.

## Licence

MIT. See [LICENSE](LICENSE).
