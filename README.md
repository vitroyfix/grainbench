# grainbench

Two small, zero-dependency Python CLIs for AV1 streaming work:

- **`grainbench`** encodes a clip with 10-bit SVT-AV1 (`libsvtav1`), with and without film grain synthesis (or across a `--grain-sweep`), and reports file sizes, average bitrate (Mbps), bytes saved, and colour metadata.
- **`cmafcheck`** parses CMAF / fragmented-MP4 segments by hand and checks that they are streaming-clean: a keyframe at every segment start, continuous `tfdt` timestamps, `sidx` agreement, and no duration drift (optionally driven by an HLS `--playlist`).

**Status & key limitations (v0.2.0):** Early open-source release, Python 3.10+, standard library only at runtime (`ffmpeg` and `ffprobe` are the only external tools). Not published to PyPI — clone and run or install locally. `grainbench` drops audio (`-an`), does not compute VMAF (see [docs/judging-quality.md](docs/judging-quality.md)), and has not been verified for HDR10 mastering-display or content-light-level SEI passthrough. Savings depend heavily on the source: largest on grainy film, small or negative on clean or animated video.

## Why it exists

AV1 film grain synthesis strips grain before encoding, codes the cleaner picture, and lets the decoder re-synthesize grain on playback. Whether that actually saves bytes — and at what grain level — depends on the clip. `grainbench` measures it directly on your own footage.

Broken CMAF segments (a segment not starting on a keyframe, a `tfdt` gap, or drifting durations) cause playback stalls and seek errors. `cmafcheck` catches them without external MP4 tools.

## Install

Nothing is published to PyPI. Clone and run directly:

```sh
git clone https://github.com/vitroyfix/grainbench.git
cd grainbench
python3 -m grainbench --help
python3 -m grainbench.cmafcheck --help
```

Or install locally in a virtual environment to get the `grainbench` and `cmafcheck` console scripts:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install .
grainbench --version
cmafcheck --version
```

You need `ffmpeg` and `ffprobe` on `PATH` with `libsvtav1`. Check with `ffmpeg -hide_banner -encoders | grep svtav1`. On Fedora, install ffmpeg from RPM Fusion (`sudo dnf install ffmpeg --allowerasing`). `cmafcheck` needs no external tools.

## Quick start

```sh
make fixtures   # generate synthetic clips into fixtures/out/
python3 -m grainbench --input fixtures/out/grainy.mp4 --output-dir fixtures/out/bench --grain-sweep 4,8,12
make test
```

## Usage

### `grainbench` (or `python3 -m grainbench`)

```
grainbench --input VIDEO [--output-dir DIR] [--crf N] [--preset N]
           [--grain N | --grain-sweep N,N,...] [--grain-denoise {0,1}]
           [--segment-seconds S] [--start S] [--duration S]
           [--target-mbps N] [--overwrite] [--json] [--version]
```

- Encodes with 10-bit SVT-AV1 (`-pix_fmt yuv420p10le`), dropping audio (`-an`).
- Detects frame rate with `ffprobe` and sets GOP = `round(fps * --segment-seconds)`, which keeps keyframes aligned to segment boundaries (`scd=0` is kept as harmless; SVT-AV1 does not insert keyframes at scene changes regardless of `scd`, see [notes/debugging-log.md](notes/debugging-log.md)).
- **Defaults:** `--crf 32` (0–63), `--preset 8` (validated against the installed encoder, or 0–13 fallback), `--grain 8` (0–50), `--grain-denoise 1`, `--segment-seconds 4`, `--output-dir` from `GRAINBENCH_OUT` or current directory.
- **Grain guidance:** roughly `8` for live action with normal grain, `10–15` for noisier film sources, lower for 2D animation. Levels above `15` print a warning about possible noise stacking and waxy faces.
- **Overwrite safety:** `grainbench` refuses to overwrite existing output files by default (checking every planned output before encoding starts, writing to a temporary file first and renaming only on success); add --overwrite to re-run an identical v0.1.0 command.
- **Quality:** VMAF is deliberately not computed because it misleads on grain synthesis. Judge quality visually at matched bitrate — see [docs/judging-quality.md](docs/judging-quality.md).
- **Exit status:** `0` success, `1` runtime failure (missing tool, missing input, ffmpeg/ffprobe error), `2` usage or validation error (including existing output without `--overwrite`), `130` interrupted (`Ctrl+C`).

#### Real example: `--grain-sweep` and bitrate report

Run on the synthetic grainy fixture (480x270, 8 s, 24 fps):

```
$ python3 -m grainbench --input fixtures/out/grainy.mp4 --output-dir fixtures/out/sweep_demo --grain-sweep 4,8,12
input:            fixtures/out/grainy.mp4
fps / GOP:        24.000 / 96 frames (4 s segments)
crf / preset:     32 / 8
input color:      yuv420p / unknown / unknown / unknown / unknown
pixel format:     yuv420p -> yuv420p10le (10-bit encode)
grain-denoise:    1

