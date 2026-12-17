## ADDED Requirements

### Requirement: Local evaluation statistics
Muster SHALL count each evaluated question once by its evaluation date, including
legacy watch scores and per-goal progress. It SHALL leave reports unchanged
without advisor data. It SHALL NOT send data, read credentials or act on scores
when reporting or labeling.

#### Scenario: Mixed outcomes
- **WHEN** a group contains valid probabilities, errors, skips or stale replies
- **THEN** only valid scores are eligible for coverage, with at most 0.30 meaning no and at least 0.70 meaning yes
- **AND** the middle band is uncertain, separate from unavailable outcomes

#### Scenario: Verified accuracy
- **WHEN** a decisive prediction has a comparable outcome or a human label
- **THEN** it contributes to accuracy, false-positive and false-negative counts overall and by check
- **AND** missing evidence stays pending and empty denominators display a dash

### Requirement: Evidence and manual review
Muster SHALL use only later comparable evidence for automated labels. It SHALL
provide a score-blind pending list and a way to set or clear a label on one
question of an existing scored candidate, preserving other questions and limits.

#### Scenario: Evidence changes
- **WHEN** a review is for a different diff or a retry uses a different approach
- **THEN** that evidence cannot automatically validate the prediction

#### Scenario: Human adjudication
- **WHEN** a reviewer supplies an actual yes or no answer
- **THEN** the manual answer overrides derived evidence until cleared, without changing the underlying task or goal
