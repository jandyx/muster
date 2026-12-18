## Slot selection

Today the coordinator selects a worktree before it launches `run --check`.
Add an optional `worktree --check CMD` hint; it never runs the command or
authorizes a check. Omit the hint for unknown, empty or multiline commands.
The actual `run --check` remains authoritative.

Under the existing allocation lock, use the existing task scan and slot eligibility
checks. For a hinted request prefer a free slot with known build output whose most
recent completed check passed the exact same command, then another free slot
with output, then any existing free slot, then a new slot. Break ties by slot
number. Use the existing build directory names, not a recursive disk scan. Do
not follow symlinks or infer a target from a shell string. Ignore incomplete or
ambiguous history, including a recheck whose actual command cannot be established.
No hint preserves current selection. Never persist the hint separately or print it.

## Check timing

Keep the existing live phase timestamps and per-runs-directory check lock.
Use monotonic time around lock acquisition and execution, capturing the end
before releasing the lock. Record the pair together in a single optional task
metadata value, invalidated at the start of each attempt. Do not infer durations
from overall task time or a previous attempt. Omit missing, invalid or interrupted
measurements. Report the last completed attempt, not a sum across retries.
Keep timing out of authorization, charging, success and review decisions.

## Cost and rollback

An unrelated build directory can give a false hint; a miss still runs the full
check. Compare matched and unmatched runs by execution time, not queue time.
Omitting the hint restores allocation order; old readers ignore added metadata.
