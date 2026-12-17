# Change: Extend the optional decision advisor across the task lifecycle

## Why

A busy loop is only one place where a second opinion might help. Evaluate all
twelve proposed questions, not just watch, without transferring authority to
the provider. This follows the approved lifecycle proposal and extends the
pending add-decision-advisor pilot; apply that baseline first.

## What Changes

- Keep watch opt-in and its payload unchanged. Add separate positive opt-ins
  for routing, splitting, parallelism, silence, context pressure, failure
  attribution, retry, completion, independent review, escalation and auto progress.
- Let the coordinator request a single evaluation at each applicable phase.
  Combine only eligible questions. Use fixed categories, flags and capped
  counts, never briefs, source, output, reasons, identifiers or paths.
- Preserve the shared three-request task cap. Evaluate progress separately
  with at most three submissions per active, single-repository goal.
- Keep scores local. No automatic actions, new alerts or changes to authority.

## Impact

Runner, coordinator and setup skills, user and safety guides, offline tests.
No pane or ledger changes. New checks can consume shared quota only after
explicit consent. The watch pilot does not opt anyone into these checks.
