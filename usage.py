"""Claude Code usage from the local transcripts, priced at API rates.

Run: uv run --no-project python usage.py
     [--calibrate]                            with the reading statusline.py saved
     [--calibrate WEEKLY_PCT FIVE_HOUR_PCT]   with the figures /usage shows
     [--fable MODEL_PCT] [--model-window claude-fable]   the model with its own weekly window
     [--five-hour-reset 15:20] [--weekly-reset "Fri 11:00"]  saved once given; for no status line
     [--session SESSION_ID]

Reads every transcript under ~/.claude/projects/ (sessions and their subagents), counts each
model reply once (by message id and request id), and prices its tokens at the API rates below.
The dollars are a proxy for plan usage; `--calibrate` turns a /usage reading into dollars per 1 %.
Only this machine's Claude Code use is in the logs, so caps estimated from them are lower bounds.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

PROJECTS = Path.home() / ".claude" / "projects"
STATE_FILE = Path.home() / ".claude" / "usage_reset.json"  # the resets last given
LIMITS_FILE = Path.home() / ".claude" / "usage_limits.json"  # what statusline.py last saved
READING_MAX_AGE = timedelta(hours=1)  # an older percentage is not calibrated against
# $ per million tokens: input, output, cache read, 5-minute cache write, 1-hour cache write.
# Entered by hand and last copied 2026-12-07; check them against Anthropic's pricing page.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0, 8.0),
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0, 16.0),
    "claude-fable-5-1": (10.0, 50.0, 0.25, 12.5, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5, 4.0),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125, 0.20),
}
WEEKLY_RESET = "Fri 11:00"  # local; yours is on /usage, give it once with --weekly-reset
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def read_replies(projects: Path) -> list[dict]:
    """Every model reply under a transcripts folder, once, with its cost and where it came from."""
    replies = {}
    for path in projects.rglob("*.jsonl"):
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
            if record.get("type") != "assistant" or not usage:
                continue
            model = message.get("model", "")
            key = (message.get("id"), record.get("requestId"))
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


def reply_cost(model: str, usage: dict) -> float:
    """One reply's tokens at API rates, in dollars (0 for a model with no price)."""
    prices = PRICES.get(model)
    if prices is None:
        return 0.0
    cache_writes = usage.get("cache_creation") or {}
    tokens = (
        usage.get("input_tokens", 0),
        usage.get("output_tokens", 0),
        usage.get("cache_read_input_tokens", 0),
        cache_writes.get("ephemeral_5m_input_tokens", 0),
        cache_writes.get("ephemeral_1h_input_tokens", 0),
    )
    return sum(count * price for count, price in zip(tokens, prices, strict=True)) / 1e6


def load_state() -> dict:
    """The saved resets, or nothing."""
    return json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}


def save_state(**changes: str) -> None:
    """Save some resets and keep the others."""
    STATE_FILE.write_text(json.dumps(load_state() | changes), encoding="utf-8")


def load_reading() -> dict:
    """The status line's last reading: its time, and each window's (percentage, reset time)."""
    if not LIMITS_FILE.exists():
        return {}
    saved = json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
    reading: dict = {"time": datetime.fromisoformat(saved["saved_at"])}
    for name in ("five_hour", "seven_day"):
        window = saved["rate_limits"].get(name)
        if window:  # a window is absent once its reset has passed
            reset = datetime.fromtimestamp(window["resets_at"], tz=UTC).astimezone()
            reading[name] = (window["used_percentage"], reset)
    return reading


