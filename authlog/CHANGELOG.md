# Changelog

## authlog-v1.0.0 (2026-11-25)

- A synthetic SSH host whose sshd lines (Failed and Accepted sign-ins) go to standard output, with
  ambient sign-ins and a burst of failures on request; no control at all.
- `verify.py` in three modes: `--in-process`, `--local` and in Docker.
- The Compose label `bounded-response.attach: "logs:auth"`: `bounded-agent attach` with no argument
  finds the host by it and reads its output with the auth format, observed only.
