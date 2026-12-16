# Debugging Log

Measured findings recorded while building and auditing grainbench.

## 2026-12-16 — `scd=0` does not control keyframe alignment in SVT-AV1 (audit C1)

- **Claim in v0.1.0:** README and `grainbench` output stated that `scd=0` keeps keyframes segment-aligned.
- **Experiment:** Built a 12-second 24 fps synthetic clip (`320x180`) by concatenating four distinct 3-second `lavfi` sources (`testsrc2`, `mandelbrot`, `smptebars`, `life`), giving hard scene cuts at 3.0 s, 6.0 s and 9.0 s. Confirmed source keyframes with `ffprobe -v error -select_streams v:0 -skip_frame nokey -show_entries frame=pts_time -of csv=p=0`:
  - Source `cuts.mp4`: `0.000000`, `3.000000`, `6.000000`, `9.000000`
- **Encodes:** Encoded with `ffmpeg 8.1.3` / `SVT-AV1 Encoder Lib v3.1.2`, `-crf 35 -preset 8 -g 240 -pix_fmt yuv420p10le`, once with `-svtav1-params keyint=240:scd=0` and once with `-svtav1-params keyint=240:scd=1` (10 s GOP).
- **Measured keyframe `pts_time`:**
  - `scd=0`: `0.000000`, `10.000000`
  - `scd=1`: `0.000000`, `10.000000`
  - With `scd=1`, SVT-AV1 logged: `Svt[warn]: SVT-AV1 has an integrated mode decision mechanism to handle scene changes and will not insert a key frame at scene changes`.
- **Outcome:** Segment alignment comes from the fixed GOP length (`fps x segment_seconds`), not from `scd=0`. `scd=0` is harmless to keep in `-svtav1-params`; docs and CLI report text are corrected to attribute alignment to the GOP length.

## 2026-12-16 — SVT-AV1 version difference between local tests and CI

- **Local environment:** `ffmpeg 8.1.3` with `SVT-AV1 Encoder Lib v3.1.2` (Fedora).
- **CI environment (`ubuntu-latest`):** Ubuntu's `ffmpeg` package with `libsvtav1enc2 2.3.0+dfsg-1build1`.
- **Implication:** Exact encoded byte sizes, preset mapping warnings, or supported `-svtav1-params` / preset ranges can differ between 3.1.2 and 2.3.0. If a test fails only in CI, check this SVT-AV1 version difference first.
