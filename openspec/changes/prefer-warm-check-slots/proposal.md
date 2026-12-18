# Change: Prefer warm slots and report check time

## Why

The runner picks the first reusable worktree even when another free slot just
passed the planned check. The pane shows a live check phase, but after completion
it is hard to tell whether the check was slow or waited behind another task.

## What Changes

- Let the coordinator pass the planned single-line check to `worktree` as a
  preference. Rank only safe, free slots. Never wait for a preferred slot.
- Show queue and execution durations separately for the most recent completed
  check in the task detail and final report. A recheck replaces those times.
- Keep retries in their task's worktree. Keep actual builds and compiler cache
  policy in each project. No sharing of writable output directories.

## Impact

The runner, dispatch skill, task metadata and pane change together. No new
dependency, service, ledger migration, concurrency change or new authority.
A matching command is evidence of previous use, not a measured cache hit.