def weekly_window_start(now: datetime, reset: str = WEEKLY_RESET, read: datetime | None = None) -> datetime:
    """The most recent weekly reset at or before now.

    A reset read from the status line fixes it, and recurs every seven days once it has passed.
    With none, the reset is the one given as "Fri 11:00" local.
    """
    if read is not None:
        start = read - timedelta(days=7)
        return start + timedelta(days=7) * ((now - start) // timedelta(days=7))
    day, clock = reset.split()
    hour, minute = (int(part) for part in clock.split(":"))
    days_back = (now.weekday() - WEEKDAYS.index(day[:3].lower())) % 7
    start = (now - timedelta(days=days_back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return start - timedelta(days=7) if start > now else start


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
        return end - timedelta(hours=5), "given"
    saved = load_state().get("reset")
    if saved is None:
        return now - timedelta(hours=5), "not known: the last five hours"
    end = datetime.fromisoformat(saved)
    source = "saved"
    if end - timedelta(hours=5) > now:
        return now, "no window open: the saved reset is more than five hours ahead"
    while end <= now:
        later = [reply["time"] for reply in replies if reply["time"] >= end]
        if not later:
            return now, "estimated: no reply since the last reset, so no window is open"
        end = min(later).astimezone() + timedelta(hours=5)
        source = "estimated; give --five-hour-reset to correct"
    return end - timedelta(hours=5), source


def total(
    replies: list[dict], since: datetime, model_prefix: str = "", until: datetime | None = None
) -> float:
    """Dollars spent since a time (and up to another), on models whose name starts with the prefix."""
    return sum(
        reply["cost"]
        for reply in replies
        if reply["time"] >= since
        and (until is None or reply["time"] <= until)
        and reply["model"].startswith(model_prefix)
    )


def unpriced_models(replies: list[dict], since: datetime) -> list[str]:
    """Models that wrote output since a time and have no entry in PRICES: they count as $0."""
    return sorted(
        {
            reply["model"]
            for reply in replies
            if reply["time"] >= since and reply["output_tokens"] and reply["model"] not in PRICES
        }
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


def print_calibration(
    replies: list[dict],
    starts: dict[str, tuple[datetime, str]],
    given: list[float],
    model_percent: float,
    reading: dict,
    now: datetime,
) -> None:
    """Dollars per 1 % in each window, from the figures given or else the saved reading.

    A saved reading is set against the dollars spent up to the minute it was saved.
    """
    until = None
    if given:
        weekly, five_hour = given
    elif not reading or now - reading["time"] > READING_MAX_AGE:
        print("Calibration: no saved reading in the last hour; give --calibrate WEEKLY FIVE_HOUR")
        return
    else:
        until = reading["time"]
        weekly = reading.get("seven_day", (0.0, None))[0]
        five_hour = reading.get("five_hour", (0.0, None))[0]
        print(f"Reading saved {until.astimezone():%H:%M}, {(now - until).seconds // 60} min ago")
    print("Calibration (lower bounds: other machines and claude.ai are not in the logs):")
    percents = (weekly, model_percent, five_hour)
    for (name, (start, prefix)), percent in zip(starts.items(), percents, strict=True):
        if percent > 0:
            dollars = total(replies, start, prefix, until)
            reading_text = f"{percent:5.1f} % = ${dollars:.2f}"
            rate = dollars / percent
            print(f"  {name:13s} {reading_text}: 1 % = ${rate:.2f}, cap = ${100 * rate:,.0f}")


def main(argv: list[str] | None = None, now: datetime | None = None) -> None:
    """Print the windows, the days, and optionally a calibration and one session."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--calibrate", nargs="*", type=float, metavar="PCT", help="none, or WEEKLY FIVE_HOUR")
    parser.add_argument("--fable", "--model-percent", type=float, default=0.0, help="the model's weekly %%")
    parser.add_argument("--model-window", default="claude-fable", help="the model with its own week")
    parser.add_argument("--five-hour-reset", help="the 5-hour reset /usage shows, HH:MM local")
    parser.add_argument("--weekly-reset", help='the weekly reset /usage shows, e.g. "Fri 11:00"')
    parser.add_argument("--session", help="a session id: break it down by agent")
    args = parser.parse_args(argv)
    if args.calibrate is not None and len(args.calibrate) not in (0, 2):
        parser.error("--calibrate takes no figures (the saved reading) or two: WEEKLY FIVE_HOUR")

    now = now or datetime.now().astimezone()
    replies = read_replies(PROJECTS)
    reading = load_reading()
    if args.weekly_reset:
        save_state(weekly_reset=args.weekly_reset)
    weekly_reset = load_state().get("weekly_reset", WEEKLY_RESET)
    week_start = weekly_window_start(now, weekly_reset, reading.get("seven_day", (0, None))[1])
    five_hour = reading.get("five_hour")
    if args.five_hour_reset is None and five_hour and five_hour[1] > now:
        save_state(reset=five_hour[1].isoformat())  # so the next window is estimated from this one
        five_hour_start, reset_source = five_hour[1] - timedelta(hours=5), "status line"
    else:
        five_hour_start, reset_source = five_hour_window_start(now, args.five_hour_reset, replies)
    five_hour_reset = five_hour_start + timedelta(hours=5)
    starts = {
        "weekly": (week_start, ""),
        f"{args.model_window.removeprefix('claude-')} weekly": (week_start, args.model_window),
        "5-hour": (five_hour_start, ""),
    }
    print(f"Weekly window since {week_start:%a %Y-%m-%d %H:%M}; 5-hour since {five_hour_start:%H:%M}")
    print(f"5-hour reset {five_hour_reset.astimezone():%H:%M} ({reset_source})")
    for name, (start, prefix) in starts.items():
        print(f"  {name:13s} ${total(replies, start, prefix):8.2f}")
    for model in unpriced_models(replies, week_start):
        print(f"  no price for {model}: counted as $0; add it to PRICES")
    if args.calibrate is not None:
        print_calibration(replies, starts, args.calibrate, args.fable, reading, now)
    print_days(replies, now)
    if args.session:
        print_session(replies, args.session)


if __name__ == "__main__":
    main()
