# usage

What Claude Code costs you, and how to spend it: [rules of thumb](rules-of-thumb.md) for picking
a model and effort for each subagent, and the two small scripts that measured them.

## The rules

[`rules-of-thumb.md`](rules-of-thumb.md) says which model suits which role (writer, checker,
judge, cold reader), what each typically costs, and how to keep a lead session cheap. Each rule
has the measurement behind it. Start there.

## The scripts

`usage.py` reads the transcripts Claude Code keeps under `~/.claude/projects/` and prices every
model reply at API rates. Each calibration is kept, so a plain run estimates every window's
percentage from the transcripts alone. `statusline.py` is an optional status line that saves
the percentages Claude Code hands it. Both need Python 3.11 and no packages.

```sh
uv run --no-project python usage.py                  # each window's $ and estimated %, each day
uv run --no-project python usage.py --session <id>   # one session, by agent
uv run --no-project python usage.py --calibrate      # with the reading Claude Code cached
uv run --no-project python usage.py --calibrate 25 28 14   # with /usage's weekly, Fable, 5-hour
uv run --no-project python usage.py --logs ~/.claude/projects --logs ~/other-machine/projects
```

- **The dollars are a proxy.** A subscription is not billed by the token; API-rate dollars are
  a steady unit for comparing one task with another.
- **`--calibrate` turns a usage reading into dollars per 1 %.** The script divides the dollars
  spent in each window by its percentage. With no figures it uses the newest reading under an
  hour old, against the dollars spent up to the minute it was read.
- **Claude Code caches all three percentages.** Opening `/usage` saves the 5-hour, weekly and
  model-weekly figures, to one decimal, with their resets, in `~/.claude.json`. The script reads
  them there, in VS Code too. The cache is undocumented: if its shape changes, type the figures.
- **The status line knows two windows**, the 5-hour and 7-day, and runs only in a terminal.
  The script takes whichever reading is newer, window by window.
- **Readings are kept** in `~/.claude/usage_calibrations.json`. An estimate uses the median of
  the last ten, prints their range, and the pace: percent used minus percent of the window gone.
- **Every calibration is a lower bound.** Only this machine's Claude Code is in the logs; use
  on another computer or on claude.ai moves the percentage and not the dollars. `--logs` adds
  another machine's transcripts.
- **With no reading, tell it your resets once.** `--weekly-reset "Fri 11:00"` and
  `--five-hour-reset 15:20` are saved in `~/.claude/usage_reset.json`. Past a known 5-hour
  reset the script estimates the next one and says so.
- **Check `PRICES`.** The rates at the top of the script are entered by hand. A dated id takes
  its family's price; fast mode is doubled and a web search is a cent. A model with no price
  counts as $0, and the script names it.

Set the status line, if you use one, in `~/.claude/settings.json`:

```json
"statusLine": {"type": "command", "command": "python /path/to/statusline.py"}
```

## Other tools

- [ccusage](https://github.com/ryoppippi/ccusage) reads the same transcripts and reports tokens
  and dollars, with more views than this script.
- [ccmeter](https://github.com/iteebz/ccmeter) polls the usage percentages and calibrates
  dollars per 1 % by itself. It calls an undocumented endpoint with your Claude login token;
  the scripts here read only local files: the transcripts, the status line input and the cache.
- [WeekToken](https://github.com/3dnow/claude-mods) shows the pace of each window above the
  prompt; it is where the cache in `~/.claude.json` was found.

## Tests

```sh
uv run pytest
uv run ruff check
```

MIT licence.
