## ADDED Requirements

### Requirement: Prefer eligible warm worktrees
The allocator SHALL treat a planned check as an optional ranking hint only.
It MUST preserve all eligibility checks, leases, branch protections and the
existing no-free-slot outcome. It MUST NOT execute the hint or share outputs.

#### Scenario: A later slot has relevant build output
- **WHEN** two free slots contain build output and only the second last passed the hinted command
- **THEN** the allocator selects the second without running the check

#### Scenario: No safe match
- **WHEN** a matching slot is active, leased, dirty, unmerged or otherwise ineligible
- **THEN** the allocator skips it without waiting and prefers another free slot with output over one without
- **AND** it prefers an existing free slot over creating a new one, or returns exit 4 when full

#### Scenario: Unhinted allocation and ties
- **WHEN** no usable hint is provided or eligible slots rank equally
- **THEN** the existing lowest-numbered free slot wins before any new slot

#### Scenario: Fix round
- **WHEN** a worker needs another attempt at the same task
- **THEN** the coordinator keeps its worktree rather than reallocating on affinity
