"""Tests for usage.py, grouped by kind: component identities, closed-form, end-to-end."""

from __future__ import annotations

import io
import json
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import statusline
import usage

LOCAL = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 7, 16, 0, tzinfo=LOCAL)  # a Monday
WEEK_RESET = datetime(2026, 12, 11, 11, 0, tzinfo=LOCAL)  # Friday
LIMITS = {  # as Claude Code passes them: the 5-hour window ends 19:00, the week Friday 11:00
    "five_hour": {"used_percentage": 28, "resets_at": 1796641200},
    "seven_day": {"used_percentage": 27, "resets_at": 1796958000},
}


def cache(weekly: float, fable: float, five_hour: float, fetched: datetime = NOW) -> dict:
    """Claude Code's cachedUsageUtilization, as ~/.claude.json holds it, cut to what is read."""

    def row(kind: str, percent: float, reset: datetime, model: str | None = None) -> dict:
        scope = {"model": {"id": None, "display_name": model}, "surface": None} if model else None
        return {
            "kind": kind,
            "percent": round(percent),
            "percent_precise": percent,
            "resets_at": reset.astimezone(UTC).isoformat(),
            "scope": scope,
        }

    limits = [
        row("session", five_hour, NOW.replace(hour=19)),
        row("weekly_all", weekly, WEEK_RESET),
        row("weekly_scoped", fable, WEEK_RESET, "Fable"),
    ]
    stamp = int(fetched.timestamp() * 1000)
    return {"cachedUsageUtilization": {"fetchedAtMs": stamp, "utilization": {"limits": limits}}}


