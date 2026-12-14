"""Claude Code usage from the local transcripts, priced at API rates.

Run: uv run --no-project python usage.py
     [--calibrate]                            with the latest reading: Claude Code's cache, or statusline.py
     [--calibrate WEEKLY MODEL FIVE_HOUR]     with the three figures /usage shows
     [--calibrate WEEKLY FIVE_HOUR] [--fable MODEL_PCT]
     [--model-window claude-fable]            the model with its own weekly window
     [--five-hour-reset 15:20] [--weekly-reset "Fri 11:00"]  saved once given; for no reading
     [--session SESSION_ID] [--logs DIR ...]
     --session-start                           the plugin's SessionStart hook: refresh, calibrate, estimate
     --ledger-row                              the plugin's SubagentStop hook: one ledger row from stdin

Reads every transcript under ~/.claude/projects/ (sessions and their subagents), counts each
model reply once (by message id and request id), and prices its tokens at the API rates below.
The dollars are a proxy for plan usage; `--calibrate` turns a /usage reading into dollars per 1 %
and keeps it, so a later run estimates each percentage from the transcripts alone.
Only this machine's Claude Code use is in the logs, so caps estimated from them are lower bounds.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

PROJECTS = Path.home() / ".claude" / "projects"
STATE_FILE = Path.home() / ".claude" / "usage_reset.json"  # the resets last given
LIMITS_FILE = Path.home() / ".claude" / "usage_limits.json"  # what statusline.py last saved
CLAUDE_JSON = Path.home() / ".claude.json"  # Claude Code caches the /usage figures here
CALIBRATIONS_FILE = Path.home() / ".claude" / "usage_calibrations.json"  # every reading taken
LEDGER_FILE = Path.home() / ".claude" / "usage_ledger.md"  # one row per delegated agent
REFRESHING = "USAGE_REFRESHING"  # set for the `claude -p /usage` child, so its own SessionStart hook stops
REFRESH_TIMEOUT_S = 45  # the SessionStart hook is given 90 s in hooks/hooks.json
READING_MAX_AGE = timedelta(hours=1)  # an older percentage is not calibrated against
RECENT_READINGS = 10  # the rate drifts, so an estimate uses only the latest readings
WEEK, FIVE_HOURS = timedelta(days=7), timedelta(hours=5)
# $ per million tokens: input, output, cache read, 5-minute cache write, 1-hour cache write.
# Entered by hand and last copied 2026-12-11; check them against Anthropic's pricing page.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0, 16.0),
    "claude-mythos-5-2": (8.0, 40.0, 0.20, 10.0, 16.0),
    "claude-fable-5-1": (10.0, 50.0, 0.25, 12.5, 20.0),
    "claude-fable-5": (10.0, 50.0, 1.00, 12.5, 20.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0, 8.0),
    "claude-opus-5": (5.0, 25.0, 0.50, 6.25, 10.0),
    "claude-opus-4-8": (5.0, 25.0, 0.50, 6.25, 10.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5, 4.0),
    "claude-sonnet-5": (2.0, 10.0, 0.20, 2.5, 4.0),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125, 0.20),
}
FAST_MODE = 2.0  # fast mode bills every token at twice the rate
WEB_SEARCH_USD = 0.01  # $10 per 1,000 searches
WEEKLY_RESET = "Fri 11:00"  # local; yours is on /usage, give it once with --weekly-reset
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class Figure(NamedTuple):
    """One window's percentage as read, the window's reset, when it was read, and from where."""

    percent: float
    reset: datetime
    read_at: datetime
    source: str


class Window(NamedTuple):
    """A usage window: its label, its start, the model name prefixes it counts, its length."""

    label: str
    start: datetime
    models: tuple[str, ...]
    length: timedelta


def read_replies(folders: list[Path]) -> list[dict]:
    """Every model reply under some transcripts folders (or in single transcripts), once, with its cost."""
    replies = {}
    paths = [path for item in folders for path in (item.rglob("*.jsonl") if item.is_dir() else [item])]
    for path in paths:
        meta_path = path.with_suffix(".meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        is_subagent = path.parent.name == "subagents"
        session = path.parent.parent.name if is_subagent else path.stem
        agent = path.stem if is_subagent else "lead"
        for line in path.open(encoding="utf-8", errors="replace"):
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = record.get("message") or {}
            usage = message.get("usage")
            model = message.get("model", "")
            if record.get("type") != "assistant" or not usage or model.startswith("<"):
                continue  # "<synthetic>" and its kin are written locally, never billed
            key = (message.get("id") or record.get("uuid"), record.get("requestId"))
            replies[key] = {
                "time": datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")),
                "project": path.parents[2 if is_subagent else 0].name,
                "session": session,
                "agent": agent,
                "description": meta.get("description", ""),
                "effort": meta.get("effort", ""),
                "model": model,
                "output_tokens": usage.get("output_tokens", 0),
                "cost": reply_cost(model, usage),
            }
    return list(replies.values())


def price_for(model: str) -> tuple[float, ...] | None:
    """The PRICES row for a model: its own, or that of the longest key it extends at a hyphen.

    "claude-opus-5-5-20260401" takes "claude-opus-5-5"; "claude-opus-55" takes nothing.
    """
    keys = [key for key in PRICES if model == key or model.startswith(key + "-")]
    return PRICES[max(keys, key=len)] if keys else None


def reply_cost(model: str, usage: dict) -> float:
    """One reply's tokens and web searches at API rates, in dollars (0 for a model with no price)."""
    prices = price_for(model)
    if prices is None:
        return 0.0
    split = usage.get("cache_creation")
    if split:
        write_5m = split.get("ephemeral_5m_input_tokens", 0)
        write_1h = split.get("ephemeral_1h_input_tokens", 0)
    else:  # an older log does not split cache writes by lifetime: price them as 5-minute
        write_5m, write_1h = usage.get("cache_creation_input_tokens", 0), 0
    tokens = (
        usage.get("input_tokens", 0),
        usage.get("output_tokens", 0),
        usage.get("cache_read_input_tokens", 0),
        write_5m,
        write_1h,
    )
    cost = sum((count or 0) * price for count, price in zip(tokens, prices, strict=True)) / 1e6
    if usage.get("speed") == "fast":
        cost *= FAST_MODE
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests", 0) or 0
    return cost + searches * WEB_SEARCH_USD


