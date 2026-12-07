"""A Claude Code status line that saves the plan's usage percentages for usage.py.

Set in ~/.claude/settings.json:
    "statusLine": {"type": "command", "command": "uv run --no-project python /path/to/statusline.py"}

Claude Code passes the status line a JSON object on stdin. After a session's first model reply
it holds `rate_limits`: the 5-hour and 7-day windows, each with `used_percentage` and
`resets_at` (Unix seconds). This saves them with the time, and prints them as the status line.
Only a terminal session runs a status line; the VS Code extension does not.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

LIMITS_FILE = Path.home() / ".claude" / "usage_limits.json"  # usage.py reads the same file
LABELS = {"five_hour": "5h", "seven_day": "week"}


def status_line(text: str, limits_file: Path, now: datetime) -> str:
    """Save the rate limits in the status line's input, and return the line to show."""
    try:
        limits = json.loads(text).get("rate_limits")
    except json.JSONDecodeError:
        limits = None
    if not limits:  # before the first reply: keep the last reading
        return "usage: no reading yet"
    limits_file.write_text(json.dumps({"saved_at": now.isoformat(), "rate_limits": limits}), encoding="utf-8")
    shown = [(label, limits[name]) for name, label in LABELS.items() if limits.get(name)]
    return " · ".join(f"{label} {window['used_percentage']:.0f} %" for label, window in shown)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(status_line(sys.stdin.read(), LIMITS_FILE, datetime.now().astimezone()))
