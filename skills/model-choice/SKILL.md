---
name: model-choice
description: Choose the model and effort for a subagent, and keep a delegated task cheap, from measured rules of thumb. Use before spawning a subagent or a fleet, when writing a subagent's brief, or when asked which model or effort suits a role (writer, checker, judge, cold reader).
---

Read `${CLAUDE_PLUGIN_ROOT}/skills/model-choice/rules-of-thumb.md`, then the user's own
`~/.claude/usage.md` and this repo's `.claude/usage.md` if they exist: their rules and lessons
win over the general ones. The ledger of past agents is in `~/.claude/usage_ledger.md`.

Pick the cheapest model and effort that a rule says suits the role, and say which rule you
followed. Tell every subagent in its brief to skip the session-start routine.
