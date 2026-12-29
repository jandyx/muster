<div align="center">

<img src="assets/icon.svg" alt="Muster" width="128" height="128">

# Muster

**One Claude Code session. A crew of CLI agents working in parallel. Every task's progress, tokens and cost in a live pane.**

[![CI](https://github.com/jandyx/muster/actions/workflows/ci.yml/badge.svg)](https://github.com/jandyx/muster/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-D97757.svg)](https://github.com/anthropics/claude-code)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Workers: Codex · Claude-compatible · Gemini](https://img.shields.io/badge/workers-Codex%20%C2%B7%20Claude--compatible%20%C2%B7%20Gemini-8B5CF6.svg)](#configure)

[Quick start](#quick-start) · [Agent setup](#set-up-with-any-coding-agent) · [Configure](#configure) · [Auto mode](#auto-mode) · [The pane](#the-pane) · [Quota](#reading-quota) · [Stats](#open-stats-in-claude-code) · [Tokens and cost](#tokens-and-cost) · [How it works](docs/how-it-works.md) · [FAQ](#faq)

</div>

---

Claude plans the work, sends tasks to Codex, Gemini or Claude Code workers, then reviews the results. Open `/muster-panel` to see what each worker is doing and how much quota it has left. Use `/muster-stats` to compare results across sessions.

<p align="center"><img src="assets/screenshot.png" alt="Claude Code with the Muster pane: a plan table with done checks and the review of each finished task on the left; on the right the auto goal, acceptance progress, decisions, each worker&#39;s remaining quota, a session summary with each worker&#39;s share, speed and cache hits, a reviewer subagent at work, live task progress, each task&#39;s model, tokens and cost, and a finished task marked needs review with its check wait and run times; an expanded decision with the action, evidence and a two-line result after completion and the auto band above the prompt" width="100%"></p>

## Why Muster

Claude Code is a good planner and a careful reviewer. Codex accounts and cheaper Claude-compatible backends are good at grinding through well-scoped work. Running them together by hand means repeating the same instructions every session (which account takes which repo, how to isolate parallel edits, what to report) and switching terminals to see who is stuck.

Muster turns that into a habit Claude already knows and a screen you can glance at:

| | Without Muster | With Muster |
|---|---|---|
| Starting a batch | explain workers, accounts and rules again | say "muster: …" |
| Parallel edits to one repo | hope they don't collide | one git worktree per task, automatically |
| "Is it done? Is it stuck?" | switch terminals, read logs | live pane: latest note, latest command, stall warning |
| "What did that cost?" | guess | tokens and dollars per task, per worker, per run |
| Trusting the result | take the worker's "tests pass" | the runner runs the done check and records exactly what changed; Claude reads the whole diff, and the pane marks what nobody reviewed |

## Features

- **A `muster` skill.** Plan → isolate → self-contained prompts → launch in the background → run the done check itself (`--check`) → review the whole diff (`changes.diff`, written by the runner) into `review.md`; the pane marks unreviewed tasks → one report table. The same loop every time.
- **[Auto mode](#auto-mode).** Give Claude one goal. It checks what already works, dispatches the gaps and reviews and merges locally until it can show evidence for every item, hits a limit or needs your authorization.
- **Any number of workers.** Each Codex account is a `codex` worker with its own `CODEX_HOME`; any Claude Code compatible CLI is a `claude` worker; the Antigravity CLI (`agy`, Gemini) is an `agy` worker. Several tasks can run on one account at once.
- **Routing you write once.** Per-repo worker priority with quota fallbacks, workers fenced to certain repos, parallel caps. The fences and caps are enforced by the runner, not left to Claude's memory.
- **Evidence, not claims.** Around each task the runner snapshots the repo and writes `changes.diff` with only that worker's changes, runs the done check itself (`--check`), and flags edits to tests (`tests_touched`) and other tasks in the same repo (`shared_with`). Claude reviews against the brief and records `review.md`.
- **A live pane and band.** Task title, worker, the model it runs on, elapsed time, the worker's latest note and command, a red warning after 2 minutes of silence, the done check while it runs, a one-line result, separate `Needs review` and `Needs fixes` sections so only accepted work counts as Done, foldable runs — and the session's own Claude subagents, running first, finished ones folded. For finished tasks the pane shows how long the last done check waited in the queue and how long it ran. A recheck replaces both times.
- **[Worker quotas](#reading-quota).** Check subscription limits and reset times or a direct DeepSeek balance, even before starting a task.
- **[Tokens and cost](#tokens-and-cost).** Compare metered API costs (`$`) with the estimated API equivalent of subscription work (`≈$`).
- **Session-bound.** A session sees only the runs it started; `claude --resume` brings them back.
- **Stall reports.** `muster.py watch <run-dir>` wakes Claude when a running worker has been silent for 10 minutes (`--stall-min N`), once per silence, naming any open tool call (or noting that none is open). It only reports: Claude decides whether to wait, cancel or relaunch.
- **Rechecking a fixed failure.** `muster.py recheck <task-dir> [--check CMD]` reruns a check-failed task's done check (defaulting to the saved `check_cmd`) and marks the task `done` only when the check passes.
- **A clean-up list.** `muster.py clean` lists old runs, task worktrees and `muster/*` branches, merged or not, with the command for each; it deletes nothing.
- **No dependencies.** The runner is one Python file on the standard library.

## Quick start

**1. Install the plugin**

```text
/plugin marketplace add jandyx/muster
/plugin install muster@muster
```

**2. Let Claude set up your workers**

> set up muster

The `muster-setup` skill finds your Codex logins and Claude-compatible CLIs, asks which repos each one should take, writes `~/.muster/config.json` and checks it with `muster.py doctor`.

<details>
<summary>Or write the config by hand</summary>

```bash
mkdir -p ~/.muster
if [ ! -e ~/.muster/config.json ]; then
  curl -fsSL https://raw.githubusercontent.com/jandyx/muster/main/examples/config.example.json -o ~/.muster/config.json
fi
$EDITOR ~/.muster/config.json
```

Keep only the workers you use. Remove references to the others from `routing`, `only`, `caps` and `tiers`. From the plugin directory, run `python3 skills/muster/muster.py doctor` to check the result.

</details>

**3. Hand Claude a batch**

> muster: profile the slowest tests, audit the serial test group, and draft a tiering plan

Claude shows the plan and starts the workers. Use `/muster-panel` to open or focus [the pane](#the-pane), then press `r` to refresh quota.

<details>
<summary>Install from a local clone instead</summary>

```bash
git clone https://github.com/jandyx/muster ~/workspace/muster
claude plugin marketplace add ~/workspace/muster
claude plugin install muster@muster --scope user
```

</details>

### Set up with any coding agent

Paste this into Claude Code (or another agent with a shell) and it does the whole install:

```text
Install and configure Muster (https://github.com/jandyx/muster) for me:
1. Run: claude plugin marketplace add jandyx/muster && claude plugin install muster@muster --scope user
2. Run: python3 ~/.claude/plugins/marketplaces/muster/skills/muster/muster.py detect
   (if that path does not exist, use the newest muster.py under ~/.claude/plugins)
3. Follow skills/muster-setup/SKILL.md from that repo: propose workers from what detect found,
   ask me only what that skill asks (repos and role per worker, and whether I want tiers), write ~/.muster/config.json,
   then run muster.py doctor until it says ok.
4. Never print auth files or API keys. Tell me to run /reload-plugins when done.
```

**Requirements:** Claude Code with plugin support, Python 3.10+, and the worker CLIs you use (`codex`, `claude`, a Claude-compatible wrapper, or `agy`).

## Configure

`~/.muster/config.json` (set `MUSTER_CONFIG` to use another path):

```jsonc
{
  "runsDir": "~/.muster/runs",                 // where every run is recorded
  "theme": "default",                         // built-in or custom theme ID
  "workers": {
    "codex":      { "type": "codex",  "codexHome": "~/.codex" },
    "codex-work": { "type": "codex",  "codexHome": "~/.codex-homes/work", "args": ["-m", "gpt-6-astra"] },
    "go":         { "type": "claude", "command": "~/.local/bin/go-claude",
                    "args": ["--dangerously-skip-permissions"], "billing": "subscription",
                    "balanceProvider": "opencode-go", "balanceKeyFile": "~/.config/opencode-go/api-key" },
    "deepseek":   { "type": "claude", "command": "~/.local/bin/deepseek-claude",
                    "args": ["--dangerously-skip-permissions"], "billing": "metered", "contextWindow": 1000000,   // optional: overrides context window size
                    "balanceProvider": "deepseek", "balanceKeyFile": "~/.config/deepseek/api-key" },
    "gemini":     { "type": "agy",    "command": "~/.local/bin/agy", "args": ["--model", "gemini-4-neon-high"],
                    "role": "Main implementer: features and multi-file changes." }   // optional: the work Claude gives it
  },
  "routing": [                                  // first match on the task's cwd wins
    { "match": "~/workspace/work-*", "workers": ["gemini", "codex-work", "codex", "deepseek"],   // tried in this order
      "preamble": ["Open pull requests with the repo's pr.sh."],     // added to prompts for these repos only
      "tiers": { "high": { "when": "Anything that touches billing/." } } },   // these repos' rule for a tier
    { "match": "*",                  "workers": ["gemini", "codex", "go", "deepseek"] }
  ],
  "only":  { "codex-work": ["~/workspace/work-*"] },   // this worker refuses any other repo
  "caps":  { "codex": 3, "claude": 5, "agy": 3 },     // tasks at once per worker (by type or by name)
  "slots": 3,                                          // reusable worktree slots per repo (default 3)
  "minFreeGB": 10,                                     // hold tasks queued while the cwd's disk has less free (0: off)
  "minQuota": 15,                                      // try a worker with less than this % of quota left last (0: off)
  "tiers": {                                         // optional: one setting per task, cheapest that suffices
    "low":      { "prefer": ["deepseek"], "args": { "codex": ["-c", "model_reasoning_effort=\"medium\""] } },
    "standard": { "args": { "codex": ["-c", "model_reasoning_effort=\"high\""] } },
    "high":     { "args": { "codex": ["-c", "model_reasoning_effort=\"xhigh\""] },
                  "when": "Cross-module work, concurrency, security or data migrations." }   // optional: replaces the skill's rule
  },
  "preamble": ["Never print secrets or tokens in your output."]
}
```

### One model, two providers

The example uses two Claude Code wrappers that can run the same DeepSeek model. **The wrapper chooses where tasks run.** `balanceProvider` only tells Muster where to check quota. Replace the example commands and key paths with your own.

| Worker | Wrapper connects to | `billing` | `balanceProvider` | [Quota](#reading-quota) shows |
|---|---|---|---|---|
| `go` | OpenCode Go | `subscription` | `opencode-go` | 5-hour, weekly and monthly allowance remaining |
| `deepseek` | DeepSeek directly | `metered` | `deepseek` | Cash balance in the account currency |

Use a separate key file for each provider. Set `balanceKeyFile` to its path, never the key itself. A key file without a provider defaults to direct DeepSeek for compatibility. Omit both fields to disable the lookup.

**Balance only:** keep the worker in `workers`, but exclude it from every route, including a final `"match": "*"` route. Muster can still check its balance. The catch-all matters: if no route matches a directory, the runner does not restrict workers there.

### Tiers and worker settings

**Tiers** are optional; without them every task runs with its worker's own settings. `low`, `standard` and `high` are the only names, each with up to three keys:

- `args`: extra CLI arguments by worker name or type (`codex`, `claude`, `agy`), added after the worker's own `args`. When both keys fit a worker, only the name's list is used; the two are not merged. Change the model with `["--model", "opus"]` for Claude Code, `["--model", "gemini-4-neon-high"]` for agy (`agy models` lists them), or `["-c", "model=\"<model>\""]` for Codex. Codex refuses `-m` twice, and `doctor` flags a tier that adds `-m` to a worker that already sets it.
- `prefer`: workers that take the task first when several have a free slot.
- `when`: one sentence that replaces the skill's rule for picking this tier. A `routing` entry's `tiers.<name>.when` replaces it for those repos.

Claude picks each task's tier; the runner applies `prefer` and `args`. `stats` shows how each tier did (see [How the tiers perform](docs/stats.md)). Asking `muster-setup` in plain words ("high uses opus", "low goes to deepseek") writes these keys for you.

**Worker watchdogs** are optional and disabled by default. Add `watchdog` to a worker to limit its execution. Each setting is a positive integer, and an omitted setting stays disabled.

```json
{
  "watchdog": {
    "timeoutSeconds": 900,
    "maxToolCalls": 60,
    "maxRepeatedCommands": 5
  }
}
```

`timeoutSeconds` limits worker execution for every worker type, excluding queue time and the done check. `maxToolCalls` and `maxRepeatedCommands` apply only to `claude` workers and read their `stream.jsonl`. The former counts tool calls. The latter stops consecutive identical Bash commands with identical results, including empty results and errors. These limits are checked during execution, so a worker may issue additional calls before it is stopped. On a limit, the runner stops the worker and its child processes, preserves partial files and logs, skips the done check, and records a watchdog failure with `failure=task`. Review the partial output and split the task, change its instructions, or choose another worker before retrying. Do not automatically repeat the same task with the same settings. Already running tasks keep the configuration they started with.

`//` comments are allowed, and `doctor` ignores keys starting with `_` at the top level, in a worker, in a `routing` entry and in a tier, so they can hold notes. Check it with `python3 <plugin>/skills/muster/muster.py doctor` (one line per problem, `ok` when usable: broken JSON with its line, unknown keys such as a misspelled `preambel`, wrong types, unknown workers), list workers with `workers`, and see what the machine offers with `detect`.

<details>
<summary>Worker types</summary>

| Type | Runs | Live progress from | Usage from |
|---|---|---|---|
| `codex` | `codex exec --dangerously-bypass-approvals-and-sandbox` with `CODEX_HOME=codexHome` | the agent's notes and `exec` lines in `log.txt` | the session rollout in `codexHome/sessions/` |
| `claude` | `<command> -p --output-format stream-json --verbose <args>` | the last text and tool call in `stream.jsonl` | the final `result` event's `modelUsage`; remaining quota from the last `rate_limit_event` in the final 512 KiB of the `stream.jsonl` of the newest of the worker's last five tasks that streamed one (an unreadable one, or a long tail without one: unknown) |
| `agy` | `<command> --output-format stream-json --dangerously-skip-permissions <args> --print=<prompt>` (agy reads no stdin, so the prompt is an argument) | the last text and tool call in `stream.jsonl` | the final `result` event's `usage`; the model is the `--model` in `args`, and `billing` defaults to `subscription` |

**Gemini through `agy`.** Install the Antigravity CLI (`curl -fsSL https://antigravity.google/cli/install.sh | bash`, which puts `agy` in `~/.local/bin`), run `agy` once to sign in with Google, and list model ids with `agy models`. agy reads the repo's `AGENTS.md`; your Claude Code or Codex skills and MCP servers are not loaded (add servers with `agy mcp add`). agy keeps its sign-in in the macOS keychain under one fixed entry, so several `agy` workers share one Google account and its quota; split them only to give them different models or caps.

</details>

<details>
<summary>What Claude follows vs. what the runner enforces</summary>

| Setting | Claude, when planning | `muster.py`, when launching |
|---|---|---|
| `routing` | picks workers in that order, falls back on quota errors | refuses a worker outside the matching entry's list (exit 3) |
| `role` | puts a worker whose role fits the task first in that task's list; a fallback-only worker last | only its shape (`doctor`) |
| `only` | never plans a fenced worker elsewhere | refuses a task that lists it outside its globs (exit 3) |
| `watchdog` | sizes the brief to the worker's limits | stops the worker when an enabled execution, tool-call or repeated-command limit is reached |
| `caps` | passes each task its whole worker list | queues while every listed worker is full, starts on the first to free a slot (priority, then launch order); counts live processes only |
| `minQuota` | nothing | moves a worker whose quota snapshot shows less than this percent left to the end of the task's list, so a task starts there only when every other listed worker is full or out (default 0, off); never refuses it, applies after a tier's `prefer`, and a worker with no snapshot keeps its place |
| `minFreeGB` | nothing | keeps a task queued (`waiting for disk`) while the volume holding its cwd has less free space than this (default 10, 0 turns it off); starts it once space frees. The pane's worktree line always shows the free space: yellow under twice the limit, red with `new tasks held` under it |
| `slots` | runs `muster.py worktree <repo> <task-id> [--check CMD]` for new parallel writers, passing the planned done check when known and single-line. Falls back to a one-off worktree on exit 4 | uses the hint only to rank eligible free slots. Never runs or stores it and never waits for a busy slot. Prefers a free slot with build output whose last completed check passed that exact command, then any free slot with output, then any existing free slot, then a new slot (up to `slots`, default 3). Breaks ties by slot number. Without a usable hint, picks the lowest free slot. Switches `<repo>-muster-<n>` to `muster/<task-id>` keeping ignored build output, and writes a 30-minute lease under `<runsDir>/.slots/` |
| `tiers` | picks each task's tier by its `when` (the matching `routing` entry's first) or the skill's default rule, and passes `--tier` | moves `prefer` workers to the front of the task's list (after the `only` and `routing` checks), so they win when several have a free slot; appends the tier's `args` after the worker's own |
| `preamble` | adds the lines to every prompt, then the first matching `routing` entry's `preamble` | only its shape (`doctor`) |
| Auto limits | turns your deadline, task cap and optional token threshold into `auto start` arguments | checks the goal id and limits under a lock when a worker takes a task |
| `--check` | writes a done check for each task and passes it | runs it after the worker, one at a time per `runsDir`; a failing check fails the task. Clears `check_timing` in `meta` at the start of each attempt and records queue wait (`wait_ms`) and execution time (`run_ms`) together on completion. A recheck replaces both times in the pane and final report |

Check for `MUSTER_AUTO_REFUSED` first in auto mode (see [refusals](#faq)). For ordinary worker failures, `status` reads `failed: <reason>`: the last error line of its log (secrets such as `sk-…` or `Bearer …` masked, cut to 160 characters), or `exit <code>` when there is none. `meta` keeps it as `last_error`, with the log's path as `log_path`, and the pane shows both. A worker that ran out of disk shows `failed: disk full (ENOSPC), …` and its `result.md` ends with the command to rerun it. A worker that exits 0 but opens its report with `Status: BLOCKED` or `Status: NEEDS_CONTEXT` shows `failed: worker reported BLOCKED` (or `NEEDS_CONTEXT`): its done check is skipped and tasks waiting on it with `--after` are canceled. A failed task records `failure=provider` when the worker's own error line names a provider problem (usage limit, quota, rate limit, too many requests, HTTP 429/401/403/529, overloaded, billing, credits, access token, unauthorized, authentication, `codex_login`, `RESOURCE_EXHAUSTED`). Retry on another worker at the same tier. Any other non-zero worker exit (disk full, a dropped connection, a server error, a crash) records `failure=infra`, and a runner stopped by an outside signal records `failure=interrupted`: retry both at the same tier on the same or another worker. After two such failures in a row on one piece of work, Claude stops and asks in interactive mode, or looks for a different approach in auto; a context or turn limit counts as the task's failure. A `BLOCKED` or `NEEDS_CONTEXT` report records `failure=blocked`: answer it or split the task; a stronger tier does not help. A failed done check records `failure=task`. Canceled tasks have no `failure` key.

</details>

**Staying on.** Once you ask for muster in a conversation, Claude keeps sending implementation work through it until you say stop; small edits and questions it still handles itself. After an automatic compaction the pane reminds the session of this, and of the language you write in, as long as the session has muster tasks on disk. Saying "stop using muster" writes `<runsDir>/.off-<session id>`, which keeps the reminder off.

**Stalls and waiting tasks.** The pane wakes the session that launched a task when the task needs it: once when it ended 3 minutes ago and still waits for review or a rerun, and when its worker has written nothing for 20 minutes, again at 40 and 80 minutes of the same silence, so neither a finished nor a hung task sits for hours. Stall notices ask Claude to act. They never stop a worker or prompt a rerun for an ended goal.

### How settings combine

Your words in the conversation win over the config ("run this on deepseek", "make it high"), subject to runner limits and the [auto safety rules](docs/safety.md#auto-mode). For one task, in order:

| Step | Rule | Who |
|---|---|---|
| Config file | `MUSTER_CONFIG` if set, else `~/.muster/config.json` | both |
| Candidate workers | the **first** `routing` entry whose `match` fits the cwd, so put narrow globs (`~/work/app-ios*`) above broad ones (`~/work/app-*`) and `*` last; to use another worker there, add it to that entry | Claude |
| Independent review | among equally suitable reviewers, prefer a different model family from the one that wrote the change, not just another account. Keep same-family workers as fallbacks in a fresh context. Your choice and the tier's `prefer` still take precedence | Claude |
| Fences | a listed worker outside the matching `routing` entry, or fenced away from the cwd by `only`, refuses the whole task (exit 3), even when you named it; no `routing` entry matching means no route check | runner |
| Tier | the tier you name; otherwise the matching `routing` entry's `tiers.<name>.when`, then `tiers.<name>.when`, then the skill's default rule | Claude |
| Order | the tier's `prefer` moves listed workers to the front; then `minQuota` moves those with less quota left than it to the end, a preferred one too; neither adds a worker | runner |
| Start | the first listed worker under its cap takes the task; `caps.<name>` wins over `caps.<type>`, default 3 for `codex` and `agy` and 5 for `claude`; on a full worker, higher `--priority` starts first, then launch order | runner |
| Arguments | later wins: the CLI's own settings (a Codex home's `config.toml`, a wrapper's defaults), then the worker's `args`, then the tier's `args`. Codex refuses `-m` twice, so `doctor` flags it | runner |
| Prompt rules | added, never replaced: global `preamble`, then the matching `routing` entry's `preamble`, then repo rules from your own instructions, which Claude copies into the brief | Claude |
| Prices | `~/.muster/prices.json` replaces the plugin's `prices.json` model by model | runner |

For example, a `low` task in `~/workspace/work-app` matches the first route. The tier moves `deepseek` ahead of `gemini`, `codex-work` and `codex`. The `go` worker is only in the catch-all route, so it cannot take this task. If `codex-work` runs it, its own `-m gpt-6-astra` combines with the tier's medium reasoning effort. The prompt includes both the global and route-specific preambles.

## Auto mode

After [setup](#quick-start), give Claude a goal and any limits in your own words:

> /muster-auto Fix the failing parser tests and verify the full suite. Stay in the parser and its tests. Stop after two hours or 12 new tasks.

You can also start with `muster auto: <goal>`. Only a user can start auto. Claude writes a goal card with your original request, objective, numbered acceptance checks, scope and base branch, forbidden actions, limits and assumptions. It shows the resolved local deadline and starts without waiting for confirmation.

| Command | What happens |
|---|---|
| `/muster-auto <goal>` | Start one goal in this session. An active goal must end before another can start. |
| `/muster-auto` or `/muster-auto status` | Open the pane and show status. You can also ask a question or steer the work without canceling it. |
| `/muster-auto off`, `/muster-auto stop` or "stop auto" | Stop the goal and cancel its queued and running tasks, even mid-turn. Ordinary muster stays on. |

Compaction and `claude --resume` keep the goal and deadline. A new session, `--fork-session` or `/clear` starts without it. Each activation gets a fresh `goal_id`. Ended goals stay ended.

**Limits** apply per goal. Give them in the request. Claude passes them to `muster.py auto start`.

- **8 hours** by default (`--hours` or an absolute `--until`). The deadline also covers retries, queued work and checks.
- **60 new tasks** (`--max-tasks`) and at most **3 times that many starts** including retries (180 by default). A start counts when a worker takes the task. Canceling later does not refund it. A recheck uses no slot.
- **Worker tokens recorded** (`--budget-tokens`, optional). This checks input plus output across all attempts before starting another worker. Usage arrives at exit, so concurrent workers can overshoot. Missing or corrupt finished usage blocks budgeted starts. Unpriced tokens count. Main Claude turns and subagents are excluded. There is no dollar budget.

Claude makes engineering choices within the approved scope and records who chose what and why in `decisions.jsonl`. It links the action and observed outcome to that choice. A task needing your authorization goes to **To decide** and the goal ends **blocked**. Existing inbox items stay visible. During Auto, answering an old question only records the answer on the original task. Answers to Auto tasks never restart a goal. The closing summary gives the outcome, evidence for each item, local merges, decisions, worker usage and anything left for you. See [the loop](docs/how-it-works.md#auto-goal-loop) and [safety rules](docs/safety.md#auto-mode) before leaving it unattended.

## The pane

Run `/muster-panel` to open the pane and give it keyboard focus, even with no tasks running. Muster also requests it when you start a batch or an auto goal. Press `Esc` to return to the prompt.

**Want the pane on the right?** [Claude Code places the pane](https://code.claude.com/docs/en/plugins/mods/interface) beside the conversation in a wide fullscreen terminal, or above the prompt otherwise. Maximizing the window alone does not switch renderers. Run `/tui` to check the mode. If it says classic, run [`/tui fullscreen`](https://code.claude.com/docs/en/fullscreen), then reopen `/muster-panel` after the session reloads.

### Choose a theme

Run `/muster-theme` without arguments or select **Theme** in the pane. The dot marks the applied theme. Move the arrow with ↑ or ↓ to preview a different one. Press Enter to apply or Esc to cancel. You can also click a name, then **Apply** or **Cancel**. Closing the pane discards a preview.

Preview changes the pane, the band above the prompt and `/muster-stats` together. The chooser includes sample statuses even before the first run. To skip the chooser, run `/muster-theme light`, `/muster-theme dark`, `/muster-theme default` or supply a custom theme ID.

**Default** uses blue for Running, amber for Needs review and purple for To decide. **Light** and **Dark** adjust accents, secondary text and worker colors for light and dark backgrounds. Claude Code and your terminal supply the actual colors and background. Switching a Muster theme leaves the rest of Claude Code unchanged.

Applying a theme lasts for this session. Set the top-level `"theme": "dark"` in `~/.muster/config.json` or the file named by `MUSTER_CONFIG` to choose the startup theme. Missing or invalid selections fall back to `default`.

### Add a custom theme

Add a `themes` object alongside `workers` in your config. Each entry inherits a built-in palette and overrides only the roles you specify. For example, these top-level fields add **ocean** to the chooser and select it at startup.

```json
{
  "theme": "ocean",
  "themes": {
    "ocean": {
      "extends": "dark",
      "tokens": {
        "running": "ide",
        "needsReview": "claude",
        "toDecide": "permission"
      }
    }
  }
}
```

Start a new session after editing the file. Preview **ocean** from the list or apply it with `/muster-theme ocean`. The [example config](examples/config.example.json) includes this palette and keeps `default` selected. Muster skips invalid entries independently. Run `python3 <plugin>/skills/muster/muster.py doctor` to see which entries need attention.

| Field | Contract |
|---|---|
| Theme ID | 1–32 lowercase ASCII letters, digits or hyphens, starting with a letter. Built-in IDs and `constructor` are reserved. |
| `extends` | Optional. Choose `default`, `light` or `dark`. Omit it to inherit `default`. |
| `tokens` | Map the roles below to named colors. After inheritance, use distinct keys for `running`, `queued`, `needsReview` and `toDecide`. |
| `workers` | Optional array of eight distinct named colors, in slot order. The same worker uses the same slot across views. |

Supply at least one token override or a worker palette. The three fields above are the only ones accepted inside a definition.

| Role | Tokens |
|---|---|
| Text and controls | `plain`, `text`, `muted`, `inactive`, `selected`, `brand` |
| Tasks and agents | `running`, `queued`, `failed`, `needsFixes`, `needsReview`, `done` |
| Inbox and Auto | `toDecide`, `decided`, `auto`, `waiting` |
| Health and limits | `positive`, `caution`, `critical` |
| Prices and stats | `metered`, `subscription`, `statsAccent`, `statsHighlight` |

Allowed color names are `text`, `inverseText`, `inactive`, `subtle`, `suggestion`, `remember`, `success`, `error`, `warning`, `merged`, `claude`, `permission`, `planMode`, `autoAccept`, `promptBorder`, `bashBorder`, `ide`, `cyan`, `red` and `green`. Host themes may draw different keys alike. Check the preview on your terminal. Custom themes contain only data. Raw RGB, hex, escape sequences and scripts are unsupported.

### Reading quota

Press `r` to refresh all workers. The pane also refreshes every five minutes. These two rows show different units:

```text
go        ━━━━──────  5h 80% · 7d 42% · 7d resets 11-23 08:00
deepseek              Balance ¥86.40 · metered
```

- **Subscriptions:** percentages show remaining allowance, not usage. The pane lists `5h` before `7d` when available. The bar, highlight and reset time follow the window with the least remaining (here, `7d` at 42%). The [OpenCode Go monthly allowance](https://opencode.ai/docs/console/go/#usage) appears only when it limits the worker.
- **DeepSeek:** the amount is the direct account balance. There is no percentage bar because the balance has no fixed maximum.
- **Status:** `OUT until` shows when Muster will retry the worker. `UNKNOWN` means no reading is available and includes the last fetch error if known. `metered` alone means no balance lookup is configured.

To refresh just one worker, run either command from the plugin directory. The name after `--worker` is the key under `workers` in your config.

```bash
python3 skills/muster/muster.py workers --worker go --refresh
python3 skills/muster/muster.py workers --worker deepseek --refresh
```

Omit `--worker NAME` to check all workers. Add `--json` for scripts: `balance_provider` identifies the service, while `source` describes how Muster obtained the quota reading.

### Tracking work

The band above the prompt counts tasks across runs, most urgent first. Only accepted work fills the bar. A retry linked by `--retry-of` counts as the same piece of work, even in a different run. The latest attempt decides its status. Older runs use names such as `x`, `x-r2` and `x-r3` within a run. Canceled work leaves the total.

Below Quota, the session summary shows runs, tasks, tokens, cache hits, cost and worktree usage. Each worker row shows its token share, output speed and cache hits. A task percentage comes from a worker's `Progress: 12/40` or `Progress: 45%` line. Running tasks show context usage per call, with warnings at 60% and 80% of a known window. Finished tasks show peak context and, when measured, the latest done check's queue wait and execution time (`check waited 3m10s · ran 1m52s`).

**In auto**, the band starts with `∞ auto` before `⇉ muster`, even with no open runs. Before the first task it can read `∞ auto · 0/60 · 7h58m left`. The prefix disappears at the end. Above Quota, **∞ Auto mode** shows the title, elapsed time, acceptance count when known, time left and local deadline, new tasks, attempts, worker tokens recorded and cost, decisions and last cycle. It flags repeated blockers and cycles without progress. Time warns below 20% left and task, attempt and token counts warn at 80% used. `≥` marks partial totals and `unknown` unreadable usage.

The header reads **Pursuing** for queued or running work, **Waiting** for a verified wait or **Idle** when neither applies. When the goal ends, elapsed time freezes and the outcome replaces time left: **Goal met**, **Needs you**, **Time reached**, **Task limit reached**, **Budget reached** or **Stopped**. `/muster-panel` also includes status in its text output.

Above the runs, **Claude agents** lists the subagents this Claude Code session spawned — the Agent tool's, including plugin agents such as `oh-my-claudecode:executor-high`. Running and waiting ones show with their status and, while they work, their latest tool call (`$ …`); finished ones fold into a count. The engine supplies the list (`$.agent.list()`), so they carry no worker, tokens or cost.

| Key | Does |
|---|---|
| `/muster-panel` | open and focus the pane |
| `/muster-theme [name]` | preview themes, or apply a named theme directly |
| `ctrl+x`, then `tab` | move focus between the band and the pane |
| `↑` `↓` | scroll |
| `tab` · `enter` | move between runs · fold or unfold one |
| `e` · `c` | expand all · collapse all |
| `r` | refresh worker quota (throttled to once per 15s) |
| `esc` | back to the prompt |

Inside a run, tasks are grouped as Running, Queued, Failed, Needs fixes, Needs review, Canceled and Done; earlier attempts of reworked tasks fold under Retried. A task that changed nothing counts as a finished read-only review once `review.md` covers it, whatever its verdict. Done holds only reviewed work (and older tasks with no recorded diff); the `status` file still says `done` for the others, because the worker and its check succeeded. When a run has stopped working and tasks in it still wait for review or fixes, the session that dispatched it is sent back once per task at the end of its turn; a closed session is not reopened.

**To decide** lists what only you can settle, in your language: a question Claude wrote into the task's `decision.md`, with what each option leads to and which it recommends. The section hides when empty. Answered items stay under **Decided**. Picking an option sends it to Claude as your answer; **Other…** only fills the prompt box for your own. Reviewed work is not listed. In interactive mode Claude merges an approved task's `muster/*` branch into the branch it started from on its own, resolving conflicts itself, and records `Merged:` in `review.md`. The band shows `⚖️ N to decide` while anything waits there, even after its run has finished.

**∞ Auto decisions** counts choices by actor and outcome. It shows five choices at first, with failures, pending outcomes, unverified results and risks ahead of routine successes. Select **More decisions** to see the rest. Each choice takes one line. Failed or unverified actions also show a short outcome when available. Expand a choice for the full text, question, rationale, alternatives, risks, action, evidence and timestamps. Linked task status, review, check and failure log references come from the same session and goal.

| Mark | Meaning |
|---|---|
| ✗ | The action failed, with evidence recorded. |
| ○ | The active goal still owes an outcome for this choice. |
| ? | The outcome is unverified, missing after a stop or from an older record without a status. |
| ✓ | The action succeeded, with evidence recorded. |

The closing **Result** appears above the choices and takes at most two lines. **Summary notes** keeps the report's own decision notes separate from the count. With no valid log, the pane previews up to two notes and labels them **from summary**. Fold **Auto decisions** to hide the whole section, or use `e` and `c` to expand and collapse all. The report and log stay in `<runsDir>/.auto-<session>/`. When another goal starts, the previous files are archived under `history/<goal_id>/` there.

Finished runs fold to one line with their totals; a run with work left to review or fix stays open. A toast tells you when a task ends. Each worker keeps one color everywhere, and each task shows its model and reasoning effort when available.

### Open stats in Claude Code

Run `/muster-stats` and press `3` to compare workers. The command reads `muster.py stats --json` once and returns a text overview even in sessions without panes.

| Keys | Action |
|---|---|
| `1` · `2` · `3` · `4` | Overview · Repos · Workers · Models |
| `a` · `w` · `m` | All time · Last 7 days · Last 30 days |
| `Tab` · `Shift+Tab` | Cycle through selections |
| `↑` · `↓` · `Page Down` · `Esc` | Scroll one row · page down · return to the prompt |

**Switching providers?** Give the new provider a new worker name. Stats group work by the worker that started it. Reusing a name combines old and new work in the same row. Changing the config does not rename historical records. For workers with quota lookups, new tasks save the provider and billing mode at launch so recalculating usage preserves them.

**Reading the numbers.** Models compares results overall, then by tier and repo where at least two models each settled 10 or more pieces of work. `Out tok/s` uses model generation time, excluding tools and checks, or wall time for older runs without `api_s`. Cost per accepted piece shows `-` when fewer than half the settled pieces have a price. See [how stats count retries and costs](docs/stats.md).

## Tokens and cost

- **Metered workers** (such as DeepSeek directly) show billed dollars in green, marked `peak` when they started in DeepSeek's peak hours (weekdays 01:00–04:00 and 06:00–10:00 UTC, double price). The skill warns before a large, non-urgent peak batch. In auto it prefers off-peak or subscription workers when time allows and logs the choice.
- **Subscription workers** (such as Codex on a ChatGPT login or OpenCode Go) show `≈$` when a price is available: the API equivalent, not a charge or the remaining allowance.
- **Codex is priced per request**, so requests past the long-context threshold use the long-context rate.
- **Prices** live in [`prices.json`](prices.json) with their source and date. Override any model in `~/.muster/prices.json`. `python3 scripts/update_prices.py [model …]` refreshes them from LiteLLM's community price list, the one ccusage uses, and adds the models you name.

The full decision chain is drawn in [docs/how-it-works.md](docs/how-it-works.md#how-a-tasks-cost-is-worked-out).

## How the tiers perform

`python3 <plugin>/skills/muster/muster.py stats` reports, per tier, worker and model, how much work was accepted, how often it passed first time, how many attempts and minutes it took, and what each accepted piece cost. History is kept in a SQLite ledger at `~/.muster/ledger.db`, so stats outlive deleted runs; `/muster-stats` shows the same data in a pane. Options, how work is counted and every column: **[docs/stats.md](docs/stats.md)**.

If the window includes auto goals, `stats` appends an [Auto summary](docs/stats.md#auto-goals) and `/muster-stats` shows it in Overview. Compare goals met per ended goal (including stopped goals), wall time, new tasks, retries, completed and open work, task success, first pass, decisions and worker usage. A goal counts in full on its start date. Later manual fixes leave its end snapshot unchanged.

## How it works

Claude runs the `muster` skill, which calls `muster.py` once per task in the background. `muster.py` checks the fences and caps, starts the worker, writes everything under `runsDir`, and prices the usage when the worker exits. The pane reads those files every 5 seconds, and asks the engine for the session's own subagents on the same poll.

In auto, Claude checks authority and limits, handles finished work, then verifies the numbered items on the integrated branch before dispatching any gaps. It rechecks evidence after merges. A live wait needs a reason and a wake source. Three failed rounds leave that piece open, two outside failures in a row stop that approach and three cycles without progress trigger a blocker audit. Completion requires current evidence for the whole goal.

Architecture, a run's sequence, a task's states and what each pane row reads are drawn in **[docs/how-it-works.md](docs/how-it-works.md)**. Why it is built this way is in **[docs/design.md](docs/design.md)**; **[docs/](docs/README.md)** indexes all of it.

<details>
<summary>Where things are kept</summary>

| What | Where | Size, roughly |
|---|---|---|
| Runs: prompts, status, logs, results, usage, `changes.diff`, `check.txt`, `review.md` | `runsDir` (`~/.muster/runs`) | 1–3 MB per run; `log.txt` is the bulk |
| Auto card, state, decision log and closing summary | `<runsDir>/.auto-<session>/` holds `goal.md`, `state.json`, `decisions.jsonl`, `summary.md` and earlier goals in `history/<goal_id>/` | grows with decisions and goals |
| Stats ledger (settled work, legacy counts and auto snapshots) | `ledger` (`~/.muster/ledger.db`) | a few KB per hundred tasks |
| Event log (append-only runner decisions and lifecycle) | `events` (`~/.muster/events.jsonl`) | ~200 bytes per event |
| Worker transcripts | each CLI's own folder (`codexHome/sessions`, the Claude profile's `projects`) | owned by those tools |
| Worktree slot leases (task id and timestamp) | `<runsDir>/.slots/<slot-dir>` | a few bytes per slot; live for 30 minutes until a task dir takes over |
| Worktrees for parallel writers and every auto writer | reusable slots `<repo>-muster-<n>` next to the repo (up to `slots`, default 3), plus one-off worktrees when all slots are busy; branch `muster/<task>` | bounded by `slots` (ignored build output stays across tasks) |

Auto tasks record `goal_id` in `meta`. The ledger's `pieces` schema goes from 2 to 3 with that field (null for manual work and older rows). `auto_goals` (schema 1) holds ids, times, status and numbers only. Goal and decision text, acceptance items, free-text reasons, prompts, diffs and check output stay out of the ledger. `clean` leaves `.auto-*` alone.

`python3 <plugin>/skills/muster/muster.py clean [--days N]` updates the stats ledger first, then lists what could go without deleting anything: logs and work files of 1 MB and up that the pane does not read, in runs untouched for N days (default 14; a failed task keeps `log.txt` and `stream.jsonl`), reusable slot worktrees (with their build output size and state: `free`, `busy`, `dirty` or `unmerged`), non-slot task worktrees (with their build output size) and `muster/*` branches, each marked merged or not (rebased and cherry-picked work counts as merged) and with uncommitted changes counted, next to the command that would remove it. Passing `--apply` deletes those run files, keeping every run folder and what the pane shows (`status`, `meta`, `prompt.md`, `result.md`, `usage`, `review.md`, `decision.md`, `changes.diff`, `check.txt` and small files), drops `thinking_tokens` progress lines from any kept `stream.jsonl` (`claude` workers' `stream.jsonl` also drops them after the worker exits), and (optionally limited by `--only <worktree>`, which trims no runs) removes only merged, clean non-slot task worktrees — deleting ignored files (build output, local config such as .env) with the worktree, while keeping active queued or running tasks' worktrees — and merged `muster/*` branches not checked out anywhere; slot worktrees (`<repo>-muster-<n>`) are never removed and are listed with their build output size and state. In interactive mode the `muster` skill runs `clean --apply --only <worktree>` after merging a non-slot worktree. Run folders, slot worktrees, unmerged or dirty worktrees, the main checkout and non-`muster/*` branches stay manual.

</details>

## Safety

> [!WARNING]
> Workers and done checks run with approvals and sandboxing off (`codex` with `--dangerously-bypass-approvals-and-sandbox`, `agy` with `--dangerously-skip-permissions`, `claude` workers with the flags you configure). The folder you give a worker is only where it starts: it runs as your user, with your files, environment and network. Use Muster in repos you trust, keep secrets out of prompts, and check what was merged before you push.

- **Interactive merges.** Claude merges each approved task's `muster/*` branch into the local branch it came from without asking: it commits the worker's leftovers, stashes your uncommitted edits around the merge if git needs it, and resolves conflicts itself. A lone writer may work in your main checkout directly. Not pushing, force-pushing or opening pull requests is a rule Claude follows, not something the runner enforces; use branch protection for a hard gate.
- **Auto merges locally.** Every writer uses a worktree. Claude merges approved changes into `muster/auto-<goal_id>` from the starting HEAD for you to review, or a base named in the card when the checkout is clean. It never stashes or resolves your edits. Auto forbids pushes, force-pushes, creating or editing pull requests, deploying, publishing, changing remote resources and editing outside scope. New dependencies require your explicit permission in the goal. These are skill rules. Worker permissions stay the same.
- **Auto can keep dispatching.** The skill uses `muster.py auto` subcommands `start`, `status`, `cycle`, `decide`, `outcome` and `end`. Attributed decisions require the current goal ID. Missing outcomes prevent completion and never delay a stop. The pane can submit a wake-up prompt after an idle answer, at most twice in a row without accepted work or a new start. The runner checks `run --goal-id` and returns `MUSTER_AUTO_REFUSED` for limit violations. The token threshold gates starts and can be exceeded.
- **Workers can outlive the session.** Quitting alone can leave detached work running. `muster.py cancel <task-dir>` stops a task and its child processes. Turning auto off, pressing Stop, aborting or ending the goal cancels its queued and running tasks. The deadline also stops live workers and checks. An optional worker `watchdog` also stops its processes when a configured execution, tool-call or repeated-command limit is reached, preserves partial files, and records a failed task.
- **Diffs without touching your work.** `changes.diff` comes from a throwaway copy of the index; your index, branches and files are untouched. It does write unreferenced objects into `.git` (removed by `git gc` after about two weeks; Git LFS copies need `git lfs prune`).
- **Deletes are narrow, not zero.** `muster.py clean` only lists. `clean --apply`, which Claude can run on a single worktree after merging it, removes large unread run files, merged clean task worktrees (with their ignored files, such as build output or a local `.env`) and merged `muster/*` branches. Auto forbids global cleanup and branch deletion. It may remove only its own merged, clean non-slot worktrees after checking ignored files for loss. Reusing a slot worktree runs `git clean -fd` there. Rerunning a task dir deletes its previous `stream.jsonl`. Run folders, unmerged or dirty work, other branches and the main checkout are never removed.
- **Network.** Workers send prompts and whatever they read to their model providers. Muster itself reads Codex quota with a GET to `chatgpt.com` using that account's token and runs `agy usage`. For Claude wrappers with `balanceKeyFile`, it sends a read-only GET with that key to `opencode.ai/inference/go/v1/usage` for `opencode-go` or `api.deepseek.com/user/balance` for `deepseek` (default). The first `muster:` or `/muster` of a session checks GitHub for a newer release.
- **Local readers.** An `agy` worker gets its prompt as a command-line argument, visible in the process list. Run folders, logs and `~/.muster` use your umask, so on a shared machine `chmod 700` them.
- **What is kept.** The goal card (including your request), state, decisions and summary stay in `.auto-<session>/`. In `~/.muster/ledger.db`, `auto_goals` keeps numeric snapshots and `pieces` records `goal_id`. Run folders keep each prompt, diff and review until you delete them. `~/.muster/events.jsonl` records task events and, on failure, one error line from the worker or check output with known secret patterns masked; it is never trimmed.

Every command's exact reads, writes and deletes: **[docs/safety.md](docs/safety.md)**.

## FAQ

<details>
<summary><b>Does it work with oh-my-codex or other Codex wrappers?</b></summary>

Workers run plain `codex exec`, which still loads the worker's `codexHome` (its `AGENTS.md`, config and skills). Runtime hooks that a wrapper adds around interactive sessions do not run.

</details>

<details>
<summary><b>Can I use it without Codex?</b></summary>

Yes. Configure only `claude` workers (Claude Code on another backend, or any CLI that accepts `-p --output-format stream-json`) or `agy` workers (Gemini through the Antigravity CLI; sign in once by running `agy`).

</details>

<details>
<summary><b>Why is a task "failed: refused"?</b></summary>

Exit 3 with `MUSTER_AUTO_REFUSED` means the goal id or state disallows the launch or a limit was reached. Check `/muster-auto status`. Claude reports the refusal without retrying. Otherwise exit 3 means a worker it was given is fenced away from that repo (`only`) or not in the `routing` entry matching it; `status` names which. A worker at its parallel cap (`caps`) does not refuse; the task shows `queued` until a slot frees.

</details>

<details>
<summary><b>A task shows "canceled", "failed: lost" or "failed: interrupted".</b></summary>

`canceled`: Claude stopped it on purpose with `muster.py cancel` (superseded, no longer needed), a task it runs `--after` failed, or its auto goal ended or reached its deadline. Cancellations do not count as failures. `interrupted`: the runner was told to stop (SIGTERM, SIGHUP, Ctrl-C); it stopped the worker and recorded that. `lost`: the runner process is gone without writing a final status (killed with SIGKILL, a crash, a reboot), so the pane marks it instead of showing a `running` that never ends. Read the task's `log.txt` or `stream.jsonl` for what the worker got done. Editing `muster.py` while tasks run is safe: Python reads the whole file at start.

</details>

<details>
<summary><b>What does "needs review" mean?</b></summary>

The task finished, but nobody has approved its `changes.diff` yet, so it does not count as Done. It clears when `review.md` in the task folder has `Verdict: Approved` and the `changes_sha256` from `meta`, so a review of an older diff does not count. `needs fixes` means a review of the current diff ended in `Verdict: Needs fixes`. Claude merges only approved tasks; the pane shows what was taken on trust.

</details>

<details>
<summary><b>I resumed a session and the pane is empty.</b></summary>

Runs are tied to the session id that started them. `claude --resume` keeps the id; `--fork-session` and `/clear` start a new one, so earlier runs stay on disk but leave the pane.

</details>

## Limits

- The peak or off-peak price is chosen by a task's start time; public holidays are not modelled.
- `≈$` is an estimate of API cost, not what a subscription charges.
- For `codex` and `claude` workers, the pane keeps the latest progress row (e.g. `▰ 0/5 (0%) check the release flow`) through long tool runs. Only newer notes appear below it with `↻`.
- A Claude agent's latest tool call is kept in memory: a plugin reload forgets it until that agent calls another tool.
- The pane lists all runs of the current session, with no run-count limit.
- `changes.diff` cannot tell who made a change: edits you make by hand in the same repo while a worker runs land in its diff (other muster tasks are named in `shared_with`). A large untracked, un-ignored folder makes the snapshot slow.

## Contributing

Issues and pull requests are welcome. Coding agents: read [AGENTS.md](AGENTS.md) first. Before sending a change:

```bash
claude plugin validate .                  # manifest, hooks module, marketplace
claude plugin test .                      # pane and band
python3 -W error::ResourceWarning -m unittest discover -s tests   # runner, pricing, fences, caps, snapshots
```

Releases are automatic: a merge to `main` that changes what the plugin runs bumps the version and publishes a release. Label the pull request `major`, `minor` or `patch` (no label means minor).

## License

[MIT](LICENSE) © jandyx
