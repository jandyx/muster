## ADDED Requirements

### Requirement: Separate check queue and run time
Muster SHALL report time waiting for the check lock separately from command
execution time for the latest completed check, without changing serialization,
outcomes, budgets or review state.

#### Scenario: A check waits and fails
- **WHEN** a check waits 12 seconds and its command fails after 3 seconds
- **THEN** its detail and report show 12 seconds waiting and 3 seconds executing, with the failure preserved

#### Scenario: A recheck replaces a prior attempt
- **WHEN** a recheck completes
- **THEN** both durations describe that recheck only, including a zero wait

#### Scenario: No complete measurement
- **WHEN** a task is legacy, skipped, interrupted, or has an incomplete or invalid timing pair
- **THEN** the pane and report omit the pair rather than guessing or showing stale values
