# Design

Why Muster is built the way it is. [How it works](how-it-works.md) draws the parts; this page explains the choices behind them and what each one gives up.

## Principles

1. **Claude decides, workers execute.** Claude Code plans, writes each brief, reviews and reports. Codex accounts and Claude-compatible backends do well-scoped work. Judgment stays with the model that has the user's context; volume goes to cheaper or separately billed workers.
2. **Evidence over claims.** A worker's "tests pass" is a claim. The runner records what changed (`changes.diff`), runs the done check itself (`check.txt`) and flags edited tests (`tests_touched`). A task that changed code counts as Done only when `review.md` approves that exact diff (`changes-sha256`), or the user overrides in interactive mode; a read-only task is done once a review covers it, whatever the verdict, since its report is the result.
3. **Hard limits in code, judgment in the skill.** The runner can count starts, check identities and enforce a deadline. Claude follows the review and Git rules in `SKILL.md`.
4. **Files are the interface.** The runner and the pane share task folders and per-session goal files. Either side can be rewritten, restarted or inspected with `cat`.
5. **Nothing irreversible by default.** Muster never pushes or opens pull requests on its own, and Claude merges only reviewed, approved work into the local branch. It deletes only what is provably safe: `clean --apply`, which the interactive skill scopes to one worktree after a merge, removes merged, clean task worktrees and merged `muster/*` branches, and a reusable slot worktree is switched to a new task only when it is clean and its work is merged. Everything else `clean` lists for the user to run.
6. **No dependencies.** The runner is one Python file on the standard library, and prices ship with the plugin. Nothing is installed or fetched while tasks run.

## Who enforces what

```mermaid
flowchart LR
    subgraph skill["SKILL.md: Claude follows"]
        routing["routing order and fallbacks"]
        preamble["preamble lines in every brief"]
        tierpick["which tier a task gets (rubric or tiers.*.when)"]
        review["review against the brief, review.md"]
        goal["auto: verify acceptance, log decisions, merge in scope"]
        escalate["when to escalate a tier"]
    end
    subgraph runner["muster.py: enforced"]
        only["only, routing: refuse off-route or fenced workers (exit 3)"]
        caps["caps: queues over the limit"]
        tierapply["tier prefer and args"]
        check["--check: fails the task"]
        evidence["changes.diff, tests_touched, shared_with"]
        limits["auto: bind goal id, limit starts, stop at deadline"]
        failure["failure kind in meta"]
    end
    subgraph pane["Pane: shows"]
        state["Needs review / Needs fixes / Done"]
        auto["goal state, decisions and idle wake-up"]
        reminder["Stop hook: sends the session back to unreviewed work"]
    end
    skill --> runner --> pane
```

The runner enforces the checks it can make from recorded state. Claude decides whether evidence is sufficient and which changes fit the goal. The pane makes those decisions visible. [Safety](safety.md) lists the boundaries.

## Decisions

### A task folder, not a database or a socket
Each task is a folder with `prompt.md`, `meta` (key=value), `status`, a log, `result.md`, `usage`, `changes.diff`, `check.txt` and `review.md`. Claude writes `prompt.md` and `review.md`; the runner writes the rest (a Codex worker writes `result.md` itself through `codex exec -o`); the pane only reads. Plain files survive crashes, need no server and let a person debug a run with a text editor. The cost is a contract: a change to any of these files is a change to both sides, so [AGENTS.md](../AGENTS.md) lists them.

### Review is bound to the diff
`review.md` must carry the `changes_sha256` from `meta`. A review of an older diff stops counting the moment the diff changes, so a fix round cannot inherit an approval. The pane keeps a changed diff out of Done until a review approves it (tasks from before diffs were recorded show no review state), and the progress bar fills only with accepted work, because a finished worker is not finished work.

### The change must not grade itself
Claude reads changed tests and check scripts first: a weakened assertion or a skipped test is Critical unless the brief asked for it. Large diffs go to a fresh reviewer that never saw the author's reasoning. The value of that reviewer comes from not sharing the author's context, not from a stronger model.

