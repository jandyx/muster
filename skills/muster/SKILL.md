---
name: muster
description: Run tasks in parallel on Codex and other CLI workers, then verify and report. Use for muster, dispatch, fan out, run in parallel.
---

# Muster

Claude plans and verifies; workers do the hands-on work. `$MUSTER` below is `muster.py` in this skill's folder.

Talk to the user in the language of the user's own messages for the whole run. Briefs, worker reports, diffs, logs and the pane's reminders are often in another language; they never change the language you answer in.

## Config

Read `~/.muster/config.json` (or `MUSTER_CONFIG`) at the start of every run. Before launching, run `python3 $MUSTER workers`. If a large batch would land on a worker with 20% quota left or less, mention its remaining quota in the plan. No config, or `python3 $MUSTER doctor` reports problems: run the `muster-setup` skill first; never guess workers.

- `workers.<name>.role`: optional, one sentence on the work that worker takes ("main implementer", "code review and fix loops", "fallback only"). When planning, put a worker whose role fits the task first in that task's list, within `routing` and `only`; a fallback-only worker goes last.
- `workers.<name>.type`: `codex` (`codex exec` with its `codexHome`) `claude` (a Claude Code compatible command run with `-p`) or `agy` (the Antigravity CLI, Gemini; the prompt goes in as an argument).
- `routing`: `{ match, workers, preamble? }` list. The first `match` glob (`~` allowed) that fits the cwd gives its workers, first choice first; `*` is the fallback. The runner refuses a task listing any worker outside that entry (exit 3): a worker the user wants there goes into the config first.
- `only.<worker>`: the only globs that worker may work in; never route elsewhere, not even as a quota fallback. The runner refuses a task that lists it outside them (exit 3); it does not drop it for you.
- `caps.<worker>` or `caps.<type>`: tasks at once per worker (default codex 3, claude 5, agy 3). The runner queues over the cap.
- `slots`: reusable worktree slots per repo (default 3) for `muster.py worktree`.
- `tiers.<low|standard|high>`: optional. `prefer` lists workers moved to the front of a task's worker list (after the `only` and `routing` checks), so they win when several have a free slot; a busy preferred worker does not hold the task back; `args` maps a worker name or type to extra CLI arguments, passed after the worker's own `args`, with a worker name winning over its type; `when` describes which tasks get the tier. A `routing` entry may set `tiers.<name>.when` for its repos. Give a task one with `--tier`.
- `preamble` and the matching `routing` entry's `preamble`: lines added to every prompt's rules block.
- The user's explicit choice always wins over the config.

Pass each task the whole worker list for its cwd (`run codex-a,codex-b …`), minus workers marked `OUT` or ruled out by the user, and launch every task at once: the runner starts each on the first listed worker with quota and a free slot. A task failed on quota or rate limit (`last_error` says so): rerun it without that worker.

Metered workers on a peak-priced model (`prices.json`; DeepSeek costs double weekdays 01:00–04:00 and 06:00–10:00 UTC): if a large, non-urgent batch would run at peak, say so in the plan and offer to run it later.

## Staying on

Once the user has asked for muster in this conversation, keep routing implementation work through it for the rest of the conversation without being asked again: a change across files, several independent changes, a review, a fix loop. Questions, and edits of a few lines in one file, you still handle yourself. When the user says to stop using muster, or to do the work yourself, run `touch "<runsDir>/.off-$CLAUDE_CODE_SESSION_ID"` (runsDir expanded) so the reminder after a compaction stays off; when they ask for muster again, `rm -f` that file.

## Loop

1. **Plan.** Split the request into independent tasks, each with a goal, scope and done check. Aim for the widest safe fan-out without being asked: everything in the request, and the follow-ups you can already name, that does not wait on another task's result goes out in this batch (separate modules, tests, docs, an investigation, an independent review); chain the rest with `--after` instead of holding it back. While workers run, do the parts only you can do (design, review of finished tasks), not their work. Show a table (id, worker, cwd, tier, goal) and start without waiting unless the request is ambiguous; the `tier` column appears when the config has `tiers`. Size each task so one run can finish it; work that needs design judgment gets the design written into the brief, or stays with Claude.
   With `tiers` in the config, give each task a tier. A tier's `when` replaces its default below: the matching `routing` entry's first, else the one in `tiers`.
   - `low`: at most about 2 files and 100 changed lines, an unambiguous brief, a runnable `--check`, and nothing touching secrets, authentication, payments or private data.
   - `standard`: the default, and the choice when unsure. A task without a runnable check starts here or higher.
   - `high`: cross-module work, 3 or more files with non-trivial logic, concurrency, security, data migrations, or independent review of risky code.
   The file and line numbers are starting points, not measured limits.
