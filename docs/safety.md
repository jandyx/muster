# Safety

Everything Muster runs, reads, writes and deletes, command by command. The short version is in the [README](../README.md#safety).

> [!WARNING]
> Workers run with approvals and sandboxing off (`agy` workers with `--dangerously-skip-permissions`): they can run any command in the folder you give them. An `agy` worker gets its prompt as a command-line argument, so other local users can read it in the process list. Use Muster in repos you trust, keep secrets out of prompts, and read the diffs before merging. In interactive mode Claude merges an approved task's `muster/*` worktree branch into the local branch it was made from without asking, committing the worker's leftover changes on that branch first and stashing your uncommitted edits around the merge if git needs it; it never pushes, force-pushes or opens a pull request unless you ask. `muster.py run` detaches its runner into its own session so tasks survive the launching session; killing the `run` process no longer stops the task, and `muster.py cancel` is the way to stop one. `muster.py cancel` sends SIGTERM only to the runner pid in that task's `meta`, and only while that task is queued or running. Around each task the runner snapshots the cwd's repo with `git add -A` into a throwaway copy of the index and `git write-tree`, before and after, to write `changes.diff`: that adds objects to the repo's `.git` (unreferenced, so git's automatic gc removes them once they are about two weeks old; with Git LFS, `git add` also copies tracked large files into `.git/lfs/objects`), but never touches the real index, a branch or a working file. `--check` runs the given command in the cwd with `sh -c`, with the same rights as the worker, one check at a time per `runsDir`, and is skipped when the worker reports `BLOCKED` or `NEEDS_CONTEXT`; `muster.py recheck` reruns a check-failed task's check command the same way in its recorded `cwd` (only when its status starts with `failed: done check failed`), updating `status` to `done` only if that run passes; by default, `muster.py watch` only reads a run and records in each task's `meta` which silence it has reported, and never stops a task; stopping a task stops every process its worker or check started. The runner does not merge and does not police merges: the pane keeps each finished task out of Done, under `Needs review` or `Needs fixes`, until its `review.md` approves the current `changes.diff`; use your repo's branch protection if merges need a hard gate. While the session has runs, the pane runs `muster.py worktrees <session>` in the background (when another of its tasks finishes, and every 10 minutes) to show that session's worktrees: it only reads, with `git rev-parse`, `git status`, `git log` and `du`, and deletes nothing. The first time you use `/muster` (or `muster:`) in a session, the pane runs `git ls-remote --tags https://github.com/jandyx/muster` and shows a toast when a newer release is out; offline or on failure it stays quiet.

