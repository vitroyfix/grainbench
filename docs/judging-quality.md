# Judging AV1 film grain synthesis by eye

`grainbench` deliberately does **not** compute VMAF, PSNR or SSIM. Synthesized film grain is random at the pixel level: it aims to look statistically similar to the original grain, not pixel-identical. Full-reference metrics compare pixels directly, so they penalize synthesized grain even when it looks better to a viewer.

Judge quality with a visual A/B test instead.

## 1. Pick the hardest scene

Do not evaluate on a bright, static shot. Use `--start` and `--duration` to cut 10 to 20 seconds from the most demanding part of your source:

- **Dark areas and shadow gradients** — denoising errors and banding show up here first.
- **Visible film grain** — mid-tones like walls, skies and skin reveal whether grain texture feels natural or artificial.
- **High motion and fine detail** — faces, foliage, hair and fabric expose over-smoothing.

## 2. Match bitrate, not CRF

A baseline encode and a film-grain-synthesis encode at the same `--crf` will usually have different bitrates. Comparing a 2.5 Mbps encode against a 4.0 Mbps encode tells you little about whether grain synthesis helped.

Either:

- Pick a target bitrate and adjust `--crf` on the baseline or grain encode until both land within roughly 5% of the same average Mbps (reported by `grainbench`), or
- Decide whether the smaller grain-synthesis file at the same CRF looks indistinguishable from the larger baseline.

## 3. Compare on the display you actually care about

Watch the clips at normal viewing distance on the screen your viewers will use (a living-room TV, a laptop panel, a phone), not zoomed 400% on a paused frame. Film grain is temporal: single-frame screenshots miss swimming grain, flickering blocks, and texture stability across motion.

## 4. Confirm the player actually renders film grain

Some hardware decoders and older software builds ignore AV1 film grain metadata, or have a toggle that disables grain synthesis. Before judging an encode as "too smooth", verify your player is actually applying grain:

- In `mpv`, check that `--vd-lavc-film-grain` is not disabled (or compare software decoding with `dav1d` against hardware decoding).
- On a browser or TV, compare against a software decode (`mpv --hwdec=no`) of the same file. If software decode shows grain and the target device looks completely smooth, the device is skipping grain synthesis.

## 5. Failure modes to watch for

- **Waxy or plastic faces (over-denoising).** When `--grain` is set too high (often above 15) with `--grain-denoise 1`, the denoiser strips real skin pores, hair and fine texture before encoding, and the synthesized grain does not bring that detail back. Lower `--grain` (try 6 to 12 for typical live action) or test `--grain-denoise 0`.
- **Noise stacking (double grain).** Happens when real grain survives the encoder *and* synthesized grain is added on top — common with `--grain-denoise 0` at high grain levels, or when `--grain` is set much higher than the source's actual grain. The picture looks fizzier and harsher than the source.
- **Static or "stuck" grain.** Synthesized grain should move naturally from frame to frame. If it looks like a fixed pattern pasted on the lens during pans, the grain level is too high for the content (common on clean digital video or 2D animation; use a lower level or turn grain synthesis off).
