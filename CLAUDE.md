# CLAUDE.md

`usage` shares two things: rules of thumb for spending a Claude Code plan well, and the two
scripts that measured them. It is public; the owner's own readings and ledger are not in it.

## Non-negotiables

- **Nothing private.** No cap, no dollars-per-1 % figure, no plan name, and no project, spec
  or session name from the owner's work. A ledger row in `rules-of-thumb.md` is anonymised.
- **No dependencies.** `usage.py` runs with `uv run --no-project python usage.py` on Python
  3.11; pytest and ruff are dev tools only. `statusline.py` imports nothing from `usage.py`,
  so it starts fast.
- **Documented inputs only.** The scripts read the local transcripts, the status line's input
  and what the user types. They never read the login token or call an undocumented endpoint.
- **A rule carries its measurement.** A rule in plain words, then "Example: …" with the number.
- Before you say done: `uv run pytest` and `uv run ruff check`. Conventional Commits.

## Facts no check catches

- A reply appears in more than one transcript; it is counted once, by message id and request id.
- A subagent's transcript is `<project>/<session>/subagents/<agent>.jsonl`, with its
  description and effort in `<agent>.meta.json` beside it.
- Transcript timestamps are UTC; windows and days are local.
- The 5-hour window opens at the first reply after the last one closed, on any machine. The
  script sees only this machine, so past a known reset its window is an estimate.
- The status line's input has `rate_limits` only after a session's first reply, only in a
  terminal session, and without a window whose reset has passed. `resets_at` is Unix seconds.
- A saved reading is set against dollars spent up to the minute it was saved, not up to now.

## Where things are

| Path | What |
| :-- | :-- |
| `rules-of-thumb.md` | The roles, the model and effort for each, the cost rules, two ledger rows |
| `usage.py` | `read_replies`, `reply_cost` and `PRICES`; `load_reading`, `weekly_window_start`, `five_hour_window_start`; `print_calibration`; `main` prints the windows, a calibration, the days and one session |
| `statusline.py` | `status_line` saves `rate_limits` to `~/.claude/usage_limits.json` and returns the line shown |
| `tests/test_usage.py` | Component identities, closed-form window starts, end-to-end runs |
| `README.md` | How to run the script and read its figures; ccusage and ccmeter |
