# Design: an optional worker watch advisor

## Context

Start with one question: **can we spot a worker repeating failed work before
the silence timer fires, without interrupting a healthy worker?** A busy loop
can keep writing to the log. A healthy build can be silent. Keep the existing
[watcher](../../../skills/muster/muster.py) and compare its signals with a second
opinion from Gemini Decision 2. The model is an advisor, not a worker.

## Proposed provider

Pilot **OpenCode Go** first. Its [live model catalog](https://opencode.ai/inference/go/v1/models)
lists `gemini-decision-2` as a decision model with Go allowances. Use the
[System One endpoint](https://opencode.ai/docs/console/go/#decision-models)
(`https://opencode.ai/inference/go/systemone/v1/systemone`) with a dedicated
Go key, not a chat worker. No new SDK or dependency.

The [Antigravity model list](https://antigravity.google/docs/models/) does not
list Decision 2. A direct [Google API](https://aistudio.google.com/docs/decisions-api)
integration would be a separate opt-in with its own billing and data terms,
not a way to spend `agy` quota. Defer it until there is demand.

## Opt in per repository

Proposed user config, **not a setting that works today**:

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

- Require explicit enablement, the named provider, an exact canonical main checkout
  match (including its verified worktrees), and the named check. Missing,
  invalid or ambiguous settings mean off. No wildcard or repo-supplied opt-in.
- When off, do not read a key, collect advisor inputs, make requests, add
  setup steps or change existing output. Neither a configured Gemini worker
  nor an environment variable turns this on.
- Only after opt-in, read a dedicated Go key from a user-only file outside
  the repository (`~/.muster/decision.key`). Never infer consent from a
  worker's `balanceKeyFile`. Keep the key out of worker and check
  environments, arguments, task files and logs. Removing the setting stops
  new calls, including from a running watch.
- Before setup enables a check, show what leaves the machine and whose
  allowance it uses. The Go catalog reports no training but not zero data
  retention. Start with synthetic examples; require an approved workspace
  and data policy for private work.

## Protect the worker allowance

[Go shares one allowance across models](https://opencode.ai/docs/console/go/#usage).
Estimate the advisor's share by dividing its list cost by the published
monthly limit for that model and plan. Do not mix subscription usage with
direct API charges. A request with no extra charge can still consume quota.

- **Before enabling:** confirm Go's **Use balance** is off for a
  subscription-only pilot. Otherwise the provider can charge overages.
  Muster never changes that setting, upgrades the plan or rotates accounts.
- **Before sending:** reuse the runner's Go usage parser for the advisor's
  own credential. Use a snapshot at most five minutes old. Skip scoring if
  unavailable, rate-limited, or any of the five-hour, weekly or monthly
  windows has 20% or less left. This is a reserve, not a guarantee:
  concurrent workers can consume quota after the check.
- **On exhaustion:** keep local monitoring. Never retry advice through a
  paid balance, another key or Google. If a response reports non-Go billing,
  suspend the pilot and flag it; this cannot undo the first charge.
- **Worker fallback is independent:** a metered worker is
  eligible only if explicitly configured and authorized for that repository
  under the existing routing, worker list, `only` and `caps` rules. The
  advisor cannot add it or trigger a rerun. Without an eligible fallback,
  retain normal quota handling.

## First experiment: watch without intervening

Start with a local rule: flag three failed attempts at the same operation
within the last eight completed tool calls. Include intervening edits in
the comparison. The question for Decision 2 is whether those attempts look
like a loop or a worker making progress between failures.

| Invented event sequence | Local action |
|---|---|
| A check fails repeatedly without any intervening work | Candidate for scoring |
| The same check fails after each of two edits following its first failure | Candidate for scoring; a useful false-alarm test |
| One build is still running | No call. Keep the existing silence warning. |
| Two different operations fail once each | No call. Do not group by tool name alone. |
| A result cannot be paired with its tool call | Skip the incomplete window. Never infer failure from silence. |

### What can leave the machine

For the pilot, use only structured tool events with explicit outcomes.
Match starts and completions locally. Compare operation inputs locally and
assign small integers in order of first appearance **within one window**.
Never send the inputs, original event IDs or their hashes. Unsupported
streams keep the existing watcher; do not parse free-form text as a fallback.

Build the request from scratch. The model and questions are fixed. The only
variable input is an ordered list of at most eight events. This invented
example shows the entire variable input:

```json
[
  {"operation": 1, "kind": "check", "outcome": "failed"},
  {"operation": 2, "kind": "edit", "outcome": "succeeded"},
  {"operation": 1, "kind": "check", "outcome": "failed"},
  {"operation": 3, "kind": "edit", "outcome": "succeeded"},
  {"operation": 1, "kind": "check", "outcome": "failed"}
]
```

Only allow integers 1 through 8, kinds `check`, `edit` or `other`, and
outcomes `succeeded` or `failed`. Reject extra fields or invalid values
before sending. Never forward log tails or the watcher's `open_call()`
description: it can contain commands, paths or secrets. No prompts, source,
diffs, tool output, account identifiers or absolute timestamps.

### Provider wire contract

Send one `POST https://opencode.ai/inference/go/systemone/v1/systemone`
with the dedicated Go key as a bearer token and a fixed JSON body:
`model` is `gemini-decision-2`, `state` is the serialized event list, and
`questions` holds one fixed `noul` question (for example `loop`: "Does this
sequence show repeated failure without progress?").

Accept a reply only when `model` is `gemini-decision-2`, the answer for
that question has type `noul`, and its `noul` value is a finite number
from zero through one. Treat any other answer shape as unknown. Check
`usage.opencode.billing_source`: a value other than `go` reports
non-subscription billing.

### Scoring and failure handling

- Ask whether the sequence indicates repeated failure without progress.
  Accept only the expected model, the expected answer ID and a finite probability in [0, 1].
  A successful edit is not proof of progress. Treat missing or invalid
  answers as unknown, never as a reason to dismiss a warning.
- Score each distinct candidate once, at most three calls per task across
  concurrent watchers and restarts. Reserve the attempt locally before
  sending. Never call on every poll or from the pane. Use a two-second
  timeout off the watch loop and no retries.
- Recheck opt-in before dispatch. Discard replies after the task exits,
  the window changes or consent is withdrawn. Do not modify `stall_reported`,
  `ctx_reported`, task status or watcher exit behavior. No live alerts
  during the pilot.
- Keep measurements outside the repository. Never publish user results,
  identifiers or traces in docs, examples, fixtures or reports. Store no
  raw requests or responses. Use invented fixtures only.

## Out of scope for this change

Each check needs its own opt-in and payload review. Enabling watch never
authorizes sending briefs, review findings or source code.

| Priority | Check | Question | What stays authoritative |
|---|---|---|---|
| Next | Brief preflight | Do sibling briefs overlap, leave a design choice open or miss a done check for the goal? | Claude writes and dispatches the briefs. Never mix repositories in a request. |
| Later | Review triage | Which requirements or weakened tests deserve attention first? | Runner checks and full diff review, including the current diff hash. |
| Later | Fix rounds | Does the same blocker survive the fix? | Existing retry limits, failure classes and escalation rules. |
| Later | Auto evidence | Which acceptance items lack evidence after integration? | Claude verifies each item. Scores never advance acceptance or authorize work. |
| Later | Tier advice | Does the brief suggest a different tier? | User choices, routing, fences, quotas and caps. |

No score can launch, stop, retry, approve or merge work, write a verdict,
change a goal, or replace a user decision. Preserve the [skill's verification
rules](../../../skills/muster/SKILL.md) and [safety boundaries](../../../docs/safety.md).

## Evaluation and rollback

Disable the pilot by removing the user setting. No data migration, worker
reconfiguration or subscription change is required.

- Test with synthetic streams: a silent build, a busy failure loop, real
  progress between failures, missing events and a restarted watcher. Assert
  no outbound request when disabled or out of scope, inspect the exact
  allowed payload, and simulate API failures without a live key. Cover a
  stale meter, the 20% boundary in each window, simultaneous watchers,
  non-Go billing and disabling mid-run. Verify that worker routing, task
  status and existing wake-ups do not change.
- After one week of opted-in shadow runs, evaluate skipped calls, latency
  and worker quota pressure locally. Do not infer daily spend from a single
  rounded, shared quota snapshot.
- Have reviewers label both flagged and unflagged tasks without seeing
  scores. Choose a score threshold on a separate calibration set, then
  compare the existing watcher, the local rule alone and the rule plus
  scoring on the same held-out tasks. Count skipped or unavailable scores
  separately and retain the local result in those cases. Measure missed
  loops, false alarms per 100 tasks and time to detection.
  Scoring can filter false alarms but cannot find loops the local rule missed. Keep
  the local rule alone unless the model reduces false alarms without
  missing more loops. If evidence is sparse, do not promote to live alerts.
- Before any live rollout, document the network boundary in the README and
  safety guide and test the unchanged default path. Evaluate brief preflight
  separately using first-pass acceptance and rework by tier, not raw approval
  counts across different workloads.
