---
name: Bug report
about: Report a crash, wrong measurement, or unexpected behaviour
title: ""
labels: bug
assignees: ""
---

## Summary

A short description of what went wrong.

## Environment

- **grainbench version:** (`grainbench --version` or commit hash)
- **OS:** (e.g. Fedora 42, Ubuntu 24.04, macOS 15)
- **Python version:** (`python3 --version`)
- **ffmpeg version:** (`ffmpeg -version | head -n 1`)
- **SVT-AV1 version:** (shown in `ffmpeg -hide_banner -h encoder=libsvtav1` or SVT startup log)

## Command run

```sh
# Exact command (redact any private paths)
```

## Actual output

```
# Paste stdout and stderr (re-run cmafcheck with --debug if a parse error looks like a bug)
```

## Expected output

What you expected to happen instead.

## Reproducer

If the bug happens on a specific clip or segment, describe how to reproduce it with synthetic ffmpeg input if possible. Do not attach copyrighted media.
