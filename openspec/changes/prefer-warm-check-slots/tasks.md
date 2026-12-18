## 1. Allocation
- [x] 1.1 Add synthetic slot tests for ordering, unsafe candidates, ties, missing output, stale history, no hint, retries and exhaustion.
- [x] 1.2 Implement the optional hint in the runner and pass the planned check from the interactive and auto dispatch instructions. Retain existing lease and cleanup rules.

## 2. Check timing
- [x] 2.1 Test lock contention, success, failure, recheck with a different command, cancellation, legacy tasks and malformed timing data.
- [x] 2.2 Record per-attempt durations in run_check. Update the task type, runs shape tag, pane details, pane tests, screenshot source and rendered screenshot, and the skill report.
- [x] 2.3 Document the preference, timing semantics and safety boundaries. Compare repeated checks on synthetic tasks; do not claim compiler hits from matching text.

## 3. Verification
- [x] 3.1 Run Python unittest discovery with ResourceWarning as errors, claude plugin test ., claude plugin validate . and strict OpenSpec validation.