### Retries are one piece of work
A rerun launched with `--retry-of` joins the attempt it replaces, across ids and runs, and the newest attempt decides, as a CI retry does. Without this, every fix round added a task to the total, so progress looked worse the more carefully work was checked.

### Tiers are explicit, not learned
Model routers and cascades in the research literature learn from single-turn benchmarks with large volumes. Muster's tasks are multi-step and far fewer, too few to train on and too different to borrow from. So a task gets one of three named tiers chosen by Claude from a written rubric (or the user's `when`), and the config maps each tier to workers (`prefer`) and CLI arguments (`args`). `stats` reports what each tier delivered so a person can adjust the mapping.

### Only task failures escalate
A failure records why: `task` (failed done check), `blocked` (the brief lacks something), `provider` (quota, rate limit, auth), `infra` (disk, network, crash) or `interrupted`. Only a task failure can say the tier was too weak, and even then a narrow fix keeps its tier. The rest rerun at the same tier: a stronger model does not fix a full disk or a missing answer. They do not count as failed rounds, so two in a row stop that path. Interactive sessions ask the user and auto looks for a grounded alternative. A context or turn limit is the task's failure, since the task outgrew the worker.

### Prices are a snapshot
Costs are computed when a task ends, from `prices.json` plus the user's `~/.muster/prices.json`. Subscription work shows `≈$`, the API-equivalent, so accounts can be compared even when no money changes hands. Fetching prices at run time would add a network call and a failure mode to every task.

### The session owns its runs
Runs record the session that started them. The pane shows that session's runs, and when a turn ends with finished work still unreviewed, a Stop hook sends that same session back once per task. Reviewing is the dispatching session's job; nothing else would remind it.

### Auto authority ends with one goal
Only explicit user input starts [auto](../README.md#auto-mode). The session id survives compaction and resume, but a session can have several successive goals. A fresh `goal_id` per activation lets the runner reject stale launches and the pane suppress old reminders. Off, interruption and every terminal state revoke authority. Starting again archives the old files. A progress question leaves the current goal intact.

### Verify the integrated result before assigning more work
Passing checks in two worktrees can still yield a broken merge. Claude checks the original numbered items again on the integrated branch, dispatches only gaps and records consequential choices in `decisions.jsonl`. The user keeps authorization decisions. Every auto writer gets a worktree. A local `muster/auto-<goal_id>` from the starting HEAD keeps unattended merges away from user edits. Only a clean checkout allows integration into a base the card names.

### The runner owns limit states
Two workers can race for the last start. Checking and counting under the same lock as worker selection makes the result unambiguous. Only the runner can set `time_limited`, `task_limited` or `budget_limited`. Claude cannot turn them into successes. Absolute deadlines survive resume and stop live checks too. A separate attempt cap bounds retries without charging them as new tasks.

### Events keep the goal moving
Worker exits and `watch` normally wake Claude. A verified wait needs a live process, a reason and a wake source. The Stop hook and a bounded idle prompt cover an early answer when nothing else will wake the session. These events need no polling loop or daemon. Persisting progress counters keeps compaction from buying three more fruitless cycles.

### Freeze the result when auto ends
A user may finish open work later. A frozen `auto_goals` snapshot keeps that work open in the goal's history while ordinary task stats can change. This also preserves goals that needed zero launches. Readable decisions stay with the card on disk. The ledger retains counts and identifiers for [stats](stats.md#auto-goals).

## Trade-offs we accept

- Workers run with approvals and sandboxing off. Isolation comes from worktrees, fences and review, not from a sandbox (see the README's Safety section).
- `changes.diff` cannot tell a worker's edits from a person's edits in the same repo during a run.
- The tier rubric and escalation are followed by Claude, not checked by the runner. A wrong tier costs money or a retry, not data.
- Peak pricing is chosen by a task's start time; holidays are not modelled.
- Auto spends extra disk space on worktrees and leaves a local integration branch to review. An idle wake-up can cost another model turn. There is no scheduler to reopen a closed session.
- Worker tokens recorded at exit can lag parallel starts. The optional threshold can overshoot, and missing subscription prices make a dollar budget unreliable.
