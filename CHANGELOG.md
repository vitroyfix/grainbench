# Changelog

All notable changes to grainbench are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-16

### Added

- `grainbench`: average bitrate (Mbps) and duration reporting per encode (stdout and `--json`), plus `--target-mbps N` to warn without failing when an encode exceeds a bitrate budget.
- `grainbench`: `--grain-sweep N,N,...` to encode the baseline once and compare multiple grain levels in a single table and JSON output (mutually exclusive with `--grain`).
- `grainbench`: `--grain-denoise {0,1}` (default `1`) controlling SVT-AV1 `film-grain-denoise`.
- `grainbench`: `--grain` guidance in `--help` and a non-fatal warning above level 15 noting noise stacking and waxy faces.
- `grainbench`: `--start SECONDS` and `--duration SECONDS` to sample a slice from a long input.
- `grainbench`: colour metadata reporting (`pix_fmt`, `color_range`, `color_space`, `color_primaries`, `color_transfer`) on input and outputs, explicit colour flag passthrough to `ffmpeg`, and mismatch warnings.
- `grainbench`: `--overwrite` flag to explicitly allow replacing existing output files.
- `--version` on both `grainbench` and `cmafcheck`, and a `python -m grainbench` module entry point.
- `cmafcheck`: `--playlist FILE.m3u8` to read HLS media playlist `#EXTINF` durations as per-segment targets (and `#EXT-X-MAP` init segment when `--init` is omitted).
- `cmafcheck`: `--track-id N`, `--max-bytes N`, and `--debug` (shows full traceback on parse errors).
- Documentation and community files: `docs/judging-quality.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, GitHub issue/PR templates, `.github/dependabot.yml`, and a `ruff` lint job in CI.

### Changed

- **Overwrite protection (`grainbench`):** `grainbench` now refuses to overwrite existing output files by default (exit status `2`, checking every planned output before any encode begins); add --overwrite to re-run an identical v0.1.0 command.
- **Text report format (`grainbench`):** the text report now includes average bitrate (`Mbps`) and colour metadata lines (with an informational `pixel format:` line for `yuv420p -> yuv420p10le`), and the grain summary line now reads `film-grain=N (denoise=D):`. Scripts should use `--json` for stable parsing.
- **Numeric validation (`grainbench` & `cmafcheck`):** out-of-range options are now rejected up front with a one-line error and exit status `2` (`--crf` 0–63, `--grain` / `--grain-sweep` 0–50, `--preset` from the installed encoder or 0–13 fallback, `--segment-seconds > 0`, `--target-mbps > 0`, `--start >= 0`, `--duration > 0`; `cmafcheck` `--target > 0`, `--tolerance >= 0`, `--timescale > 0`, `--max-bytes > 0`).
- **Muxed segments (`cmafcheck`):** defaults to the first video track (`vide`) instead of whichever `traf` appeared first, prints the checked track ID, and warns when multiple tracks are present.

### Fixed

- `grainbench`: safe handling of input and output paths starting with `-` (`-i` and `./` prefix), clean exit-2 error when `--output-dir` is a file, clean handling of `0/0` frame rates, and concise stderr tails on `ffmpeg`/`ffprobe` failures.
- `grainbench`: encodes now write to a temporary file in the output directory and atomically rename into place on success; failed or interrupted (`Ctrl+C`) encodes clean up temporary files and never destroy a previously good file.
- `cmafcheck`: `sidx` `earliest_presentation_time` is now converted to seconds using the `sidx` box's own timescale rather than comparing raw ticks to `tfdt`; zero timescales in `mdhd` and `sidx` are rejected.
- Docs: verified SVT-AV1 `scd=0` behaviour on a hard-cut clip and corrected the v0.1.0 claim that `scd=0` aligns keyframes (segment alignment comes from the fixed GOP length; observation recorded in `notes/debugging-log.md`).

### Security

- `cmafcheck`: hardened MP4 box parsing against hostile or corrupted input — every read is bounds-checked, `trun` durations without per-sample fields are computed arithmetically instead of looping, `trun` per-sample array counts are verified against remaining box bytes, limits cap file size, box count, nesting depth and sample count, parse failures exit `2` with a one-line error and no traceback, and `--playlist` rejects URLs, absolute paths and `..` traversal.
- CI: restricted workflow permissions to `contents: read` and pinned third-party GitHub Actions to full commit SHAs.

## [0.1.0] - 2026-12-16

### Added

- Initial public release of `grainbench` (two-encode 10-bit SVT-AV1 film grain size comparison) and `cmafcheck` (hand-parsed CMAF / fragmented-MP4 segment checker).
- Synthetic fixture generator (`fixtures/make_av1_fixtures.sh`), `unittest` suite, `Makefile`, `pyproject.toml`, MIT licence, and GitHub Actions test matrix.
