# Security Policy

## Supported versions

Security fixes are applied to the latest minor release on `main`.

| Version | Supported |
| ------- | --------- |
| 0.2.x   | yes       |
| 0.1.x   | no        |

## Scope

`cmafcheck` parses untrusted MP4 / CMAF segment files and HLS playlists, so any crash, hang, unbounded memory allocation, path traversal or unexpected file read on crafted input is treated as a security bug.

`grainbench` invokes `ffmpeg` and `ffprobe` as subprocesses using argument lists (never a shell). Any argument injection or unintended file overwrite is also in scope.

## Reporting a vulnerability

Do **not** open a public issue for a security vulnerability.

Report it privately using GitHub Security Advisories:

https://github.com/vitroyfix/grainbench/security/advisories/new

Include:

- A short description of the problem and impact
- A minimal reproducer (synthetic bytes or a small command; never copyrighted media)
- Your Python, `ffmpeg` and OS versions

You should receive an acknowledgement within 7 days. Once a fix is ready, a new release and advisory will be published.