def load_state() -> dict:
    """The saved resets, or nothing."""
    return json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}


def save_state(**changes: str) -> None:
    """Save some resets and keep the others."""
    STATE_FILE.write_text(json.dumps(load_state() | changes), encoding="utf-8")


def cached_reading(model_name: str) -> dict[str, Figure]:
    """The /usage figures Claude Code caches in ~/.claude.json: 5-hour, weekly and the model's week.

    The cache is undocumented, but it is a local file, and the only source of the model's own
    week besides /usage. If its shape changes this returns nothing and the figures are typed.
    """
    try:
        cache = json.loads(CLAUDE_JSON.read_text(encoding="utf-8"))["cachedUsageUtilization"]
        read_at = datetime.fromtimestamp(cache["fetchedAtMs"] / 1000, tz=UTC).astimezone()
        reading = {}
        for row in cache["utilization"]["limits"]:
            name = {"session": "five_hour", "weekly_all": "weekly"}.get(row["kind"])
            scope = (row.get("scope") or {}).get("model") or {}
            if row["kind"] == "weekly_scoped" and (scope.get("display_name") or "").lower() == model_name:
                name = "model"
            if name and row.get("resets_at"):
                percent = row["percent_precise"] if row.get("percent_precise") is not None else row["percent"]
                reset = datetime.fromisoformat(row["resets_at"]).astimezone()
                reading[name] = Figure(float(percent), reset, read_at, "cache")
        return reading
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return {}


def cache_fetched_at() -> datetime | None:
    """When Claude Code last cached the /usage figures, or None if there is no cache of the known shape."""
    try:
        cache = json.loads(CLAUDE_JSON.read_text(encoding="utf-8"))["cachedUsageUtilization"]
        return datetime.fromtimestamp(cache["fetchedAtMs"] / 1000, tz=UTC).astimezone()
    except (OSError, KeyError, TypeError, ValueError):
        return None


