# Contributing to grainbench

- Python 3.10+, **standard library only**. No runtime dependencies. ffmpeg and ffprobe are the only external tools.
- Every script is a command-line tool built with `argparse`. No hardcoded paths; use arguments or environment variables.
- **Synthetic fixtures only.** Never commit media (`.mp4`, `.mkv`, `.m4s`, `.png`) or anything under `fixtures/out/`.
- No secrets, tokens or personal paths in committed files.
- One logical change per commit, with a message that says what changed.

## Running the tests

```sh
make fixtures
make test
```

Tests that need the `libsvtav1` encoder skip with a clear message when it is not available.

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
