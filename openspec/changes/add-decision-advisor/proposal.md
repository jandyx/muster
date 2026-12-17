# Change: Add an optional decision advisor for worker monitoring

## Why

A worker can keep writing to its log while repeating the same failed
operation. Silence and context warnings do not catch that case. A local
repeat counter can catch it, but can also flag a useful edit and retry
cycle. Test whether a second opinion reduces those false alarms.

## What Changes

- Add an off-by-default, per-repository pilot for the `watch` check.
  Start with a local repeat rule; score only eligible candidates through
  Gemini Decision 2 on OpenCode Go.
- Send only a bounded sequence of invented operation numbers, tool
  categories and outcomes. Keep raw activity, credentials and measurements
  out of repository artifacts.
- Preserve worker quota and existing behavior on failures. Compare scores
  locally without changing notifications, dispatch, review or auto mode.
- Do not add a worker, require a subscription, install a runtime dependency
  or authorize any other use of task data.

## Impact

- New capability: [decision-advisor](specs/decision-advisor/spec.md).
  The existing [worker-watch](../../specs/worker-watch/spec.md) contract stays intact.
- Future implementation: runner configuration, `watch`, provider access,
  setup guidance, safety documentation and offline runner tests. No pane,
  worker command, ledger or review format changes.
- Opting in introduces a network request and shared quota use. The pilot
  is not permission to enable live alerts or to transmit source code.

See [design and evaluation](design.md) and [implementation tasks](tasks.md).
