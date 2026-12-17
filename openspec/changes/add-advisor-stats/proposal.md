# Change: Measure decision advisor results locally

## Why

An API response is not proof of a correct judgment. The approved evaluation
loop needs separate counts for unavailable, uncertain and unverifiable results.

## What Changes

- Show aggregate and per-check metrics in stats and the existing Overview.
- Compare decisive questions with later, comparable outcomes or blind human
  labels. Retain unresolved cases without rewarding or penalizing the model.
- Reuse local task and goal sidecars and the existing date filters. Do not
  change network input, authority, ledger or the stats view schema.

## Impact

Extends the pending decision-advisor changes in the Python runner and stats
view, with offline tests and guidance. No subscription or live scoring required.
