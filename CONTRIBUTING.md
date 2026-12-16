# Contributing to grainbench

Thank you for helping improve grainbench. By participating, you agree to abide by the [Code of Conduct](CODE_OF_CONDUCT.md) and license your contributions under the [MIT License](LICENSE).

## Setup

Clone the repository and (optionally) install it in editable mode inside a virtual environment:

```sh
git clone https://github.com/vitroyfix/grainbench.git
cd grainbench
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
```

The `[dev]` extra installs `ruff` for linting only. Runtime code has **zero** third-party dependencies.

You need `ffmpeg` and `ffprobe` on `PATH` with the `libsvtav1` encoder to run the encoder tests. On Fedora, use `ffmpeg` from RPM Fusion (`sudo dnf install ffmpeg --allowerasing`).

## Running tests and lint

```sh
make fixtures   # optional: generate synthetic clips into fixtures/out/
make test       # runs the full unittest suite
ruff check .    # optional: lint check (also run in CI)
```

Tests that require `libsvtav1` skip cleanly with a clear message when the encoder is unavailable. The `cmafcheck` byte-level, playlist, and fuzz tests always run with no external tools.

## Style and safety rules

- **Python 3.10+, standard library only at runtime.** No third-party runtime dependencies; `ffmpeg` and `ffprobe` are the only external tools.
- **`argparse` CLIs.** No hardcoded paths; configure via CLI flags or environment variables.
- **Subprocess safety.** Always pass argument lists to `subprocess.run`, never `shell=True`. Guard paths that may start with `-`.
- **Untrusted MP4 / playlist input.** Treat every file read by `cmafcheck` as untrusted: bounds-check every read, cap resource usage, and fail with exit status `2` and a one-line message instead of a traceback.
- **No committed media.** Never commit `.mp4`, `.mkv`, `.m4s`, `.png`, or anything under `fixtures/out/`. Use synthetic fixtures only.
- **No secrets or personal paths** in committed files.
- **Small logical commits.** One concern per commit, with a clear message describing what changed.

## How to add a test

- Pure `cmafcheck` parser tests belong in `tests/test_cmafcheck_hardening.py` or `tests/test_cmafcheck_playlist.py`, using the box builders in `tests/cmafhelpers.py`.
- `grainbench` CLI validation, error-handling and safety tests belong in `tests/test_bench_hardening.py`.
- Feature tests belong in `tests/test_bench_features.py`.
- Gate tests that invoke `libsvtav1` with `@unittest.skipUnless(have_svtav1(), SKIP_MSG)` so CI and contributors without SVT-AV1 still get a clean pass on everything else.
- Every bug fix needs a regression test that fails before the fix and passes after it.
