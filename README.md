# usage

What Claude Code costs you, and how to spend it: [rules of thumb](rules-of-thumb.md) for picking
a model and effort for each subagent, and the two small scripts that measured them.

## The rules

[`rules-of-thumb.md`](rules-of-thumb.md) says which model suits which role (writer, checker,
judge, cold reader), what each typically costs, and how to keep a lead session cheap. Each rule
has the measurement behind it. Start there.

## The scripts

`usage.py` reads the transcripts Claude Code keeps under `~/.claude/projects/` and prices every
model reply at API rates. `statusline.py` is a status line that saves the plan percentages
Claude Code hands it, so `usage.py` can calibrate without you typing them. Both need Python
3.11 and no packages.

```sh
uv run --no-project python usage.py                  # this week, this 5-hour window, each day
uv run --no-project python usage.py --session <id>   # one session, by agent
uv run --no-project python usage.py --calibrate      # with the reading the status line saved
uv run --no-project python usage.py --calibrate 25 14 --fable 28   # with a /usage reading
```

Set the status line in `~/.claude/settings.json`:

```json
"statusLine": {"type": "command", "command": "python /path/to/statusline.py"}
```

- **The dollars are a proxy.** A subscription is not billed by the token; API-rate dollars are
  a steady unit for comparing one task with another.
- **`--calibrate` turns a usage reading into dollars per 1 %.** The script divides the dollars
  it counted in each window by the window's percentage. With no figures it uses the status
  line's last reading, if that is under an hour old, against the dollars spent up to the minute
  it was saved. Otherwise give the weekly and 5-hour percentages that `/usage` shows.
- **The status line knows two windows.** Claude Code passes it the 5-hour and 7-day
  percentages and reset times, after a session's first reply. A model's own weekly window is
  only on `/usage`: give it with `--fable`, and name the model with `--model-window`.
- **Only a terminal session runs a status line.** The VS Code extension does not, so a
  reading goes stale while you work only there.
- **Every calibration is a lower bound.** Only this machine's Claude Code is in the logs; use
  on another computer or on claude.ai moves the percentage and not the dollars.
- **The rate drifts.** Keep each reading with its date, and trust the recent ones.
- **Without a status line, tell it your resets once.** `--weekly-reset "Fri 11:00"` and
  `--five-hour-reset 15:20` are saved in `~/.claude/usage_reset.json`. Past a known 5-hour
  reset the script estimates the next one and says so.
- **Check `PRICES`.** The rates at the top of the script are entered by hand. A model with no
  price counts as $0, and the script names it.

A calibration log needs one row a reading:

| Date, time | Weekly % | $ | $ per 1 % | Model % | $ | $ per 1 % | 5-hour % (reset) | $ | $ per 1 % |
| :-- | --: | --: | --: | --: | --: | --: | :-- | --: | --: |
| 2026-01-05 10:00 | 20 | 50.00 | 2.50 | 10 | 12.00 | 1.20 | 40 (13:30) | 30.00 | 0.75 |

The row is made up, to show the columns.

## Other tools

- [ccusage](https://github.com/ryoppippi/ccusage) reads the same transcripts and reports tokens
  and dollars, with more views than this script.
- [ccmeter](https://github.com/iteebz/ccmeter) polls the usage percentages and calibrates
  dollars per 1 % by itself. It calls an undocumented endpoint with your Claude login token;
  the scripts here use only the transcripts and the documented status line input.

## Tests

```sh
uv run pytest
uv run ruff check
```

MIT licence.
