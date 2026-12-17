# Muster docs

Start with the [README](../README.md) to install and use Muster. These pages go deeper.

## Understand it

| Page | What it covers |
|---|---|
| [Design](design.md) | Principles, who enforces what, and why each major choice was made |
| [How it works](how-it-works.md) | Diagrams: architecture, one run's sequence, a task's states, what the pane reads, worker and tier selection with failure handling, cost |

## Use and configure it

| Topic | Where |
|---|---|
| Install and first run | [README: Quick start](../README.md#quick-start) |
| Config keys: workers, routing, `only`, `caps`, tiers, preamble | [README: Configure](../README.md#configure), [example config](../examples/config.example.json) |
| Which setting wins: routing order, fences, tiers, arguments, prompt rules | [README: How settings combine](../README.md#how-settings-combine) |
| Set up by asking Claude | the [`muster-setup` skill](../skills/muster-setup/SKILL.md) |
| The dispatch loop Claude follows | the [`muster` skill](../skills/muster/SKILL.md) |
| Start, monitor and stop a goal | [Auto mode](../README.md#auto-mode), [goal loop](how-it-works.md#auto-goal-loop), [safety](safety.md#auto-mode) |
| The pane and band | [README: The pane](../README.md#the-pane) |
| Tokens, cost and prices | [README: Tokens and cost](../README.md#tokens-and-cost), [`prices.json`](../prices.json) |
| Tier and goal performance (`stats`) | [Stats](stats.md), [Auto goals](stats.md#auto-goals) |
| Safety: what Muster runs, reads, writes and deletes | [Safety](safety.md) (summary in the [README](../README.md#safety)) |
| FAQ, limits | [FAQ](../README.md#faq), [Limits](../README.md#limits) |

## Work on it

| Topic | Where |
|---|---|
| Layout, checks, rules, releases | [AGENTS.md](../AGENTS.md) |
| Auto mode specification | [Auto mode](specs/auto-mode.md) |
| OpenSpec | [Project context](../openspec/project.md), [current specs](../openspec/specs/), [proposed changes](../openspec/changes/) |
| Runner command reference | the docstring at the top of [`muster.py`](../skills/muster/muster.py) |
| Tests | [`tests/`](../tests) |