2. **Isolate.** Parallel writers to one repo each get a reusable worktree slot: `python3 $MUSTER worktree <repo> <task-id>` (pass `--base <ref>` to branch from a ref other than the main checkout's HEAD); it prints the slot path (`../<repo>-muster-<n>`) on a fresh `muster/<task-id>` branch while keeping ignored build output. On exit 4 (no free slot), fall back to `git -C <repo> worktree add ../<repo>-<task-id> -b muster/<task-id>`. Fix rounds (`-r2`) keep running in the task's own worktree. One writer, or read-only tasks, may share the repo.
3. **Prepare.** Task dir: `<runsDir>/<YYYYMMDD-HHMM>-<slug>/<task-id>/` (`runsDir` default `~/.muster/runs`). Make a new run folder for each dispatch; never put a task in a run folder another session made, even one on the same topic: the pane and its reminders follow each task's own session, and a shared folder mixes two sessions' work. `<task-id>` is a kebab-case slug (`^[a-z][a-z0-9]*(-[a-z0-9]+)*$`, max 63 chars) from the title's English core, e.g. `fix-pr-association-wait`; a retry appends `-r2`, `-r3`. It labels the task in the pane, names it in `--after` and ends its `muster/<task-id>` branch, so keep it stable.
   Write `prompt.md`. Workers start cold and run once, so it is a full brief:
   - **Goal and why**: the outcome and where it fits in the larger change.
   - **Decisions made**: settle approach, names and data shapes now; a worker left to choose often picks what you would reject.
   - **Where to look**: cwd, files expected to change, interfaces to call, one existing file that shows the pattern to follow.
   - **Not this task**: what sibling tasks own and what to leave alone.
   - **Done check**: a command you write that proves the outcome. Prefer end to end (the real program driven as a user would: CLI, API, browser, simulator); for a migration or refactor, compare old and new outputs on the same inputs; for an invariant such as encode-then-decode, a property test. Use the repo's verify skill or script if it has one. Confirm it can run in this cwd before launch.

   First line: `# <short task title>` in the user's language, at most 60 characters (the pane's task name). Then:

   ```
   Rules for this task:
   - Do not commit, push, rebase, or open a pull request unless this task says so.
   - Never write CI skip markers ([skip ci], [ci skip], [no ci], [skip actions], [actions skip], skip-checks: true) in a commit message unless this task says the commit is meant to skip CI.
   - No new dependencies unless this task says so.
   - Before the first planned step and when each one finishes, print a line of its own: `Progress: <steps done>/<steps planned> <the step starting now, a few words in the language of this task's title>`, e.g. `Progress: 2/5 run the parser tests`.
   - Change only what this task needs, plus files the change strictly requires (callers, tests, types); list each extra file with its reason. Never edit what "Not this task" lists. Report BLOCKED instead of guessing when the task needs a design choice it does not settle, or more than a few files beyond the expected ones.
   - Follow the codebase's patterns and reuse its helpers. No refactors, renames or cleanups outside the task; no options, abstractions or fallbacks "for later".
   - Read large files and logs in slices: search first, then read the matching range; never print a whole log, lockfile or generated file into your context.
   - Tests check real behavior, not mocks, and fail if the change is reverted. Never weaken, skip or delete a test to make it pass. A flaky test is not fixed by rerunning, sleeps or retries: find the cause, or leave it failing and say why.
   - Before reporting, read your whole diff once for missing or unasked-for work, debug leftovers, duplicated logic and swallowed errors; fix them.
   - Run the done check yourself and report its real output. If it fails, say so.
   - You run once: finish the task or state what is left. Saying the task is too hard or under-specified is fine; handing in work you are unsure of without saying so is not.
   - End with a report whose first line is exactly one of `Status: DONE`, `Status: DONE_WITH_CONCERNS`, `Status: BLOCKED`, `Status: NEEDS_CONTEXT`, then the files changed (extra files with their reason), the done check's real output tail, and concerns or what is left.
   ```

   Then the config's `preamble` lines, the matching `routing` entry's, and any repo rule from the user's own instructions for this cwd (workers do not see Claude's CLAUDE.md or memory).
4. **Launch.** Each task in its own Bash call with `run_in_background: true`, all in one message, dependent ones too. The background `run` call only waits for the detached runner (killing it does not stop the task; use `cancel` to stop one); never detach `run` (`nohup`, `&`, `setsid`, `disown`), or its end reaches nobody.
   `python3 $MUSTER run <worker[,worker…]> <task-dir> <cwd> [--after A,B] [--priority N] [--check "<done check>"] [--retry-of <task-dir>] [--tier <name>]`
   - `--tier <name>`: the task's tier from step 1. Omit it when the config has no `tiers`; without it the worker command is unchanged.
   - `--retry-of <task-dir>`: give it on every rerun of earlier work, whatever its id or run: the task dir of the attempt it replaces. Progress counts both as one piece of work and the newest attempt decides.
   - `--after A,B`: wait until sibling tasks A and B are `done`; if one fails or is canceled, this one is canceled (exit 5).
   - `--priority N` (default 0): on a full worker, higher starts first.
   - `--check`: give it for every done check that is a command. After the worker exits successfully, the runner runs it in the cwd (`sh -c`, one check at a time per `runsDir`), writes `check.txt` and `check=pass|fail (exit N)` to `meta`, and a failure makes the task `failed: done check failed …`; a failed worker gets `check=skipped` and no `check.txt`. A worker that exits 0 but whose report opens with `Status: BLOCKED` or `Status: NEEDS_CONTEXT` gets the same skip and ends `failed: worker reported BLOCKED` (or `NEEDS_CONTEXT`), so tasks `--after` it are canceled. That exit code is the test evidence, not the worker's report. Keep it narrow (the touched modules' tests, a typecheck), since the worker usually ran it too.
   - The runner writes `status`, `meta`, `log.txt` or `stream.jsonl`, `result.md`, `usage`, `ctx` (live context size), `check.txt`, and `changes.diff` when the cwd is in a git repo.
   - `python3 $MUSTER cancel <task-dir> "<reason>"` stops a task that is no longer needed; never write `status` by hand. Cancel first, then act, whenever a task's work moves elsewhere: you take it over yourself, the user says to stop or drop it, or a rerun or split replaces it while it still runs. Read its `status` afterwards to confirm it left `running`/`queued`, and cancel tasks that wait `--after` it too if they no longer make sense. A worker left running keeps editing the repo under you.
   - `python3 $MUSTER recheck <task-dir> [--check CMD]` reruns the done check of a check-failed task (defaulting to `check_cmd` in `meta`) and updates `status` to `done` on pass; never write `status` by hand.
5. **Wait.** Tasks notify on exit; do not poll. If asked meanwhile, read each `status`; `/muster-panel` shows live progress. After the session restarts or resumes, re-attach to each task whose `status` is `queued` or `running` with `python3 $MUSTER wait <task-dir>` in its own background Bash call, and treat `failed: lost` as an interrupted failure (rerun with `--retry-of`). After launching, also start `python3 $MUSTER watch <run-dir> [--stall-min N]` (default 10) in its own background Bash call. It exits when a running worker's log has gone silent, printing the task, its log path and last lines, or when every task has finished. On a stall, read the log tail and decide: leave it if a long command is legitimately running, otherwise `cancel` and relaunch or ask the user. It also reports a running task once when its context reaches 80% of its known window; cancel and split the task unless it is about to finish. Then start `watch` again, until it reports all tasks finished. Each silence is reported once, and `watch` itself stops nothing. The pane is the net behind it, and its notices arrive as messages: a task of this session that ended 3 minutes ago and still waits for review or a rerun, handle it as step 6 says; one silent for 20 minutes, then 40, then 80, answer each one the same way, and by the third, cancel unless you can name the command still running and why it takes that long.
6. **Verify.** The failure to avoid, seen in past runs: merging after reading only `result.md`, `git log`, `--stat` or a diff piped to `head`, on the worker's word. A worker's report is a claim. No task is merged, deployed or reported done until its whole diff is read and `review.md` records it; the pane lists a task under Done only once its review approves the current diff; until then it sits under `Needs review`, or `Needs fixes` when `review.md` says so. The `status` file still says `done`: the worker and its check succeeded, which is what `--after` waits for. Only approved tasks are merged, as **Merge** below says.
   - **The runner's evidence.** `changes.diff` is everything that changed in the repo between the worker's start and exit: its commits, edits and new files, without edits already uncommitted before it started. It cannot tell who made a change: if `meta` has `shared_with` (other tasks ran in that repo meanwhile), check each file against this task's brief before calling it extra, and never edit a repo yourself while a worker runs in it. `meta` also has `changes` (`N files +A -B`), `changes_sha256`, `branch`, `commits`, `check`, `tests_touched`, and `branch_start` if the worker switched branches. `changes_missing` names what the diff lacks (edits inside submodules). `changes` ending in `(cut)`: the diff stops at 5 MB and its last line is the command for the rest; read that too, or hand it to a reviewer. `changes=unavailable: <reason>`: diff from `base_head` yourself (`git -C <repo> diff <base_head>` plus `status` for new files), or mark the task `needs review`.
   - **Read** `result.md` (no `Status:` line: treat as `DONE_WITH_CONCERNS`), `check.txt` if there is one, then all of `changes.diff` with the Read tool (page with `offset`/`limit`), never through `head`, `tail` or `grep`.
   - **Review against `prompt.md`**, in two passes:
     - **Spec**: every requirement maps to a hunk. Flag **missing**, **extra** (not asked for) and **misread** (wrong problem or approach). What the diff cannot show goes under **Cannot verify**.
     - **Quality**: codebase patterns, no duplicated logic or swallowed errors, edge cases handled, tests that fail without the change, no file grown far past the task. Style is Minor.
     Rate each finding Critical, Important (task cannot be trusted until fixed) or Minor. A failure that some input triggers is Critical or Important only when input the product really meets (what users or the generating agent actually produce) reaches it, or it is a regression; one that only an input built to break the code reaches is Minor, a fresh reviewer's finding too. A problem in code the task did not change is Pre-existing: report it, do not send it back.
     **Fix rounds converge.** A review of a fix round checks two things: each finding it was sent to fix is fixed, and its diff breaks nothing that worked. New findings in code the fix did not touch go under `Follow-ups:` in `review.md` and do not block approval. Minor findings never get a fix round of their own, and a fix brief lists only the blocking findings, never "fix all of them".
   - **The change must not grade itself.** Read the hunks in `tests_touched` (changed tests and files the `--check` runs) first: a weakened assertion, a skipped or deleted test or a loosened check script is Critical unless the brief asked for it. Never rerun a failed check hoping for green; a flaky check is a finding.
   - **A fresh reviewer** for a diff over about 300 lines or 8 files, or when your context is long: an Agent subagent (`general-purpose`) given the paths of `prompt.md`, `result.md`, `check.txt` and `changes.diff`, told to read the whole diff, treat `result.md` and the worker's reasons as unverified claims, review against the brief rather than taste, cite `file:line`, rate each finding, list what it cannot verify, and end with `Verdict: Approved` or `Verdict: Needs fixes`. Do not tell it what you expect to find. For a fix round, also give it the findings the round was sent to fix and the fix-round rule above: it checks those and regressions, and puts new findings in code the fix did not touch under `Follow-ups:`. Confirm its Critical and Important findings in the code yourself.
   - **Claude's own subagents** suit short read-only work that needs this session's context, such as lookups and fresh review. They do not replace workers for code changes, because they get no runner evidence. Use a small model for lookups. A fresh reviewer helps because it did not see the author's reasoning, not because it is a stronger model.
   - **Record** `review.md` in the task dir:
     ```
     Reviewer: <Claude, or reviewer subagent>
     Verdict: <Approved, or Needs fixes>
     changes-sha256: <changes_sha256 from meta>
     Findings: <severity, file:line, problem; or none>
     Fixed by: <Claude: what you changed in the worker's diff; omit the line if you changed nothing>
     Cannot verify: <items; or none>
     Follow-ups: <non-blocking findings left for later work; or none>
     Summary: <one line in the user's language: what changed, why it is safe, any risk>
     ```
     The pane shows `Summary:` as the task's result.
     The `Fixed by: Claude:` line lets `stats` count work you patched before approval and exclude it from first-pass approvals.
     `Approved` needs no open Critical or Important finding outside `Follow-ups:` and every Cannot verify item settled (run it, check it, or ask the user). `Verdict: User override` only when the user explicitly said to merge without review, or with findings still open.
   - Tasks in one repo: compare the files in their `changes.diff`; an overlap is a merge conflict to plan.
   **Fix loop.** Critical or Important findings, or `failed: done check failed`: write `<task-id>-r2` (launched with `--retry-of` the task it fixes) repeating the original brief plus each blocking finding at `file:line` (or the end of `check.txt`) and what is wanted, and run it in the same worktree. Its diff holds only the fix; review it against the brief and the findings. Once approved, set the original's `review.md` to `Verdict: Approved` with `Fixed in: <task-id>-r2`, keeping its own `changes-sha256`. When you fix a failed done check yourself in the task's worktree instead of launching a `-r2` rerun, run `python3 $MUSTER recheck <task-dir>` after the fix so the status reflects it, and record `Fixed by: Claude:` in `review.md`. Tasks canceled because they ran `--after` the failed one do not restart by themselves: launch them again with `--after <task-id>-r2`. `failed: worker reported BLOCKED` or `NEEDS_CONTEXT`: `result.md` says why; answer in the follow-up, or split the task. Rounds count per piece of work, not per task id: a task that fixes what an earlier task's review found continues that count whatever its name, and is launched with `--retry-of` the task it continues so `stats` joins them. After three failed rounds (the first run and two fixes), launch no fourth: write `decision.md` with the open findings and the options (a stronger worker, Claude does it, merge now and keep them as follow-ups), recommending a merge unless a finding is Critical. If the user picks the merge, write `Verdict: User override` with the open findings under `Follow-ups:`, then merge. Tiers: a fix round that addresses specific findings keeps the task's tier. Within those three rounds, go up one tier, at most two escalations, when a task failure (`failure=task` in `meta`, or a `Needs fixes` review) shows the tier was too weak: the same finding or check failure survives a fix round, or the approach itself was wrong. `failure=blocked` keeps the tier: answer or split as above. After `failure=provider`, `infra` or `interrupted`, rerun at the same tier, on another worker after a provider failure; none of them counts as a failed round. But two of them in a row on one piece of work: stop rerunning and tell the user what the log says. An `infra` failure whose log shows the task outgrew the worker (context window or turn limit exceeded) is a task failure: split the task or raise its tier.
   **Empty diff.** The pane treats a reviewed task whose meta has `changes=0 files …` as a finished read-only review; outside a git repo (`changes=unavailable`) only `Verdict: Approved` finishes it. If the task was meant to change code, run `<task-id>-r2` instead of recording it as reviewed. For a read-only task the report is the result: confirm its Critical and Important findings in the code, then write `review.md` with meta's `changes_sha256`, the confirmed findings under `Findings`, and `Verdict: Needs fixes` if any stay open or `Verdict: Approved` if none do. Either verdict finishes the task; open findings become follow-up work.

   **Merge** each approved task that ran on its own `muster/<task-id>` worktree branch, at once, without asking: commit what the worker left uncommitted there, then merge that branch into the branch the worktree was made from (the main checkout's branch), and add `Merged: <sha>` to `review.md`. A slot worktree (`<repo>-muster-<n>`) is not removed after merging (its branch is replaced and deleted on next reuse, keeping ignored build output); only non-slot worktrees go through `python3 $MUSTER clean --apply --only <worktree>`, mentioning what it removed or kept. Do not ask the user to merge or to resolve anything, and do not leave a merge for them: you wrote the briefs and read every diff, so you hold the context. Uncommitted work in the main checkout: if it is yours, finish or commit it first; otherwise merge if git allows, or `git stash`, merge, `git stash pop`. Conflicts, from the merge or the pop: resolve them against both briefs, run the task's `--check` (or the repo's tests) on the result, and commit. Never `reset --hard`, `checkout --` or drop a stash to get past one; if a pop still conflicts, the stash stays, so say so. A task that worked on an existing branch (a rebase, a fix on a pull request branch) has nothing to merge: approving it finishes it. Merging stays local: push, force-push and pull requests only when the user asks.
   **Record before moving on.** Confirming findings in the conversation does not finish a task: until `review.md` exists the pane shows it as waiting. Write it before you report the run or start other work. When a turn ends with a finished run still waiting, the pane sends this session back once per task.
   **Hand decisions to the user in writing.** When only the user can settle something (a worker's `NEEDS_CONTEXT` or `BLOCKED` you cannot answer from the brief, three failed rounds, two outside failures in a row, a choice between approaches), write `decision.md` in that task's dir, in the user's language, and say so in one line:
     ```
     Question: <one question the user understands without reading anything else>
     Context: <2–3 lines: what the task is for, how far it got, why it stopped>
     Options:
     - <choice>: <what happens if picked>
     - <choice>: <what happens if picked>
     Recommend: <which, and why>
     ```
     No task ids or internal names without a few words saying what they are; eight lines at most. The pane shows it at the top with a button per option. A message `Muster decision for <run>/<task>, "<question>": option N, …` is the user's answer: append `Decided: <answer>` to that `decision.md`, then carry it out.
   **Learn from misses.** The same kind of miss caught twice in one project: propose one line for that project's `routing[].preamble` and add it once the user agrees. Drop preamble lines that no longer fire.
7. **Report** as below. Name what you merged (`Merged:`), what `clean --apply --only` removed or kept for each merged non-slot worktree, and what still waits on the user, such as a push. Commit outside a merge, push and open pull requests only when asked. Asked what can be cleaned up: show `python3 $MUSTER clean` (it lists candidates and slot states and deletes nothing); `python3 $MUSTER clean --apply` trims logs and work files the pane does not read from runs untouched for 14+ days, and removes only merged, clean non-slot worktrees and merged `muster/*` branches (never slot worktrees); anything else stays manual so remove only what the user picks. Never delete a run folder: a session that returns to it shows its tasks from there, and they are gone for good. Asked how tiers perform: run `python3 $MUSTER stats` (add `--days N` to bound it) and report rates and costs with the row's `settled` count. Report `open` separately and keep any `≥` on partially priced costs. Use `--by repo,type` with `--since` and `--until` to compare periods by repository and worker type. When the user asks to see stats, suggest `/muster-stats` in Claude Code. It opens on Overview. `1`–`4` select tabs, `a`/`w`/`m` select date ranges (Tab and Shift+Tab also work), ↑/↓ scroll, and Esc returns to the prompt.

## Report format

```
| id | worker | task | status | verified | tokens | cost | result |
|----|--------|------|--------|----------|--------|------|--------|
| A  | codex  | ...  | done / running / queued / failed / canceled / needs review / needs fixes | check pass · review subagent / none | in 1.5M (95% cached) · out 14k | ≈$2.91 | one line |
```

Then, in the user's language:
- **Results**: what each task produced, with paths or diff stats.
- **Usage**: from each `usage` file. Total tokens; metered money as `$` (say if at peak price), subscription work as `≈$` (API-equivalent).
- **Verification**: per task, who read the whole diff and the verdict in `review.md`, plus the commands you ran and their result; `none` when nothing was verified. "The worker says tests pass" is not verification.
- **Open / risks**: anything skipped, failed or needing a decision; for each failure, meta's `last_error` and `log_path` (on `disk full (ENOSPC)`, `result.md` ends with the rerun command).
- **Next**: concrete options (push branch X, rerun B, …).

## Notes

- Codex workers run `codex exec --dangerously-bypass-approvals-and-sandbox`; claude workers run their configured `command` and `args`, usually with permissions skipped; agy workers always run with `--dangerously-skip-permissions`. Workers can run any command: keep them in repos the user trusts, and never put secrets in prompts.
- Codex workers still load their `codexHome`'s `AGENTS.md`, config and skills; wrappers such as oh-my-codex add hooks that plain `codex exec` does not run.
