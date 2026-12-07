"""Tests for usage.py, grouped by kind: component identities, closed-form, end-to-end."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import statusline
import usage

LOCAL = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 7, 16, 0, tzinfo=LOCAL)  # a Monday
LIMITS = {  # as Claude Code passes them: the 5-hour window ends 19:00, the week Friday 11:00
    "five_hour": {"used_percentage": 28, "resets_at": 1796641200},
    "seven_day": {"used_percentage": 27, "resets_at": 1796958000},
}


def record(message_id: str, when: datetime, model: str = "claude-opus-5-5", **tokens: int) -> str:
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
    """An empty transcripts folder and state file in place of the real ones."""
    monkeypatch.setattr(usage, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(usage, "STATE_FILE", tmp_path / "usage_reset.json")
    monkeypatch.setattr(usage, "LIMITS_FILE", tmp_path / "usage_limits.json")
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


def test_a_model_with_no_price_costs_nothing_and_is_named(home: Path) -> None:
    line = record("m1", NOW, model="claude-new-9", output_tokens=10)
    (home / "projects" / "demo" / "s1.jsonl").write_text(line + "\n", encoding="utf-8")
    replies = usage.read_replies(usage.PROJECTS)
    assert replies[0]["cost"] == 0.0
    assert usage.unpriced_models(replies, NOW - timedelta(hours=1)) == ["claude-new-9"]


def test_a_reply_logged_twice_counts_once(home: Path) -> None:
    line = record("m1", NOW, output_tokens=1_000_000)
    folder = home / "projects" / "demo"
    (folder / "s1.jsonl").write_text(f"{line}\n{line}\nnot json\n", encoding="utf-8")
    (folder / "s2.jsonl").write_text(line + "\n", encoding="utf-8")
    assert len(usage.read_replies(usage.PROJECTS)) == 1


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
    assert usage.load_reading() == {
        "time": NOW,
        "five_hour": (28, NOW.replace(hour=19, minute=0)),
        "seven_day": (27, datetime(2026, 12, 11, 11, 0, tzinfo=LOCAL)),
    }


def test_a_status_line_with_no_limits_keeps_the_last_reading(home: Path) -> None:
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
    read = datetime(2026, 12, 11, 11, 0, tzinfo=LOCAL)
    now = NOW + timedelta(weeks=weeks_later)
    assert usage.weekly_window_start(now, "Mon 00:00", read) == read + timedelta(weeks=weeks_later - 1)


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


# End-to-end


def test_a_lead_and_a_subagent_give_the_printed_rates(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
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

    arguments = "--calibrate 10 2 --fable 5 --five-hour-reset 17:10 --session s1"
    usage.main(arguments.split(), NOW)

    out = capsys.readouterr().out
    assert "5-hour reset 17:10 (given)" in out
    assert "10.0 % = $30.00: 1 % = $3.00, cap = $300" in out
    assert "5.0 % = $10.00: 1 % = $2.00, cap = $200" in out
    assert "2.0 % = $10.00: 1 % = $5.00, cap = $500" in out
    assert "checker" in out and "1 calls" in out


def test_a_saved_reading_calibrates_against_dollars_up_to_its_minute(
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
    assert "27.0 % = $27.00: 1 % = $1.00, cap = $100" in out
    assert "10 min ago" in out


def test_a_reading_over_an_hour_old_is_not_calibrated(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    statusline.status_line(json.dumps({"rate_limits": LIMITS}), usage.LIMITS_FILE, NOW)
    usage.main(["--calibrate"], NOW + timedelta(minutes=61))
    assert "no saved reading in the last hour" in capsys.readouterr().out
