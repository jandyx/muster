# Change: Prefer a different model family for independent review

## Why

Dispatching a review with the implementation's worker order can send both
tasks to the same model. A fresh context separates the two runs but does
not give the change a second model's perspective.

## What Changes

- When planning a separate review of a known task, prefer a suitable
  reviewer from another model family. Switching accounts alone does not count.
- Keep the full eligible list and existing tier preferences. Fall back to
  a fresh context on the same family rather than blocking review.

## Impact

Update the Muster skill and routing documentation only. No new dispatch,
runner flag, configuration key, or change to final approval.