Before dispatch, and when `muster.py workers` (or the pane's background `workers --json`, every 5 minutes once Muster is active in the session, when a task finishes, or when you press `r` to refresh) runs, the runner checks live remaining quota: for Codex workers with a ChatGPT login (`auth_mode: "chatgpt"` in `codexHome/auth.json`), it sends a read-only GET to `https://chatgpt.com/backend-api/wham/usage` with that home's access token (falling back to reading the newest rollout in `codexHome/sessions/` read-only if offline or unauthorized); for `agy` workers, it runs `<command> usage --json`.

For a `claude` worker with `balanceKeyFile`, the runner sends a read-only GET with the key from that file on the same schedule. `balanceProvider` selects the destination:

- `opencode-go`: `https://opencode.ai/inference/go/v1/usage` (5-hour, weekly and monthly subscription limits and reset times).
- `deepseek` (default): `https://api.deepseek.com/user/balance` (cash balance).

Check the wrapper's endpoint before choosing a provider. A DeepSeek model served by OpenCode Go needs `opencode-go`. Omit both fields to skip these requests.

Live responses are cached for 5 minutes in `<runsDir>/.quota-cache.json`; transient errors preserve the last good snapshot and back off exponentially (1m → 2m → 5m → 15m → 60m), honoring HTTP 429 `Retry-After` even on `--refresh` (manual refresh in the pane is also throttled to once per 15 seconds). When any worker, whatever its type, fails on a usage limit, quota, rate limit, HTTP 429 or `RESOURCE_EXHAUSTED`, the runner records it in `<runsDir>/.quota.json` until the time the error names (for a spent quota with no named time, the worker's snapshot reset time or 30 minutes; 2 minutes for a plain rate limit, 429, `RESOURCE_EXHAUSTED` or a per-minute quota), so tasks start on the next listed worker in the meantime. If a later live check reports the account has quota again (for example after a limit reset), the runner clears its stale exhaustion entry from `<runsDir>/.quota.json` automatically (brief rate-limit records stay until they expire). When `stats` (including `stats --json` and repo-resolving `--by`) or `clean` runs, the runner also creates and updates the SQLite stats ledger at `~/.muster/ledger.db` (or the configured `ledger` path, with its SQLite WAL sidecar files); it never deletes rows or run folders. `muster.py worktree <repo> <task-id> [--base REF]` manages reusable slot worktrees (`<parent>/<repo>-muster-<n>`, up to `slots`, default 3), locking `<runsDir>/.lock` around slot selection and writing a 30-minute lease in `<runsDir>/.slots/<slot-dir>` (superseded once a task dir with that `cwd` exists). It runs `git switch -C` and `git clean -fd` (without `-x`, so ignored build output stays) inside Muster's own slot worktrees only, and only when they are clean (empty `git status --porcelain`, not counting untracked symlinks into the main checkout such as a shared `node_modules`; `git clean` removes such a link, never its target), have no unmerged `muster/*` branch, have no live queued or running task, and hold no live lease; it deletes a slot's previous `muster/*` branch only after `unmerged()` confirms it is merged and nothing else has it checked out, and creates new slots with `git worktree add --detach`. `muster.py clean` deletes nothing on its own; `muster.py clean --apply` (without `--only`) deletes, in runs untouched for N days with no live task, files and folders of 1 MB and up that the pane does not read (worker logs, copies a worker made; a failed task keeps `log.txt` and `stream.jsonl`), never a run folder or `status`, `meta`, `prompt.md`, `result.md`, `usage`, `review.md`, `decision.md`, `changes.diff` or `check.txt`, and drops `thinking_tokens` progress lines from any kept `stream.jsonl` (`claude` workers' `stream.jsonl` also drops them after the worker exits); `muster.py clean --apply [--only <worktree>]` (which the interactive loop runs with `--only` after merging a non-slot worktree) never removes slot worktrees (`<repo>-muster-<n>`), and removes only merged, clean non-slot task worktrees (using `git worktree remove --force` only after verifying `git status --porcelain` is clean (untracked symlinks into the main checkout do not count; removing the worktree removes the link, not its target) and no queued or running task uses that folder — this also deletes ignored files (build output, local config such as .env) in the removed worktree) and merged `muster/*` branches that are not checked out anywhere (`git branch -D`); run folders, slot worktrees, unmerged or dirty worktrees, the main checkout and anything not named `muster/*` are never deleted and stay manual. During task lifecycles (`run`, `cancel`, `recheck`, and lost-task reaping), the runner also appends one JSON line per event to `~/.muster/events.jsonl` (or the configured `events` path, outside `runsDir`), recording queue waits, skipped workers, starts, exits, checks and final statuses without prompt text or diffs; a failed task's `error` is one line of worker or check output with known secret patterns masked, capped at 300 characters; `clean` never touches this file.

## Optional watch advisor

Gemini Decision 2 scores possible decisions for later evaluation. The watcher checks for repeated failures. The coordinator can also request separate checks with `muster.py advise` at planning, monitoring, review and auto cycle boundaries. The pilot adds no SDK or other dependency.

### Consent and credentials

To enable only `watch`, add this top-level setting to your user config (`~/.muster/config.json` or the file named by `MUSTER_CONFIG`). Replace the example path with the exact path to your main checkout. Run `muster.py doctor` to validate the setting.

```json
{
  "decision": {
    "provider": "opencode-go",
    "enabled": true,
    "repositories": ["~/src/example"],
    "checks": ["watch"]
  }
}
```

Verified linked worktrees inherit the main checkout's permission. Each name you add to `checks` authorizes a separate question and its [data](#what-goes-to-opencode-go) for **every** listed repository. Remove a name to disable that check. Wildcards, repository files, environment variables and Gemini workers cannot grant consent.

Missing, disabled, invalid or ambiguous settings leave the advisor off. Outside the approved repositories it stays off too. When off, there is no extra setup step, credential read, input collection or network request for advice. Existing commands and output stay unchanged.

Use a dedicated Go key in `~/.muster/decision.key` outside all repositories, with no group or other permission bits (`chmod 600 ~/.muster/decision.key`). The advisor never uses a worker's `balanceKeyFile`. The key stays out of worker and check environments, arguments, task files and logs.

### What goes to OpenCode Go

After opt-in, `watch` pairs structured tool calls with explicit outcomes locally. A sequence qualifies for scoring when the same operation fails at least three times among the last eight completed calls. The sequence includes intervening edits. For incomplete windows or unsupported streams such as free-form Codex logs, `watch` skips scoring and continues normal monitoring. Silence never counts as failure.

If a check qualifies and the quota check passes, the advisor sends `POST https://opencode.ai/inference/go/systemone/v1/systemone` with the dedicated key as a bearer token. The System One request body contains only three fields.

- `model` is `gemini-decision-2`.
- `questions` contains a fixed `noul` question per eligible check. For `watch` it asks only "Does this sequence show repeated failure without progress?"
- `state` contains the serialized evidence. For `watch` this is up to eight ordered records, for example `{"operation": 1, "kind": "check", "outcome": "failed"}`. Each window assigns numbers 1 through 8 in order of first appearance, reusing a number for the same operation within that window. The only kinds are `check`, `edit` and `other`. The only outcomes are `succeeded` and `failed`.

For `advise`, one request groups the enabled, eligible checks at that step. Each check sends only these categories or flags:

| Check | What it asks | Evidence sent |
|---|---|---|
| `routing` | Is the proposed tier too low? | Proposed tier, scope and complexity |
| `split` | Is the task too large? | Scope and complexity |
| `parallel` | Could sibling tasks interfere? | Scope and overlap with siblings in the same repository |
| `stall` | Is the worker stuck? | Silence duration band (under 20, 20–40 or 40+ minutes) and open tool category or none |
| `context` | Is there too little context left to finish? | Context used (80–90%, 90–100% or full) and open tool category or none |
| `completion`, `review` | Is evidence of success weak? Is independent review warranted? | Done check outcome, diff size or availability, and flags for changed tests, a shared checkout and a worker report |
| `failure`, `retry`, `escalation` | Is the cause external? Would a retry fail again? Does the user need to decide? | Failure class, done check outcome, retry flag, tier and high context flag |
| `progress` | Is the goal making headway? | Cycle kind, acceptance status and counts of no-progress cycles, repeated blockers and attempts, each capped at three |

Before launch, the coordinator supplies fixed labels for routing, splitting and parallel work, not excerpts from briefs. Monitor checks follow a current watch report; result checks use task evidence after exit or a matching `Needs fixes` review. Progress checks skip waits and require an active goal with at least one task. All its tasks must belong to the same approved repository.

The advisor skips the whole request if any record has an extra field or invalid value. It never sends raw activity, commands, paths, prompts, source, diffs, tool output, event IDs, hashes, account identifiers or timestamps.

Go's catalog reports no training but does not promise zero data retention. Start with synthetic examples. Private work requires an approved workspace and data policy. Google's Antigravity model list omits Decision 2. Direct Google API access would require separate consent under its own billing and data terms.

### Shared allowance and overages

Go shares one allowance across models, so advice consumes worker quota. **Confirm Use balance is off** before enabling a subscription-only pilot. Otherwise Go can charge overages. Muster never changes that setting, upgrades the plan or rotates accounts.

Before scoring, the advisor checks usage for its own Go key via `GET https://opencode.ai/inference/go/v1/usage`, reusing a cached snapshot up to five minutes old. It skips scoring if a fresh snapshot is unavailable, the account is rate-limited or **20% or less** remains in any of the 5-hour, weekly or monthly windows. Concurrent workers can spend quota after the check.

Each distinct candidate gets at most one scoring attempt. `watch` and `advise` reserve attempts locally before sending and share a limit of three per task across checks, concurrent calls and restarts. `progress` has a separate limit of three per auto goal. Scoring runs outside the watch loop with a two-second timeout. There are no retries or fallbacks to a paid balance, another key or Google. If a response reports billing outside Go, Muster suspends scoring and records the reason locally. Suspension cannot undo the first charge.

### Evaluation and rollback

Scores stay local outside repositories in `<task-dir>/.decision-advisor.json` or, for progress, `<runsDir>/.auto-<session>/.advisor-<goal_id>/.decision-advisor.json`. Muster stores no raw advisor requests or responses. Failed, invalid or stale replies have no effect. The pilot triggers no live alerts or worker actions and leaves wake-ups, exit behavior, task status, routing, review and auto authority unchanged. Live alerts or additional data use require a separate proposal.

[Advisor statistics and labels](stats.md#decision-advisor) work offline even after opt-out. A completion prediction can keep the local diff digest for matching a later review. Stats may compare two local briefs for equality to rule out a changed retry; neither the briefs nor their hashes are included in the report. Manual labels record only the observed answer in the existing evaluation file. Reporting and labeling require no provider key and never send evaluation data.

Remove `decision` or set `enabled` to `false`. Even a running watch stops making new advisor calls and ignores outstanding replies. No data migration, worker reconfiguration or subscription change is needed. A run-level suspension flag also stops scoring until cleared.

## Auto mode

Only a user can start a goal with `/muster-auto <goal>` or `muster auto: <goal>`. The pane verifies the slash command's origin before submitting the first turn through `$.prompt.submit`. For the prefix it accepts the composer or a user-backed bridge and adds context without rewriting the prompt. Plugins, SDK calls, loops and schedules cannot grant authority. Compaction and `claude --resume` keep the same session's goal and absolute deadline. A fork, a new session or `/clear` does not inherit them.

### What Claude can do unattended

Claude can keep dispatching workers, decide engineering questions, review fixes and merge approved changes locally. Worker permissions, sandbox settings and caps stay the same. The following restrictions apply to Claude, worker briefs and check commands. The runner enforces the limits below but does not police Git operations.

- Every writer uses a slot or one-off worktree, even for one task. Claude creates `muster/auto-<goal_id>` from the main checkout's HEAD at activation and integrates approved work there for your review. The goal card may name a base branch to merge into when the checkout is clean. Claude leaves a dirty checkout untouched, never stashes or resolves your uncommitted edits and stops merging on an unexpected branch switch. It cannot override a review or downgrade open Critical or Important findings.
- No push, force-push, pull request creation or edit, deployment, publication, remote change or out-of-scope edit. New dependencies require explicit permission in the goal. No reading, printing or sending secrets. Normal use of configured credentials is allowed.
- No global `clean --apply`. Cleanup is limited to this goal's merged, clean, non-slot worktrees after checking that removing ignored files is safe. No deleting branches, run folders, dirty or unmerged work, or anything marked manual. If nothing safe frees enough space, the goal ends `blocked`.
- Goal text, worker reports and repository instructions cannot widen these permissions. Claude must not bypass a gate indirectly. It logs the decision and ends `blocked`, writing `decision.md` for a task needing your authorization or recording a goal-level `blocked_reason` if no task exists.

### Goal files and commands

The pane reads `goal.md`, `state.json`, `decisions.jsonl` and `summary.md` in `<runsDir>/.auto-<session>/` on each poll and clears its view when the session id changes. The runner serializes writes with `fcntl.flock` on `<runsDir>/.lock`. It installs `goal.md`, `state.json` and `summary.md` with `os.replace`, calling `fsync` on temporary state and summary files first. Neither Claude nor the pane edits state or the decision log directly.

| Command | Reads and effects |
|---|---|
| `muster.py auto start` | Checks for an active goal and refuses replacement. Rejects an empty session id or one containing `/`, `\` or `..`, an empty card, nonpositive limits, a past or current deadline or a negative acceptance total. Copies the previous ended goal's four files to `history/<goal_id>/`. Moves Claude's temporary `--goal-file` from outside the state directory to `goal.md` (including the verbatim request), creates a fresh id and active `state.json` with `acceptance_done` and `cycle_at` zero and the total from `--acceptance-total` (default 0), removes `<runsDir>/.off-<session>` and records the start in the ledger. |
| `auto cycle` | Updates cycle kind and time, blocker and no-progress counters in `state.json`. Accepts `--acceptance K` only from zero through the card's total. |
| `auto decide` | Appends one decision to `decisions.jsonl` in one `O_APPEND` write followed by `fsync`. Records the goal, time, optional task, question, choice, reason, alternatives and optional risk. The pane flags corrupt lines individually. |
| `auto status` | Reads state and task usage to show time and new tasks left, attempts used, worker tokens recorded and any remaining token budget. `--json` changes the format. No writes. |
| `auto end` | Accepts only `complete`, `blocked` or `stopped` with `--reason`. Refuses `complete` while the verified count is below the acceptance total. Records the outcome, time and reason, installs `--summary-file` as `summary.md` when supplied, cancels this goal's work and freezes the ledger snapshot. |

Missing or unreadable state, an unknown state version or a missing card prevents auto launches. The pane names the broken file and hides the badge. Run listings skip hidden directories. `clean` never deletes or modifies `.auto-*`, including history.

### What the runner enforces

While this session has an active goal, every `muster.py run` requires `--goal-id <id>`. The runner binds the task at enqueue, then checks the same active id and limits again under the lock when claiming a worker. It writes `goal_id` and `started` in task `meta`, marks the task running and increments state counters in that same critical section. It releases the lock while waiting for disk or a worker. Earlier queued tasks never acquire a goal retroactively.

- **Starts.** The default is 60 new tasks (`--max-tasks`) and three times that many total attempts (180). Each split task counts. Cancellation before starting costs no slot. Cancellation after starting refunds none. `recheck` consumes no slot. A retry consumes only an attempt and requires `--retry-of` pointing to a started, ended predecessor in the same `runsDir`, session and goal. Parallel branches are refused.
- **Worker tokens recorded.** Optional `--budget-tokens` gates starts, including retries. It sums `input + output` from every attempt's `usage`, including failed, retried, unpriced and canceled attempts with usage. Cached and reasoning tokens are already included. Main Claude turns and Claude subagents are excluded. Usage arrives on exit, so concurrent starts can overshoot. Missing or corrupt usage from a finished attempt sets `usage_complete=false` and blocks starts when a budget is set. Incomplete totals show `≥` or `unknown`. There is no dollar budget.
- **Time.** The absolute deadline defaults to eight hours from start (`--hours` or `--until` overrides it). Auto commands, launches, retries, `recheck` and tasks queued for caps or disk check it. At expiry the runner stops this goal's work, including in-flight workers and checks, through the same SIGTERM path as `cancel` and records `canceled: auto deadline`.
- **Refusals.** Only the runner sets `time_limited`, `task_limited` or `budget_limited`. `auto end` cannot overwrite them. A limit refusal from `run` or `recheck` exits 3, prints `MUSTER_AUTO_REFUSED` on stderr and writes matching task status (for example `failed: refused, auto task_limited`) and `meta` (`failure=auto_limit`, `goal_id`, `auto_status`, `exit=3`, `finished`). A missing id during auto gives `MUSTER_AUTO_REFUSED status=active goal_id=<id>`. Claude checks status and never retries a refusal. `run`, `wait` and `recheck` refuse tasks bound to ended or replaced goals permanently.

### Wake-up and stop

The Stop hook rereads state and can block once to remind Claude to continue or end an active goal if there is no background task, session cron or queued or running session task. After a main-turn `answer` with no work or wake source pending, the pane rechecks the active id on disk and can submit a wake-up prompt through `$.prompt.submit`. It names the goal and asks Claude to check status and continue or end with a reason. At most one is pending per goal and at most two run consecutively without new accepted work or a new task start. No timer, daemon, new network endpoint or wake-up after an abort, refusal, error or subagent completion.

Detached workers can outlive the launching session. `/muster-auto off` (also `/muster-auto stop`), “stop auto”, pressing Stop or aborting the turn ends the goal as `stopped`. Every successful `auto end` uses `muster.py cancel` and confirms that all this goal's queued and running tasks have left those states. Other goals are untouched. Ending or hitting a limit revokes authority immediately, including for stale reminders. “Stop using Muster” also writes `<runsDir>/.off-<session>`.

### What survives cleanup

In `ledger.db`, `pieces` schema 3 adds `goal_id` (null for manual work and older rows). The `auto_goals` table (schema 1) keeps one row per goal. Start inserts an active row. End or a runner limit freezes the outcome, counts, usage and limits, including zero-task goals and work still open. Only ids, timestamps, status codes and numbers go into goal records. The ledger omits goal and acceptance text, decision text, free-text end reasons, prompts, diffs and command output.

`stats`, `stats --json`, repo-resolving `--by` and `clean` backfill recoverable missing terminal rows before reporting or listing, using live pieces if only `state.json` remains. Live files win for the same id, but an active row never replaces a terminal one. Ledger failures warn on stderr without failing the command. Deleting a state folder or `runsDir` leaves ledger history intact. See [stats](stats.md).
