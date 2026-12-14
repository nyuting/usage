# Rules of thumb: which model to pick, and how to keep costs down

These rules come from a month of running Claude Code as a lead session that briefs subagents:
writers, checkers, judges and cold readers. The work was documentation and Python in one
repository. Every dollar figure is API-equivalent cost from [`usage.py`](usage.py), not a bill.
Treat the figures as one person's measurements, and measure your own.

## The roles

| Role | What it does |
| :-- | :-- |
| Lead | Plans, writes each brief, runs the tests, commits |
| Writer | Writes or rewrites one page, spec or module |
| Checker | Reads the writer's text against the code and lists what is false or lost |
| Judge | Compares before with after, without the lead's brief, and says which is better |
| Cold reader | Reads a text with no context and reports what it could not follow |
| Trim | Cuts words from a finished text |

## Picking a model and effort

| Role | Model, effort | Typical $ |
| :-- | :-- | --: |
| Lead | Opus 5.5 high | 3-5 a unit of work |
| Page or spec writer | Opus 5.5 high | 6-14 |
| Code writer: a module rewritten to its page | Opus 5.5 xhigh | 20-28 |
| Checker, code reviewer | Fable 5.2 high | 3-10 |
| Judge, once a text | Opus 5.5 high, or Fable 5.2 high | 3-6 |
| Cold reader | Sonnet 5.5 low | 0.1-0.4 a read |
| Mechanical step: renames, moves | Sonnet 5.5 high | 1-5 |

A spec made readable costs $13-20 in all, and a module rewrite with its review about $35.

- **Opus writes, Fable checks.** A page is mostly output, where Fable costs twice Opus. A check
  is mostly cache reads, which cost the same on both. Fable's allowance is the smaller one, so
  spend it on checkers.
- **Keep the check on every rewrite.** Rewriters make their own slips. Example: one spec's
  rewrite added three wrong numbers beside the four old errors it fixed.
- **Brief a checker light.** Tell it to search with `git grep` (a `grep -r` from the root walks
  `.venv`), to run no tests, and to stop at about 25 calls. Example: that cut one check from
  $5.30 to $3.90. The same agent can write the cold reader's questions.
- **Name the tests in every brief.** Example: left alone, one rename agent ran the full test
  suite for 7.3 hours and $5.33; told which tests to run, the next took 25 minutes and $1.
- **A judge who has not seen the brief catches what the lead's last round adds.** Example: on
  two specs it found 4 and 3 false statements, and 5 and 6 lost facts, after the checker had
  passed the text. Most came from the trim's cuts and the lead's own late fixes. Accept no
  trim that cuts a reason, a qualifier or what a check means.
- **An opening cut to a line target can read worse.** Example: a 19-line opening with four
  cases in one bullet confused 4 cold readers of 5; at 27 lines, one bullet a case, it confused
  none. Let an opening run long before it runs dense.
- **Trial a rule change on one module before a whole pass.** Example: one writer ($4.50) found
  nine unclear or conflicting rules in a new style guide, and a judge ($5.40) found six facts
  the edits lost.
- **Do a mechanical change under 20 lines by hand.** sed, a linter and the module's tests take
  five minutes; an agent takes $1 and 25 minutes.

## Keeping costs down

- **A lead's cost is its context.** Cache reads and writes are three quarters of it. Run
  `/compact` at each clean point, and hand over to a fresh lead session every four or five
  units of work. Example: one compact cut a call from $1 to $0.15.
- **Don't leave an agent waiting.** Each wake rewrites its cache. Example: waiting cost $5.11
  of one writer's $14.30. Spawn an agent once its inputs exist, and continue it with a message
  while its cache is warm.
- **Run at most two xhigh writers at once.** Example: three, with their reviewers, reached the
  5-hour limit in 4.5 hours. A stopped agent resumes with a message, but nothing tells the lead
  when the window reopens.
- **Ask for pages no longer than needed.** A writer's cost is mostly output.
- **Every machine shares every window.** Before pausing your own agents, check what your other
  computer and claude.ai are running.

## A ledger keeps the rules honest

Log one row per agent when a task ends; `usage.py --session <id>` gives the calls and dollars.
The rules above are what the rows showed. Two rows, anonymised:

| Date | Task | Role | Model, effort | Calls | $ | Fix rounds | Outcome |
| :-- | :-- | :-- | :-- | --: | --: | --: | :-- |
| 12-04 | a spec made readable | writer, 2 rounds | Opus 5.5 high | 83 | 7.01 | 1 | 10 false statements fixed; fewer words |
| 12-04 | same | checker, then re-check | Fable 5.2 high | 12 | 5.72 | 1 | 10 false, 1 lost; then 1 and 1 |
