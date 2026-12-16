# Audit of grainbench v0.1.0

Scope: every tracked file at commit 9a18dda. Baseline: `make test` passes (7 tests) before any change.
Evidence below was produced by running the code (probe scripts, real ffmpeg).

## Summary

| ID | Pri | Area | Finding | Breaks v0.1.0 behaviour? |
|----|-----|------|---------|--------------------------|
| A1 | P0 | cmafcheck | `trun` sample count is trusted: a 20-byte file declaring 50,000,000 samples hangs (timeout after 20 s, exit 124) and grows memory without bound | no |
| A2 | P0 | cmafcheck | Only `ParseError`, `OSError`, `struct.error` are caught. `IndexError`, `ValueError`, `MemoryError`, `OverflowError` from hostile input would escape as tracebacks (exit 1, not the documented 2) | exit code on hostile files only |
| A3 | P1 | cmafcheck | Whole file is read into memory with no size cap | no |
| A4 | P1 | cmafcheck | No limit on boxes parsed or on `trak`/`traf` counts | no |
| A5 | P1 | cmafcheck | Track choice is silent: the first `traf` track wins, even for muxed audio+video segments | no |
| A6 | P1 | cmafcheck | `sidx` timescale is ignored when comparing earliest presentation time with `tfdt` | rare false flag |
| A7 | P1 | cmafcheck | Timescale 0 / sample size fields are not validated; `mdhd` read can go past the box | no |
| B1 | P1 | bench | `ffprobe` is given the path as a positional argument: `--input=-clip.mp4` fails with "Missing argument for option" | no |
| B2 | P1 | bench | Numeric options are not validated: `--segment-seconds 0` or negative is accepted (GOP silently clamps to 1), `--crf 999` reaches ffmpeg | rejecting out-of-range values |
| B3 | P1 | bench | `--output-dir` that is an existing file ends in a `FileExistsError` traceback | error text only |
| B4 | P1 | bench | `-y` overwrites existing outputs silently | **yes: re-running the same command now needs `--overwrite`** |
| B5 | P1 | bench | Partial outputs are left behind on ffmpeg failure and on Ctrl+C (traceback, exit 1) | cleanup only |
| B6 | P1 | bench | `r_frame_rate` of `0/0` raises `ZeroDivisionError` (traceback) | error text only |
| B7 | P1 | bench | ffmpeg failure prints the whole stderr, not a short tail | text only |
| B8 | P1 | bench | Two inputs with the same stem share output names | covered by B4 |
| C1 | P1 | docs | README, help and report claim `scd=0` "keeps keyframes segment-aligned". Not verified, to be tested (see debugging log) | docs only |
| C2 | P2 | docs | Audio is dropped (`-an`) but this is not documented | docs only |
| D1 | P1 | project | No `--version`, no `python -m grainbench` | additive |
| D2 | P1 | ci | No `permissions:`, actions pinned to tags, no lint job, no dependabot | n/a |
| D3 | P2 | tests | Fixture clip generation runs inside the test class; encoder tests are the only coverage of `bench` argument handling | n/a |
| D4 | P2 | project | `pyproject.toml` has no `[dev]` extra, no classifiers, no URLs | n/a |

Checked and fine: no `shell=True` anywhere; all subprocess calls use argument lists;
paths with spaces, quotes and unicode work (the argument list is passed verbatim);
`--input -x.mp4` is rejected by argparse with a clear message, `--input=-x.mp4` reaches ffmpeg correctly
(`-i` takes the next argument) but not ffprobe (B1). Box nesting is not recursive (fixed-depth parse), so
5000-deep nested `moof` boxes do not recurse. Natural sort cannot raise `TypeError` (str and int alternate at fixed positions).
Random-byte and truncation fuzzing of a real segment (9000 cases) produced no unexpected exceptions; only the header-targeted case A1 hangs.

## Details

### A1 (P0) cmafcheck: unbounded `trun` sample count
`grainbench/cmafcheck.py` `parse_trun` loops `for _ in range(count)` with `count` read straight from the file,
and appends to a list even when no per-sample fields are present, so no `struct.error` ever ends the loop.
Evidence: `moof/traf/(tfhd,tfdt,trun)` of 118 bytes with `sample_count=50,000,000` and trun flags 0:
`timeout 20 python3 -m grainbench.cmafcheck --timescale 1000 hang.m4s` exits 124.
Fix: reject counts whose minimum encoded size exceeds the remaining box bytes; stop materialising per-sample lists
(aggregate duration and first flags while iterating), and add a global cap on samples.

### A2 (P0) cmafcheck: exceptions outside the documented set
`main()` catches `(ParseError, OSError, struct.error)`. Reads such as `data[s]` on a box that ends at the buffer
end raise `IndexError`; arithmetic can raise `OverflowError`; large allocations `MemoryError`.
Fix: bounds-check every read through one helper that raises `ParseError`, and a last-resort handler in `main()`
that prints a one-line error and exits 2.

### A3/A4 (P1) cmafcheck: resource limits
Files are read fully. Add `--max-bytes` style cap (default 512 MiB per file), maximum box count (1,000,000)
and maximum nesting depth (16) as named constants.

### A5 (P1) cmafcheck: ambiguous track choice
A muxed segment with video and audio `traf` boxes is checked on whichever comes first. Add `--track-id`; when a
segment has more than one track and none was chosen, print a one-line note naming the track used and the others.

### A6/A7 (P1) cmafcheck: sidx timescale, zero timescale
Compare `sidx` earliest time scaled by its own timescale. Reject timescale 0.

### B1 (P1) bench: ffprobe positional path
Evidence: `grainbench --input=-dash.mp4` prints `error: ffprobe failed on -dash.mp4: Missing argument for option 'dash.mp4'`.
Fix: pass the input as `-i PATH` to ffprobe (verified supported), and always give ffmpeg/ffprobe an absolute or `./`-prefixed path.

### B2 (P1) bench: option validation
Evidence: `--segment-seconds 0` ran two encodes with GOP 1 and exit 0.
Fix: argparse types with ranges: crf 0-63, preset 0-13, grain 0-50, segment-seconds > 0, start >= 0, duration > 0.

### B3, B5, B6, B7 (P1) bench: error handling
Evidence for B3: `--output-dir afile` prints a traceback ending in `FileExistsError: [Errno 17]`.
Fix: explicit checks and messages, a `try/finally` that removes partial outputs on failure and on `KeyboardInterrupt`
(exit 130), `0/0` rejected with a message, stderr tail limited to the last 15 lines.

### B4 (P1) bench: silent overwrite — needs the owner's decision
Evidence: `-y` in `build_command`. Re-running the same command replaces both encodes without notice.
Refusing by default is the requested behaviour but changes what a user re-running a v0.1.0 command sees:
it will exit 1 with "output exists; use --overwrite". Proposed: refuse by default and add `--overwrite`
(old behaviour), listed under "Changed" in the changelog.

### C1 (P1) docs: `scd=0` claim
To be measured on a clip with hard scene cuts; see `notes/debugging-log.md`.

### D2 (P1) CI
`actions/checkout@v4` and `actions/setup-python@v5` are mutable tags; no `permissions:` block (defaults may grant write);
no lint job; no dependabot config.
</Content>