def record(message_id: str, when: datetime, model: str = "claude-opus-5-5", **tokens: object) -> str:
    """One transcript line for a model reply."""
    return json.dumps(
        {
            "type": "assistant",
            "requestId": f"req-{message_id}",
            "timestamp": when.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "message": {"id": message_id, "model": model, "usage": tokens},
        }
    )


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty transcripts folder and state files in place of the real ones."""
    monkeypatch.setattr(usage, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(usage, "STATE_FILE", tmp_path / "usage_reset.json")
    monkeypatch.setattr(usage, "LIMITS_FILE", tmp_path / "usage_limits.json")
    monkeypatch.setattr(usage, "CLAUDE_JSON", tmp_path / ".claude.json")
    monkeypatch.setattr(usage, "CALIBRATIONS_FILE", tmp_path / "usage_calibrations.json")
    monkeypatch.setattr(usage, "LEDGER_FILE", tmp_path / "usage_ledger.md")
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", "claude")
    monkeypatch.delenv(usage.REFRESHING, raising=False)
    (tmp_path / "projects" / "demo").mkdir(parents=True)
    return tmp_path


# Component identities


def test_reply_cost_is_tokens_times_prices() -> None:
    tokens = {
        "input_tokens": 1_000_000,
        "output_tokens": 2_000_000,
        "cache_read_input_tokens": 3_000_000,
        "cache_creation": {
            "ephemeral_5m_input_tokens": 4_000_000,
            "ephemeral_1h_input_tokens": 5_000_000,
        },
    }
    price_in, price_out, price_read, price_5m, price_1h = usage.PRICES["claude-opus-5-5"]
    expected = price_in + 2 * price_out + 3 * price_read + 4 * price_5m + 5 * price_1h
    assert usage.reply_cost("claude-opus-5-5", tokens) == pytest.approx(expected)


def test_fast_mode_doubles_a_reply_and_each_web_search_adds_a_cent() -> None:
    tokens = {"output_tokens": 1_000_000, "speed": "fast", "server_tool_use": {"web_search_requests": 3}}
    assert usage.reply_cost("claude-opus-5-5", tokens) == pytest.approx(2 * 20.0 + 0.03)


def test_an_unsplit_cache_write_is_priced_as_five_minute() -> None:
    tokens = {"cache_creation_input_tokens": 1_000_000}
    assert usage.reply_cost("claude-opus-5-5", tokens) == pytest.approx(usage.PRICES["claude-opus-5-5"][3])


@pytest.mark.parametrize(
    ("model", "key"),
    [
        ("claude-opus-5-5-20260401", "claude-opus-5-5"),  # a dated id takes its family's price
        ("claude-fable-5-2", "claude-fable-5-2"),  # the longest key wins over "claude-fable-5"
        ("claude-fable-5", "claude-fable-5"),
        ("claude-opus-55", None),  # a key matches only up to a hyphen
    ],
)
def test_a_price_key_matches_the_model_or_its_prefix_at_a_hyphen(model: str, key: str | None) -> None:
    assert usage.price_for(model) == (usage.PRICES[key] if key else None)


@pytest.mark.parametrize(
    ("model", "label"),
    [
        ("claude-opus-5-5", "Opus 5.5"),
        ("claude-haiku-5-5-20260401", "Haiku 5.5"),
        ("claude-fable-5", "Fable 5"),
    ],
)
def test_a_ledger_names_a_model_by_family_and_version(model: str, label: str) -> None:
    assert usage.model_label(model) == label


def test_a_model_with_no_price_costs_nothing_and_is_named(home: Path) -> None:
    line = record("m1", NOW, model="claude-new-9", output_tokens=10)
    (home / "projects" / "demo" / "s1.jsonl").write_text(line + "\n", encoding="utf-8")
    replies = usage.read_replies([usage.PROJECTS])
    assert replies[0]["cost"] == 0.0
    assert usage.unpriced_models(replies, NOW - timedelta(hours=1)) == ["claude-new-9"]


def test_a_reply_logged_twice_counts_once_and_a_synthetic_one_not_at_all(home: Path) -> None:
    line = record("m1", NOW, output_tokens=1_000_000)
    synthetic = record("m2", NOW, model="<synthetic>", output_tokens=5)
    folder = home / "projects" / "demo"
    (folder / "s1.jsonl").write_text(f"{line}\n{line}\nnot json\n{synthetic}\n", encoding="utf-8")
    (folder / "s2.jsonl").write_text(line + "\n", encoding="utf-8")
    assert [reply["model"] for reply in usage.read_replies([usage.PROJECTS])] == ["claude-opus-5-5"]


def test_two_log_folders_are_read_as_one(home: Path) -> None:
    other = home / "other" / "demo"
    other.mkdir(parents=True)
    m1, m9 = record("m1", NOW, output_tokens=1), record("m9", NOW, output_tokens=1)
    (home / "projects" / "demo" / "s1.jsonl").write_text(m1 + "\n", encoding="utf-8")
    (other / "s9.jsonl").write_text(f"{m1}\n{m9}\n", encoding="utf-8")
    assert len(usage.read_replies([usage.PROJECTS, home / "other"])) == 2


def test_a_given_reset_is_saved_beside_the_other(home: Path) -> None:
    usage.save_state(weekly_reset="Tue 09:30")
    usage.five_hour_window_start(NOW, "17:10", [])
    assert usage.load_state() == {
        "weekly_reset": "Tue 09:30",
        "reset": NOW.replace(hour=17, minute=10).isoformat(),
    }


def test_the_status_line_saves_what_usage_reads(home: Path) -> None:
    line = statusline.status_line(json.dumps({"rate_limits": LIMITS}), usage.LIMITS_FILE, NOW)
    assert line == "5h 28 % · week 27 %"
    assert usage.load_reading("fable") == {
        "five_hour": usage.Figure(28, NOW.replace(hour=19), NOW, "status line"),
        "weekly": usage.Figure(27, WEEK_RESET, NOW, "status line"),
    }


def test_the_cache_gives_all_three_windows_to_one_decimal(home: Path) -> None:
    usage.CLAUDE_JSON.write_text(json.dumps(cache(2.4, 3.6, 14.4)), encoding="utf-8")
    assert usage.load_reading("fable") == {
        "five_hour": usage.Figure(14.4, NOW.replace(hour=19), NOW, "cache"),
        "weekly": usage.Figure(2.4, WEEK_RESET, NOW, "cache"),
        "model": usage.Figure(3.6, WEEK_RESET, NOW, "cache"),
    }


def test_a_cache_of_another_shape_gives_nothing(home: Path) -> None:
    usage.CLAUDE_JSON.write_text(json.dumps({"cachedUsageUtilization": {"limits": 3}}), encoding="utf-8")
    assert usage.load_reading("fable") == {}


def test_each_window_takes_its_newest_figure(home: Path) -> None:
    usage.CLAUDE_JSON.write_text(json.dumps(cache(2.4, 3.6, 14.4)), encoding="utf-8")
    later = NOW + timedelta(minutes=5)
    statusline.status_line(json.dumps({"rate_limits": LIMITS}), usage.LIMITS_FILE, later)
    reading = usage.load_reading("fable")
    assert {name: figure.source for name, figure in reading.items()} == {
        "five_hour": "status line",
        "weekly": "status line",
        "model": "cache",  # the status line has no model window
    }


def test_the_status_line_with_no_limits_keeps_the_last_reading(home: Path) -> None:
    statusline.status_line(json.dumps({"rate_limits": LIMITS}), usage.LIMITS_FILE, NOW)
    saved = usage.LIMITS_FILE.read_text(encoding="utf-8")
    assert statusline.status_line('{"model": {}}', usage.LIMITS_FILE, NOW) == "usage: no reading yet"
    assert usage.LIMITS_FILE.read_text(encoding="utf-8") == saved


# Closed-form


@pytest.mark.parametrize(
    ("now", "start"),
    [
        (datetime(2026, 12, 7, 16, 0, tzinfo=LOCAL), datetime(2026, 12, 4, 11, 0, tzinfo=LOCAL)),
        (datetime(2026, 12, 4, 11, 0, tzinfo=LOCAL), datetime(2026, 12, 4, 11, 0, tzinfo=LOCAL)),
        (datetime(2026, 12, 4, 10, 59, tzinfo=LOCAL), datetime(2026, 11, 27, 11, 0, tzinfo=LOCAL)),
    ],
)
def test_weekly_window_starts_at_the_last_reset(now: datetime, start: datetime) -> None:
    assert usage.weekly_window_start(now, "Fri 11:00") == start


@pytest.mark.parametrize("weeks_later", [0, 1, 3])
def test_a_read_weekly_reset_recurs_every_seven_days(weeks_later: int) -> None:
    start = usage.weekly_window_start(NOW + timedelta(weeks=weeks_later), "Mon 00:00", WEEK_RESET)
    assert start == WEEK_RESET + timedelta(weeks=weeks_later - 1)


def test_five_hour_window_from_a_given_reset(home: Path) -> None:
    start, source = usage.five_hour_window_start(NOW, "17:10", [])
    assert (start, source) == (NOW.replace(hour=12, minute=10), "given")


def test_five_hour_window_from_a_saved_reset(home: Path) -> None:
    usage.five_hour_window_start(NOW - timedelta(hours=1), "17:10", [])
    start, source = usage.five_hour_window_start(NOW, None, [])
    assert (start, source) == (NOW.replace(hour=12, minute=10), "saved")


def test_a_passed_reset_restarts_at_the_next_reply(home: Path) -> None:
    usage.save_state(reset=NOW.replace(hour=12, minute=0).isoformat())
    replies = [{"time": NOW.replace(hour=13, minute=30)}]
    start, source = usage.five_hour_window_start(NOW, None, replies)
    assert start == NOW.replace(hour=13, minute=30)
    assert source.startswith("estimated")


def test_no_saved_reset_means_the_last_five_hours(home: Path) -> None:
    start, _ = usage.five_hour_window_start(NOW, None, [])
    assert start == NOW - timedelta(hours=5)


def test_kept_readings_give_the_median_rate_its_range_and_the_pace() -> None:
    window = usage.Window("weekly", NOW - timedelta(days=3.5), ("",), usage.WEEK)
    # $30 at $2 per 1 % is 15 %; at $3 and $1, 10 % and 30 %; half the week is gone.
    line = usage.estimate(30.0, window, [1.0, 2.0, 3.0], NOW)
    assert line == "   ~15.0 % (10.0-30.0, 3 readings), 50 % of the window gone, pace -35"


# End-to-end


def test_a_lead_and_a_subagent_give_the_printed_rates(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = home / "projects" / "demo"
    lead = [
        record("m1", NOW - timedelta(days=2), output_tokens=1_000_000),  # $20, in the week
        record("m2", NOW - timedelta(days=5), output_tokens=1_000_000),  # before the reset
    ]
    (folder / "s1.jsonl").write_text("\n".join(lead) + "\n", encoding="utf-8")
    subagents = folder / "s1" / "subagents"
    subagents.mkdir(parents=True)
    line = record("m3", NOW - timedelta(hours=1), "claude-fable-5-2", output_tokens=250_000)  # $10
    (subagents / "agent-a.jsonl").write_text(line + "\n", encoding="utf-8")
    (subagents / "agent-a.meta.json").write_text('{"description": "checker"}', encoding="utf-8")

    usage.main("--calibrate 10 5 2 --five-hour-reset 17:10 --session s1".split(), NOW)

    out = capsys.readouterr().out
    assert "5-hour reset 17:10 (given)" in out
    assert "10.0 % = $30.00: 1 % = $3.00, cap = $300" in out
    assert "5.0 % = $10.00: 1 % = $2.00, cap = $200" in out
    assert "2.0 % = $10.00: 1 % = $5.00, cap = $500" in out
    assert "checker" in out and "1 calls" in out


def test_two_figures_and_fable_mean_the_same_as_three(home: Path) -> None:
    assert usage.given_figures([10, 2], 5) == usage.given_figures([10, 5, 2], 0)


def test_the_cache_calibrates_with_no_figures_and_counts_mythos_as_fable(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [
        record("m1", NOW - timedelta(days=2), output_tokens=1_000_000),  # $20, before the 5 hours
        record("m2", NOW - timedelta(hours=1), "claude-fable-5-2", output_tokens=250_000),  # $10
        record("m3", NOW - timedelta(minutes=30), "claude-mythos-5-2", output_tokens=125_000),  # $5
        record("m4", NOW + timedelta(minutes=5), output_tokens=1_000_000),  # after the reading
    ]
    (home / "projects" / "demo" / "s1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    usage.CLAUDE_JSON.write_text(json.dumps(cache(35, 15, 5)), encoding="utf-8")

    usage.main(["--calibrate"], NOW + timedelta(minutes=10))
    usage.main(["--calibrate"], NOW + timedelta(minutes=20))  # the same reading is kept once

    out = capsys.readouterr().out
    assert "5-hour reset 19:00 (cache)" in out
    assert "35.0 % = $35.00: 1 % = $1.00, cap = $100  (cache, 10 min ago)" in out
    assert "fable weekly   15.0 % = $15.00: 1 % = $1.00" in out
    assert "5.0 % = $15.00: 1 % = $3.00" in out
    assert "weekly        $   55.00   ~55.0 % (55.0-55.0, 1 readings)" in out
    assert len(json.loads(usage.CALIBRATIONS_FILE.read_text(encoding="utf-8"))) == 3


def test_a_saved_status_line_reading_calibrates_against_dollars_up_to_its_minute(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [
        record("m1", NOW - timedelta(hours=2), output_tokens=1_350_000),  # $27, before the reading
        record("m2", NOW + timedelta(minutes=5), output_tokens=1_000_000),  # after it
    ]
    (home / "projects" / "demo" / "s1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    statusline.status_line(json.dumps({"rate_limits": LIMITS}), usage.LIMITS_FILE, NOW)

    usage.main(["--calibrate"], NOW + timedelta(minutes=10))

    out = capsys.readouterr().out
    assert "Weekly window since Fri 2026-12-04 11:00; 5-hour since 14:00" in out
    assert "5-hour reset 19:00 (status line)" in out
    assert "weekly        $   47.00" in out
    assert "27.0 % = $27.00: 1 % = $1.00, cap = $100  (status line, 10 min ago)" in out


def test_a_reading_over_an_hour_old_is_not_calibrated(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    statusline.status_line(json.dumps({"rate_limits": LIMITS}), usage.LIMITS_FILE, NOW)
    usage.main(["--calibrate"], NOW + timedelta(minutes=61))
    assert "no reading in the last hour; open /usage" in capsys.readouterr().out


def test_session_start_refreshes_a_stale_cache_then_calibrates_from_it(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    line = record("m1", NOW - timedelta(hours=1), output_tokens=1_000_000)  # $20
    (home / "projects" / "demo" / "s1.jsonl").write_text(line + "\n", encoding="utf-8")
    usage.CLAUDE_JSON.write_text(json.dumps(cache(1, 1, 1, NOW - timedelta(hours=2))), encoding="utf-8")
    calls = []

    def opens_usage(command: list[str], env: dict, **_: object) -> None:
        calls.append((command, env.get(usage.REFRESHING)))
        usage.CLAUDE_JSON.write_text(json.dumps(cache(10, 0, 10)), encoding="utf-8")

    monkeypatch.setattr(usage.subprocess, "run", opens_usage)
    usage.main(["--session-start"], NOW)

    out = capsys.readouterr().out
    assert calls == [(["claude", "-p", "--no-session-persistence", "--model", "haiku", "--", "/usage"], "1")]
    assert "10.0 % = $20.00: 1 % = $2.00, cap = $200  (cache, 0 min ago)" in out
    assert "Per day" not in out


def test_session_start_with_a_fresh_cache_does_not_refresh(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    usage.CLAUDE_JSON.write_text(json.dumps(cache(10, 0, 10, NOW - timedelta(minutes=59))), encoding="utf-8")
    monkeypatch.setattr(usage.subprocess, "run", lambda *_, **__: pytest.fail("refreshed a fresh cache"))
    usage.main(["--session-start"], NOW)
    assert "Usage reading at session start" in capsys.readouterr().out


def test_session_start_with_a_failed_refresh_keeps_the_last_reading(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    line = record("m1", NOW - timedelta(hours=1), output_tokens=1_000_000)  # $20
    (home / "projects" / "demo" / "s1.jsonl").write_text(line + "\n", encoding="utf-8")
    usage.CLAUDE_JSON.write_text("{}", encoding="utf-8")  # no cache of the known shape
    usage.save_calibrations([{"window": "weekly", "until": "earlier", "usd_per_pct": 4.0}])

    def times_out(*_: object, **__: object) -> None:
        raise subprocess.TimeoutExpired("claude", usage.REFRESH_TIMEOUT_S)

    monkeypatch.setattr(usage.subprocess, "run", times_out)
    usage.main(["--session-start"], NOW)

    out = capsys.readouterr().out
    assert "no reading in the last hour; open /usage" in out
    assert "weekly        $   20.00   ~5.0 %" in out


def test_session_start_inside_its_own_refresh_does_nothing(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(usage.REFRESHING, "1")
    monkeypatch.setattr(
        usage.subprocess, "run", lambda *_, **__: pytest.fail("refreshed from inside a refresh")
    )
    usage.main(["--session-start"], NOW)
    assert capsys.readouterr().out == ""


def test_a_subagent_row_is_priced_from_its_own_transcript_only(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = home / "projects" / "demo"
    lead = record("m1", NOW - timedelta(hours=1), output_tokens=1_000_000)  # $20, the lead's
    (session / "s1abcdef.jsonl").write_text(lead + "\n", encoding="utf-8")
    subagents = session / "s1abcdef" / "subagents"
    subagents.mkdir(parents=True)
    lines = [
        record("m2", NOW - timedelta(minutes=9), "claude-sonnet-5-5", output_tokens=500_000),  # $5
        record("m3", NOW - timedelta(minutes=8), "claude-haiku-5-5", output_tokens=2_000_000),  # $1
    ]
    (subagents / "agent-a1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (subagents / "agent-a1.meta.json").write_text('{"description": "cold reader | README"}', encoding="utf-8")
    usage.save_calibrations([{"window": "weekly", "until": "earlier", "usd_per_pct": 4.0}])
    hook = {
        "session_id": "s1abcdef",
        "cwd": "/repos/demo",
        "agent_type": "Explore",
        "effort": {"level": "low"},
        "agent_transcript_path": str(subagents / "agent-a1.jsonl"),
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(hook)))

    usage.main(["--ledger-row"], NOW)

    rows = usage.LEDGER_FILE.read_text(encoding="utf-8").splitlines()
    assert rows[-3].startswith("| Date | Session | Agent |")
    assert rows[-1] == (
        "| 2026-12-07 | demo s1abcd | cold reader / README (Explore) | Sonnet 5.5 | low | 2 "
        "| 2500.0 k out | 6.00 | 1.50 |  |  |"
    )


def test_a_ledger_row_from_a_bad_input_writes_nothing_and_does_not_fail(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO('{"session_id": "s1"}'))
    usage.main(["--ledger-row"], NOW)
    assert not usage.LEDGER_FILE.exists()
    assert "no ledger row" in capsys.readouterr().err