level           bytes     Mbps        saved        %  path
baseline       565198    0.565            -        -  fixtures/out/sweep_demo/grainy.baseline.mp4
4              577673    0.578       -12475   -2.21%  fixtures/out/sweep_demo/grainy.grain4.mp4
8              566193    0.566         -995   -0.18%  fixtures/out/sweep_demo/grainy.grain8.mp4
12             557957    0.558        +7241   +1.28%  fixtures/out/sweep_demo/grainy.grain12.mp4
output color:     yuv420p10le / tv / unknown / unknown / unknown

Note: VMAF is not computed because it misleads on grain synthesis. Judge quality by visual A/B at matched bitrate.
```

Because this synthetic clip is `testsrc2` plus uniform digital noise (not real film grain), savings are small or negative. It verifies the tooling, not real-world film savings. Because the input colour tags are `unknown` and `yuv420p -> yuv420p10le` is the intended 10-bit encode, no colour warning is emitted.

#### Real example: colour metadata check on an HDR10-tagged clip

Run on a synthetic 10-bit clip tagged `tv` / `bt2020nc` / `bt2020` / `smpte2084` (480x270, 4 s, 24 fps):

```
$ python3 -m grainbench --input fixtures/out/hdr10_synth.mp4 --output-dir fixtures/out/hdr_demo --preset 8
input:            fixtures/out/hdr10_synth.mp4
fps / GOP:        24.000 / 96 frames (4 s segments)
crf / preset:     32 / 8
input color:      yuv420p10le / tv / bt2020nc / bt2020 / smpte2084
baseline:         278103 bytes  0.556 Mbps  (fixtures/out/hdr_demo/hdr10_synth.baseline.mp4)
  color:          yuv420p10le / tv / bt2020nc / bt2020 / smpte2084
film-grain=8 (denoise=1): 284749 bytes  0.569 Mbps  (fixtures/out/hdr_demo/hdr10_synth.grain8.mp4)
  color:          yuv420p10le / tv / bt2020nc / bt2020 / smpte2084
saved:            -6646 bytes (-2.39%)
Note: VMAF is not computed because it misleads on grain synthesis. Judge quality by visual A/B at matched bitrate.
```

All five colour fields matched on both outputs with zero warnings.

### `cmafcheck` (or `python3 -m grainbench.cmafcheck`)

```
cmafcheck [SEGMENT ...] [--playlist FILE.m3u8] [--init init.mp4]
          [--timescale N] [--target SECONDS] [--tolerance SECONDS]
          [--track-id N] [--max-bytes N] [--no-sort] [--debug]
          [--json] [--version]
