---
name: reading
description: Take a fresh Claude Code usage reading (the 5-hour, weekly and model-weekly percentages), calibrate the usage estimates against it, and show each window's estimate and pace. Use when asked how much usage is left, before a costly delegation, or when the session-start reading is missing or over an hour old.
---

Run `uv run --no-project python "${CLAUDE_PLUGIN_ROOT}/usage.py" --session-start`. It opens
`/usage` in a headless Claude Code when the cached reading is over an hour old, calibrates
against it, and prints each window's dollars and estimated percentage.

- **"no reading in the last hour"**: the refresh failed. Ask the user for the three figures
  `/usage` shows (weekly, model-weekly, 5-hour) and run the script with `--calibrate W F S`.
- **A 5-hour reset marked "estimated"**: show the user the time it assumed. If they give the
  real one, rerun with `--five-hour-reset HH:MM`.
- **One session by agent**: add `--session <session id>`.

Report the three percentages and the pace in one line.