def refresh_cache(now: datetime) -> None:
    """Open /usage in a headless Claude Code, which refreshes the cache without a model reply.

    Skipped when the cache is under an hour old. Any failure leaves the cache as it was.
    """
    fetched = cache_fetched_at()
    claude = os.environ.get("CLAUDE_CODE_EXECPATH") or shutil.which("claude")
    if (fetched and now - fetched < READING_MAX_AGE) or not claude:
        return
    command = [claude, "-p", "--no-session-persistence", "--model", "haiku", "--", "/usage"]
    try:
        subprocess.run(
            command, env=os.environ | {REFRESHING: "1"}, capture_output=True, timeout=REFRESH_TIMEOUT_S
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def status_line_reading() -> dict[str, Figure]:
    """The 5-hour and weekly figures statusline.py last saved."""
    if not LIMITS_FILE.exists():
        return {}
    saved = json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
    read_at = datetime.fromisoformat(saved["saved_at"])
    reading = {}
    for key, name in (("five_hour", "five_hour"), ("seven_day", "weekly")):
        window = saved["rate_limits"].get(key)
        if window:  # a window is absent once its reset has passed
            reset = datetime.fromtimestamp(window["resets_at"], tz=UTC).astimezone()
            reading[name] = Figure(float(window["used_percentage"]), reset, read_at, "status line")
    return reading


def load_reading(model_name: str) -> dict[str, Figure]:
    """Each window's newest figure, from Claude Code's cache or the status line."""
    reading: dict[str, Figure] = {}
    for source in (cached_reading(model_name), status_line_reading()):
        for name, figure in source.items():
            if name not in reading or figure.read_at > reading[name].read_at:
                reading[name] = figure
    return reading


def weekly_window_start(now: datetime, reset: str = WEEKLY_RESET, read: datetime | None = None) -> datetime:
    """The most recent weekly reset at or before now.

    A reset read from /usage fixes it, and recurs every seven days once it has passed.
    With none, the reset is the one given as "Fri 11:00" local.
    """
    if read is not None:
        start = read - WEEK
        return start + WEEK * ((now - start) // WEEK)
    day, clock = reset.split()
    hour, minute = (int(part) for part in clock.split(":"))
    days_back = (now.weekday() - WEEKDAYS.index(day[:3].lower())) % 7
    start = (now - timedelta(days=days_back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return start - WEEK if start > now else start


def five_hour_window_start(now: datetime, reset: str | None, replies: list[dict]) -> tuple[datetime, str]:
    """The 5-hour window's start, and where its reset time came from: given, saved or estimated.

    A reset given as HH:MM is saved in STATE_FILE and reused until it passes. After that the
    window is a new one, and it is taken to start at the first logged reply after the old
    reset. Use on claude.ai or another machine can start it earlier, so that is an estimate.
    """
    if reset is not None:
        hour, minute = (int(part) for part in reset.split(":"))
        end = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if end < now:
            end += timedelta(days=1)
        save_state(reset=end.isoformat())
        return end - FIVE_HOURS, "given"
    saved = load_state().get("reset")
    if saved is None:
        return now - FIVE_HOURS, "not known: the last five hours"
    end = datetime.fromisoformat(saved)
    source = "saved"
    if end - FIVE_HOURS > now:
        return now, "no window open: the saved reset is more than five hours ahead"
    while end <= now:
        later = [reply["time"] for reply in replies if reply["time"] >= end]
        if not later:
            return now, "estimated: no reply since the last reset, so no window is open"
        end = min(later).astimezone() + FIVE_HOURS
        source = "estimated; give --five-hour-reset to correct"
    return end - FIVE_HOURS, source


def total(
    replies: list[dict], since: datetime, models: tuple[str, ...] = ("",), until: datetime | None = None
) -> float:
    """Dollars spent since a time (and up to another), on models whose name starts with a prefix."""
    return sum(
        reply["cost"]
        for reply in replies
        if reply["time"] >= since
        and (until is None or reply["time"] <= until)
        and reply["model"].startswith(models)
    )


def unpriced_models(replies: list[dict], since: datetime) -> list[str]:
    """Models that wrote output since a time and have no entry in PRICES: they count as $0."""
    return sorted(
        {
            reply["model"]
            for reply in replies
            if reply["time"] >= since and reply["output_tokens"] and price_for(reply["model"]) is None
        }
    )


def given_figures(figures: list[float], model_percent: float) -> dict[str, float]:
    """The percentages typed after --calibrate: none, WEEKLY FIVE_HOUR, or WEEKLY MODEL FIVE_HOUR."""
    if len(figures) == 2:
        return {"weekly": figures[0], "model": model_percent, "five_hour": figures[1]}
    return dict(zip(("weekly", "model", "five_hour"), figures, strict=False))


def calibrate(
    replies: list[dict], windows: dict[str, Window], given: dict[str, float], reading: dict, now: datetime
) -> list[dict]:
    """Dollars per 1 % in each window, from the figures given or else the newest reading.

    A reading under an hour old is set against the dollars spent in its own window up to the
    minute it was read; a typed figure against the dollars spent up to now.
    """
    rows = []
    for name, window in windows.items():
        if given:
            percent, start, until, source = given.get(name, 0.0), window.start, now, "typed"
        else:
            figure = reading.get(name)
            if figure is None or now - figure.read_at > READING_MAX_AGE or figure.reset <= figure.read_at:
                continue
            percent, until, source = figure.percent, figure.read_at, figure.source
            start = figure.reset - window.length
        if percent > 0:
            dollars = total(replies, start, window.models, until)
            rows.append(
                {
                    "window": name,
                    "taken_at": now.isoformat(timespec="seconds"),
                    "start": start.isoformat(timespec="seconds"),
                    "until": until.isoformat(timespec="seconds"),
                    "source": source,
                    "percent": percent,
                    "usd": round(dollars, 4),
                    "usd_per_pct": round(dollars / percent, 4),
                }
            )
    return rows


def load_calibrations() -> list[dict]:
    """Every reading kept so far, oldest first."""
    return json.loads(CALIBRATIONS_FILE.read_text(encoding="utf-8")) if CALIBRATIONS_FILE.exists() else []


def save_calibrations(rows: list[dict]) -> None:
    """Keep the new readings; one already kept (same window, same minute read) is not kept twice."""
    kept = load_calibrations()
    seen = {(row["window"], row["until"]) for row in kept}
    new = [row for row in rows if (row["window"], row["until"]) not in seen]
    if new:
        CALIBRATIONS_FILE.write_text(json.dumps(kept + new, indent=1) + "\n", encoding="utf-8")


def estimate(dollars: float, window: Window, rates: list[float], now: datetime) -> str:
    """The percentage the dollars make at the median of the recent rates, its range, and the pace.

    The pace is the percentage used minus the percentage of the window gone: below 0 is under.
    """
    rates = [rate for rate in rates[-RECENT_READINGS:] if rate > 0]
    if not rates:
        return "   no reading kept yet: --calibrate"
    percent = dollars / statistics.median(rates)
    gone = 100 * min(1.0, (now - window.start) / window.length)
    return (
        f"   ~{percent:.1f} % ({dollars / max(rates):.1f}-{dollars / min(rates):.1f}, "
        f"{len(rates)} readings), {gone:.0f} % of the window gone, pace {percent - gone:+.0f}"
    )


def print_days(replies: list[dict], now: datetime) -> None:
    """Dollars per local day over the last eight days, by model."""
    by_day: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for reply in replies:
        day = reply["time"].astimezone().date()
        if (now.date() - day).days < 8:
            by_day[str(day)][reply["model"]] += reply["cost"]
    print("Per day (local), API-equivalent $:")
    for day in sorted(by_day):
        models = ", ".join(f"{model} {cost:.2f}" for model, cost in sorted(by_day[day].items()))
        print(f"  {day}  {sum(by_day[day].values()):7.2f}  ({models})")


def print_session(replies: list[dict], session: str) -> None:
    """One session's lead and subagents: model, effort, replies, output tokens, dollars."""
    rows: dict[str, list] = {}
    for reply in replies:
        if reply["session"] != session:
            continue
        row = rows.setdefault(
            reply["agent"], [reply["model"], reply["effort"], reply["description"], 0, 0, 0.0]
        )
        row[3] += 1
        row[4] += reply["output_tokens"]
        row[5] += reply["cost"]
    print(f"Session {session}:")
    for agent, (model, effort, description, calls, output, cost) in rows.items():
        label = (description or agent)[:48]
        print(f"  {label:48s} {model:18s} {effort:6s} {calls:4d} calls {output:>9,} out  ${cost:7.2f}")


def model_label(model: str) -> str:
    """The name a ledger row uses: "claude-opus-5-5-20260401" is "Opus 5.5"."""
    family, *rest = model.removeprefix("claude-").split("-")
    version = ".".join(part for part in rest if part.isdigit() and len(part) < 4)
    return f"{family.title()} {version}".strip()


def ledger_row(hook: dict, now: datetime) -> str:
    """One subagent's ledger row from the SubagentStop hook's input, priced from its own transcript.

    The weekly % uses the median of the kept weekly readings. Fix rounds and the outcome are
    left for the lead to fill.
    """
    replies = read_replies([Path(hook["agent_transcript_path"])])
    by_model: dict[str, float] = defaultdict(float)
    for reply in replies:
        by_model[reply["model"]] += reply["cost"]
    dollars = sum(by_model.values())
    rates = [row["usd_per_pct"] for row in load_calibrations() if row["window"] == "weekly"]
    rates = [rate for rate in rates[-RECENT_READINGS:] if rate > 0]
    effort = hook.get("effort")
    effort = effort.get("level") if isinstance(effort, dict) else effort
    description = replies[0]["description"] if replies else ""
    agent_type = hook.get("agent_type", "")
    cells = [
        f"{now:%Y-%m-%d}",
        f"{Path(hook.get('cwd', '')).name} {hook.get('session_id', '')[:6]}".strip(),
        f"{description} ({agent_type})" if description and agent_type else description or agent_type,
        model_label(max(by_model, key=by_model.__getitem__)) if by_model else "",
        effort or (replies[0]["effort"] if replies else "") or "default",
        str(len(replies)),
        f"{sum(reply['output_tokens'] for reply in replies) / 1000:.1f} k out",
        f"{dollars:.2f}",
        f"{dollars / statistics.median(rates):.2f}" if rates else "",
        "",
        "",
    ]
    return "| " + " | ".join(cell.replace("|", "/") for cell in cells) + " |"


def append_ledger_row(row: str) -> None:
    """Add a row to LEDGER_FILE, writing its heading first if the file is new."""
    if not LEDGER_FILE.exists():
        columns = "Date Session Agent Model Effort Calls Tokens $ Weekly_% Fix_rounds Outcome".split()
        LEDGER_FILE.write_text(
            "# Usage ledger\n\nOne row per delegated agent, written when it stops. Fill in fix rounds,"
            " the outcome, and a lesson in `usage.md` if one was learnt.\n\n"
            f"| {' | '.join(column.replace('_', ' ') for column in columns)} |\n"
            f"|{' :-- |' * len(columns)}\n",
            encoding="utf-8",
        )
    with LEDGER_FILE.open("a", encoding="utf-8") as ledger:
        ledger.write(row + "\n")


def print_calibration(rows: list[dict], windows: dict[str, Window], now: datetime) -> None:
    """Each window's percentage, dollars and dollars per 1 %, and how old a reading was."""
    if not rows:
        print("Calibration: no reading in the last hour; open /usage, or type its three figures")
        return
    print("Calibration (lower bounds: other machines and claude.ai are not in the logs):")
    for row in rows:
        rate = row["usd_per_pct"]
        line = f"  {windows[row['window']].label:13s} {row['percent']:5.1f} % = ${row['usd']:.2f}"
        line += f": 1 % = ${rate:.2f}, cap = ${100 * rate:,.0f}"
        if row["source"] != "typed":
            minutes = (now - datetime.fromisoformat(row["until"])) // timedelta(minutes=1)
            line += f"  ({row['source']}, {minutes} min ago)"
        print(line)


def main(argv: list[str] | None = None, now: datetime | None = None) -> None:
    """Print the windows with their estimates, the days, and optionally a calibration and one session."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--calibrate", nargs="*", type=float, metavar="PCT", help="none, or WEEKLY [MODEL] FIVE_HOUR"
    )
    parser.add_argument("--fable", "--model-percent", type=float, default=0.0, help="the model's weekly %%")
    parser.add_argument("--model-window", default="claude-fable", help="the model with its own week")
    parser.add_argument("--five-hour-reset", help="the 5-hour reset /usage shows, HH:MM local")
    parser.add_argument("--weekly-reset", help='the weekly reset /usage shows, e.g. "Fri 11:00"')
    parser.add_argument("--session", help="a session id: break it down by agent")
    parser.add_argument("--logs", type=Path, action="append", help="a transcripts folder; repeat for several")
    hook = parser.add_mutually_exclusive_group()
    hook.add_argument("--session-start", action="store_true", help="refresh the cache, calibrate, estimate")
    hook.add_argument("--ledger-row", action="store_true", help="append a SubagentStop input's ledger row")
    args = parser.parse_args(argv)
    if args.calibrate is not None and len(args.calibrate) not in (0, 2, 3):
        parser.error("--calibrate takes no figures (the latest reading), two (WEEKLY FIVE_HOUR) or three")

    if args.session_start:
        if os.environ.get(REFRESHING):
            return
        refresh_cache(now or datetime.now().astimezone())  # first, so "now" is not before the new reading
        args.calibrate = []
        print("Usage reading at session start (usage plugin):")
    now = now or datetime.now().astimezone()
    if args.ledger_row:
        try:
            append_ledger_row(ledger_row(json.load(sys.stdin), now))
        except (OSError, KeyError, TypeError, ValueError) as error:  # a hook must never stop the session
            print(f"usage: no ledger row: {error!r}", file=sys.stderr)
        return
    replies = read_replies(args.logs or [PROJECTS])
    model_name = args.model_window.removeprefix("claude-")
    reading = load_reading(model_name)
    if args.weekly_reset:
        save_state(weekly_reset=args.weekly_reset)
    weekly = reading.get("weekly")
    week_start = weekly_window_start(
        now, load_state().get("weekly_reset", WEEKLY_RESET), weekly.reset if weekly else None
    )
    five_hour = reading.get("five_hour")
    if args.five_hour_reset is None and five_hour and five_hour.reset > now:
        save_state(reset=five_hour.reset.isoformat())  # so the next window is estimated from this one
        five_hour_start, reset_source = five_hour.reset - FIVE_HOURS, five_hour.source
    else:
        five_hour_start, reset_source = five_hour_window_start(now, args.five_hour_reset, replies)
    # Mythos is the same model as Fable, so its replies count toward Fable's week.
    models = ("claude-fable", "claude-mythos") if model_name == "fable" else (args.model_window,)
    windows = {
        "weekly": Window("weekly", week_start, ("",), WEEK),
        "model": Window(f"{model_name} weekly", week_start, models, WEEK),
        "five_hour": Window("5-hour", five_hour_start, ("",), FIVE_HOURS),
    }
    rows: list[dict] = []
    if args.calibrate is not None:
        rows = calibrate(replies, windows, given_figures(args.calibrate, args.fable), reading, now)
        save_calibrations(rows)

    print(f"Weekly window since {week_start:%a %Y-%m-%d %H:%M}; 5-hour since {five_hour_start:%H:%M}")
    print(f"5-hour reset {five_hour_start + FIVE_HOURS:%H:%M} ({reset_source})")
    kept = load_calibrations()
    for name, window in windows.items():
        dollars = total(replies, window.start, window.models)
        rates = [row["usd_per_pct"] for row in kept if row["window"] == name]
        print(f"  {window.label:13s} ${dollars:8.2f}{estimate(dollars, window, rates, now)}")
    for model in unpriced_models(replies, week_start):
        print(f"  no price for {model}: counted as $0; add it to PRICES")
    if args.calibrate is not None:
        print_calibration(rows, windows, now)
    if not args.session_start:
        print_days(replies, now)
    if args.session:
        print_session(replies, args.session)


if __name__ == "__main__":
    main()
