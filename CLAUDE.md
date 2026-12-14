# CLAUDE.md

`usage` shares two things: rules of thumb for spending a Claude Code plan well, and the two
scripts that measured them. It installs as a Claude Code plugin whose hooks run `usage.py`. It is
public; the owner's own readings and ledger are not in it.

## Non-negotiables

- **Nothing private.** No cap, no dollars-per-1 % figure, no plan name, and no project, spec
  or session name from the owner's work. A ledger row in the rules of thumb is anonymised.
- **No dependencies.** `usage.py` runs with `uv run --no-project python usage.py` on Python
  3.11; pytest and ruff are dev tools only. `statusline.py` imports nothing from `usage.py`,
  so it starts fast.
- **Local inputs only.** The scripts read the local transcripts, the status line's input, what
  the user types, and one undocumented local file: `cachedUsageUtilization` in `~/.claude.json`.
  A change in its shape must fall back to typed figures, never crash. They never read the login
  token or call an endpoint; to refresh the cache they run `claude -p /usage`, which does.
- **A hook never stops a session.** `--ledger-row` catches its own failures and exits 0;
  `--session-start` keeps the last reading when its refresh fails or times out.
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
- A saved reading is set against dollars spent in its own window up to the minute it was read,
  not up to now.
- The cache's `fetchedAtMs` appears to change only when the user opens `/usage` (seen once, not
  tested). Its `limits` rows are
  `session`, `weekly_all` and `weekly_scoped` (the model's week, named by `display_name`).
- Mythos is the same model as Fable, so its replies count toward Fable's week.
- `SessionStart` fires for the lead only. Its `claude -p /usage` refresh starts a session that
  fires `SessionStart` again, so the child runs with `USAGE_REFRESHING` set and the hook returns.
- `SubagentStop` gives `agent_transcript_path` and `effort` as `{"level": "high"}`; a hook finds
  the `claude` binary in `CLAUDE_CODE_EXECPATH`, which VS Code sets and `PATH` may lack.

## Where things are

| Path | What |
| :-- | :-- |
| `skills/model-choice/rules-of-thumb.md` | The roles, the model and effort for each, the cost rules, two ledger rows |
| `skills/model-choice/SKILL.md`, `skills/reading/SKILL.md` | The plugin's two skills: load the rules; take a reading now |
| `.claude-plugin/` | The plugin manifest and a one-plugin marketplace (source `./`) |
| `hooks/hooks.json` | `SessionStart` runs `usage.py --session-start`; `SubagentStop` runs `--ledger-row` |
| `usage.py` | `read_replies`, `price_for`, `reply_cost` and `PRICES`; `cached_reading`, `refresh_cache`, `status_line_reading`, `load_reading`; `weekly_window_start`, `five_hour_window_start`; `calibrate`, `save_calibrations`, `estimate`; `ledger_row`, `append_ledger_row`; `main` prints the windows with estimates, a calibration, the days and one session |
| `statusline.py` | `status_line` saves `rate_limits` to `~/.claude/usage_limits.json` and returns the line shown |
| `tests/test_usage.py` | Component identities, closed-form window starts and estimates, end-to-end runs |
| `README.md` | How to run the script and read its figures; ccusage, ccmeter and WeekToken |