```

- Parses `moov`/`trak`/`mdhd`/`hdlr`/`trex`, `moof`, `traf`, `tfhd`, `tfdt` (v0 and v1), `trun`, and `sidx` (v0 and v1) by hand using the standard library.
- Reports byte size, duration, keyframe start, `tfdt` continuity across segments, `sidx` earliest presentation time consistency (in the `sidx` timescale), and drift against target length.
- On muxed segments, defaults to the first video track (`vide`), prints the checked track ID, and warns when multiple tracks are present; use `--track-id N` to select another track.
- `--playlist FILE.m3u8` reads local HLS media playlists to supply per-segment target durations from `#EXTINF` (and auto-resolves `#EXT-X-MAP` when `--init` is omitted). Remote URLs, absolute paths, `..` traversal, and master playlists are rejected.
- Treats segment files as untrusted input: bounds-checks every read and caps file size (`--max-bytes`, default 512 MiB), box count, nesting depth, and sample count.
- **Exit status:** `0` clean, `1` segment problems found, `2` unparseable input or usage error (pass `--debug` for the full Python traceback).

#### Real example: `--playlist` and a missing segment

```
$ python3 -m grainbench.cmafcheck --playlist fixtures/out/hls/index.m3u8
checked track ID 1
segment                              bytes   dur(s)  key  tfdt gap(s)  drift(s)  status
bench/fixtures/out/hls/seg_0.m4s    126464    2.000  yes            -    +0.000  ok
bench/fixtures/out/hls/seg_1.m4s    134899    2.000  yes       +0.000    +0.000  ok
bench/fixtures/out/hls/seg_2.m4s    131235    2.000  yes       +0.000    +0.000  ok
bench/fixtures/out/hls/seg_3.m4s    136743    2.000  yes       +0.000    +0.000  ok

CLEAN

$ python3 -m grainbench.cmafcheck --init fixtures/out/hls/init.mp4 --target 2 --no-sort fixtures/out/hls/seg_0.m4s fixtures/out/hls/seg_2.m4s
checked track ID 1
segment                              bytes   dur(s)  key  tfdt gap(s)  drift(s)  status
fixtures/out/hls/seg_0.m4s          126464    2.000  yes            -    +0.000  ok
fixtures/out/hls/seg_2.m4s          131235    2.000  yes       +2.000    +0.000  tfdt discontinuity of +2.000 s

1 problem(s) found
```

## Limitations

- **Source dependence:** film grain synthesis saves the most on genuinely grainy film sources and little (or negative) on clean digital video or 2D animation.
- **Synthetic fixtures:** `fixtures/make_av1_fixtures.sh` adds synthetic noise to `testsrc2`, which is not real film grain. It tests the tooling, not real savings.
- **Visual fidelity:** synthesized grain is statistically modelled, not pixel-identical to the source. No quality metric is computed — see [docs/judging-quality.md](docs/judging-quality.md).
- **HDR static metadata:** colour signalling (`pix_fmt`, `color_range`, `color_space`, `color_primaries`, `color_transfer`) is checked and passed explicitly, but mastering-display colour volume (`MDCV`) and content light level (`CLL`) passthrough have **not** been verified and should not be assumed.
- **Video-only benchmark:** `grainbench` drops audio (`-an`).
- **`cmafcheck` scope:** checks one track per invocation, reads local HLS media playlists only (not multivariant/master playlists, remote URLs, byte-range segments, or DASH manifests).

## Prior art

Netflix has deployed AV1 film grain synthesis in production, SVT-AV1 supports it natively, and Av1an supports grain tables. `grainbench` is a small open tool for measuring savings and checking CMAF segment cleanliness on your own clips, not a new codec technique.

## Roadmap

- [x] Multi-level grain sweep on a single clip (`--grain-sweep`; tests chosen levels on one clip, not automatic per-title decision-making)
- [x] HLS media playlist support in `cmafcheck` (`--playlist`)
- [ ] Automatic per-title grain level selection
- [ ] Prefetching web player
- [ ] Native player

## Contributing & Security

- Contributions: see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- Security issues (especially `cmafcheck` parser bugs on untrusted files): see [SECURITY.md](SECURITY.md).
- Release history: see [CHANGELOG.md](CHANGELOG.md).

## Licence

MIT. See [LICENSE](LICENSE).
