# How the tiers perform

What `muster.py stats` and `/muster-stats` report, and what each column means. Back to the [README](../README.md).

`python3 <plugin>/skills/muster/muster.py stats [--days N] [--since D] [--until D] [--by FIELDS]` reports on run history, including settled work, legacy counts and [auto goals](#auto-goals) saved in a SQLite ledger at `~/.muster/ledger.db` (override with the `ledger` config key) so stats outlive deleted runs. `stats --json`, `stats --by` with `repo`, and `clean` (before listing runs to remove) write settled work to the ledger. Deleting the ledger file forgets runs whose folders were already deleted. Retries linked with `--retry-of` or named `x`, `x-r2` belong to one piece of work. Piece outcomes ignore canceled attempts and attempts that never started.

`stats --json` writes the data for `/muster-stats` to standard output. The heatmap covers the history loaded with `--days`, `--since` and `--until`. The pane's date range selects which metrics and table rows to show.

Use `--by repo,type` to compare worker types within each repository. Choose a comma-separated list from `repo`, `type`, `tier`, `worker` and `model`. These fields appear first, in the order given, and come from the first counted attempt. The default is `tier,worker,model`.

`--since` and `--until` filter by the first counted attempt's start time. Both take `YYYY-MM-DD` or a quoted `"YYYY-MM-DD HH:MM"`. `--since` includes its boundary. A date-only `--until` includes the whole day. An `--until` with a time keeps only work started before that time. Work without a recorded start time is excluded from a date window. Combine either bound with `--days N` to limit run folders by the date in their names.

`repo` uses the main checkout's directory name. New runs record its path in `main_repo` when Git can resolve it. For older runs, Muster finds the main checkout from Git's common directory at the recorded `repo` (or `cwd`). For a deleted worktree named `<repo>-<suffix>`, it uses the longest matching repo name resolved in the same report. With no match it keeps the directory name, and with no recorded path it shows `-`.

The newest counted attempt determines the outcome. If it is `done` and its metadata has no `changes` key, the work predates recorded reviews. The footer counts these exclusions. Every group with settled or open work gets a tab-separated row.

| Column | Means |
|---|---|
| Selected `--by` fields | where the work started, with `-` for missing values. `type` uses the recorded worker type or the worker's configured type |
| `settled` | accepted work plus work whose newest counted attempt failed |
| `accepted` | settled work whose current diff has an `Approved` or `User override` verdict, or a `Needs fixes` verdict on an empty diff, and whose status is `done` |
| `open` | running work, completed work awaiting a current review or a requested fix, or work waiting for a rerun after a provider, infra or interruption failure |
| `first_pass` | share of accepted work that needed no rework, including fixes by Claude, and had no `Fixed in:` line, or `-` |
| `attempts_per_work` | mean attempts per settled piece, excluding provider and infra failures and interruptions |
| `blocked` | settled pieces with at least one attempt marked blocked after the worker reported `BLOCKED` or `NEEDS_CONTEXT` |
| `check_failed` | settled pieces with at least one failed done check |
| `needs_fixes` | settled pieces where an attempt's last verdict was `Needs fixes` on a non-empty diff, or the newest attempt's review has a `Fixed in:` line |
| `claude_fixed` | settled pieces with a `Fixed by: Claude: <what changed>` line in any counted attempt's review. Claude records this when it patches the worker's diff before approval |
| `outside_failures` | number of provider failures, infra failures and interruptions, counting each attempt across both settled and open work |
| `median_minutes` | median minutes per settled piece, summing recorded attempt durations for each piece |
| `tokens_per_accepted` | input plus output tokens across settled work, divided by the accepted count |
| `usd_per_accepted` | recorded cost across settled work divided by the accepted count, with `≥` when only some attempts have a price and `-` when none do |
| `billing` | `metered`, `subscription` or `mixed` across settled attempts, or `-` when unknown |

A settled piece can count in more than one failure column, even if a later attempt was accepted. A row with only open work shows `-` for all rates, costs, timing and billing. Work whose newest attempt failed for a provider, infra or interruption reason is open: it waits for its rerun. Work accepted after an escalation stays in its starting row, so `first_pass` shows how often the starting tier was enough. A failed attempt on settled work contributes its cost, including provider and infra failures and interruptions. Subscription dollars express the API-equivalent cost. With fewer than 30 settled pieces, only large differences are meaningful.

## Auto goals

When the window includes auto goals, `muster.py stats` appends an **Auto** summary without tabs so scripts can still read the tab-separated table. The same metrics appear in **Overview** in `/muster-stats`. Auto v1 keeps the four existing tabs. The fifth **Auto** tab (key `5`), `stats --auto` for per-goal TSV and `--by mode` for auto versus manual work are planned for v1.1.

| Metric | What counts |
|---|---|
| Goals started | Active and ended goals, including goals that already met every acceptance item and needed zero tasks |
| Goal success rate | `complete / ended`. Outcomes count `complete`, `stopped`, `blocked`, `time_limited`, `task_limited` and `budget_limited` separately. A stopped goal stays in the denominator |
| Wall duration | Total and median of `ended - started` across ended goals. Parallel workers share the same clock |
| New tasks and retries | Starts without and with `--retry-of`, respectively. Together they make up attempts. Cancellation after a start still consumes the slot but contributes no task outcome |
| Task success rate | `accepted / settled`. Completed means accepted. Open work counts separately, including work awaiting a rerun after an outside failure |
| First pass | `first_pass / accepted`, using the same review and rework rules as the table above |
| Decisions | Logged decisions, excluding mechanical retries |
| Worker tokens recorded and cost | Input plus output and cost from all recorded attempts for the goal, including retries, failures, open work and canceled attempts with usage. Excludes the main Claude Code turns and Claude subagents. Incomplete usage shows `≥` or `unknown`. Partial pricing shows `≥` and absent pricing shows `-` |

Active goals accrue `now - started` but stay out of ended aggregates and the goal success rate. Muster never infers an outcome from a missing end record. Rates with a zero denominator show `-`. Task-level `blocked`, `check_failed`, `median_minutes`, `outside_failures` and tokens and cost per accepted piece keep the definitions above.

**Which goal gets the work?** The runner binds `goal_id` at enqueue and checks it again when claiming a worker slot. Work queued before activation stays outside the goal. A later goal never inherits earlier tasks. Stats joins the full retry chain first. The first valid attempt determines which goal gets the piece, the newest counted attempt determines its outcome, and each attempt charges usage to its own goal.

`--days`, `--since` and `--until` select goals by **start time** with the same inclusive and exclusive boundaries as pieces. A goal running from 23:00 to 06:00 contributes its whole snapshot to the first day, including work after midnight. `--by` groups pieces only.

### What the ledger keeps

The `pieces` record schema moves from 2 to 3, adding `goal_id` (null for manual work and older rows). `auto_goals` (schema 1) holds one row per goal. `auto start` records an active row. `auto end` or a runner limit freezes counts, usage, cost, usage completeness and limits, including the open count at that moment. Finishing that work by hand later leaves the snapshot unchanged. Stats derives rates and durations at query time.

`stats`, `stats --json`, `--by` with `repo` and `clean` backfill recoverable missing terminal rows before reporting or listing. With only `state.json` left for a goal, Muster reconstructs its missing snapshot from live pieces. Live state wins for the same id, except an active row can never replace a terminal one. Ledger errors print a warning and the command continues. Saved history survives deletion of the runs or state directory.

Goal rows contain only ids, timestamps, status codes and numbers. Goal text, acceptance items, decisions, free-text end reasons, prompts, diffs and command output stay out of the ledger. Read the goal and its decisions in `<runsDir>/.auto-<session>/`.

## Decision Advisor

When there is evidence in the selected period, `stats` and the Overview in
`/muster-stats` report overall and per-check results. A trial is **one
question**, not a network request, worker or goal. Three questions answered
together count as three trials. Dates use the local evaluation time, not task
start or review time. All time, Last 7 days and Last 30 days use the same
rules. Stats reads the task and goal evaluation files, including earlier auto
goals, without contacting a provider. Deleting these files removes the
corresponding history. It is not copied into the ledger.

| Metric | Definition |
|---|---|
| Valid scores | Finite probabilities from 0 to 1. Unavailable includes skipped, invalid and discarded results. Known pending requests left behind for over one minute count as invalid until a result appears. |
| Decisive / coverage | At most 0.30 predicts no; at least 0.70 predicts yes. Coverage is decisive divided by valid. Intermediate scores are uncertain, not errors. |
| Pending verification | Decisive but no comparable outcome or human answer yet. |
| Verified / accuracy | Only decisive predictions with an observed yes or no count. Accuracy is correct divided by verified. Auto and manual counts show the source of those answers. |
| False positive rate (FPR) | Predicted yes among verified no outcomes. |
| False negative rate (FNR) | Predicted no among verified yes outcomes. |

A dash means there is no denominator. Small or selectively verified samples
are not representative. These thresholds are for evaluation, not dispatch.
Watch sees only windows that passed its local filter; the rates do not measure
loops missed by that filter.

### Completion replay

**Keep `completion` in evaluation mode.** In a historical replay, ranking by
changed file count, then by lines added and removed, caught more work that
needed fixes than ranking by the current score at the same review budget.
The question asks whether the evidence is sufficient; a later request for
fixes is only a proxy for that. Neither ranking replaces review.

- **Check the task's intent first.** A read-only investigation can deliver
  a complete report without edits or a done check. Treating an empty diff as
  suspicious produced many false alarms. An empty diff alone does not prove
  the task was read-only either.
- **Keep the baseline simple.** Even after excluding empty diffs, change
  size and worker duration ranked rework risk better than the score. The
  current input groups many different changes into the same few categories:
  a passing check and a large diff can describe both clean work and work
  that needs fixes. Changing the score threshold cannot separate identical inputs.
- **Measure the extra value of advice.** Compare local rules, scores alone
  and rules plus scores on later tasks. At a fixed review budget, count
  rework caught, false alarms and missed cases, including those left
  uncertain. Do not adopt a universal file-count cutoff from one replay.

The replay scored a grid of synthetic input combinations in a batch and
matched historical tasks to those scores locally. It used only evidence
available before review for ranking, kept runs and retry chains together
across the time split, and used matching reviews and linked fixes for
outcomes. It did not run independent live inference for every task. The
conclusion applies to completion risk, not the other advisor checks.

### What can be checked automatically

- **Completion:** a later review of the diff recorded at scoring time says
  `Needs fixes` (yes, insufficient evidence) or `Approved` without a recorded
  fix (no). A user override, missing digest or stale review is not proof. A read-only
  review finding defects in someone else's work is not a failed completion.
- **Context:** an explicit context-limit failure is yes. A finished, successful
  task with a recorded peak below the window is no. Cancellation alone does
  not answer the question.
- **Retry:** only one later, explicitly linked retry with the same worker,
  model, tier, effort, repository, working directory, base tree, session, goal, check and identical
  brief can qualify. A failed check or matching rejection is yes. A passed
  check and matching approval without fixes is no. Changing approach, a
  provider outage or a missing outcome does not settle the prediction.

These are operational proxies, not proof of causality. Stats recomputes them
from the available evidence. Other questions, including whether a different
tier would have helped or intervention was necessary, need independent review.

### Score-blind labeling

Run these commands locally, with `$MUSTER` pointing to `skills/muster/muster.py`:

```sh
python3 "$MUSTER" advise pending
python3 "$MUSTER" advise label <ref> <candidate> <check> yes
python3 "$MUSTER" stats --days 30
```

Replace the placeholders with the first three tab-separated fields from one
pending row. The last two fields are evaluation time and the exact question.
Examine the relevant evidence without looking at the score. Supply the answer
to the **question**, not whether you think the model was correct. For example,
if the question is whether an unchanged retry will fail and it succeeded,
label it `no`. If it was never tried, leave it pending. Use `yes`, `no` or
`clear` to set, correct or remove that one override. Clear restores automatic
evaluation where possible. No other scores, limits or task decisions change.
