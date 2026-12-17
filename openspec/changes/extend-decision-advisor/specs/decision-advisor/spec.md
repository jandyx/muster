## ADDED Requirements

### Requirement: Separate lifecycle consent
Beyond the original watch-only contract, each additional check SHALL require
its own explicit name in trusted user settings and the same verified checkout
and provider guards. Only the coordinator's advise command MAY request these
additional checks. Its input SHALL be limited to fixed labels, flags and capped
counts for enabled questions. It SHALL NOT transmit free text or identifiers.

#### Scenario: Existing opt-in
- **WHEN** only watch is configured
- **THEN** no other question collects evidence or uses a credential and the watch payload remains unchanged

#### Scenario: Partial selection
- **WHEN** only one of several applicable checks is enabled
- **THEN** only its question and associated fields are submitted

### Requirement: Lifecycle questions
The coordinator SHALL request shadow evaluation at the applicable boundary,
without letting the response replace verification or trigger any action.

#### Scenario: Before dispatch
- **WHEN** a task brief exists and the task has not started
- **THEN** routing, split and parallel assess tier, size and dependency risks using only categorical planning labels

#### Scenario: Worker warning
- **WHEN** a reported silence or high context warning remains current
- **THEN** stall and context assess whether the worker may be stuck or unlikely to finish within the window

#### Scenario: Successful exit
- **WHEN** a worker reports completion
- **THEN** completion and review assess weak evidence and independent review needs using check and change summaries

#### Scenario: Failure or rejected work
- **WHEN** a task fails or a matching review requests fixes
- **THEN** failure, retry and escalation assess external cause, ineffective repetition and possible user intervention

#### Scenario: Active goal
- **WHEN** a non-wait cycle has tasks belonging to one verified opted-in repository
- **THEN** progress scores convergence from cycle, acceptance and capped streak and attempt data
- **AND** a mixed, unknown, inactive or waiting goal sends nothing

### Requirement: Shared evaluation limits
Each phase SHALL group the selected questions in one request with the pilot's
credential, timeout, quota, suspension and deduplication rules. Task checks
SHALL share the three-attempt limit with watch. Progress SHALL have a separate
three-attempt limit per goal. Scores SHALL remain local to the corresponding
task or goal and never change status, output, decisions or retry limits.

#### Scenario: Response safety
- **WHEN** the provider returns missing, invalid or unrelated answers or the evidence or consent changes
- **THEN** no invalid, unrelated or stale score is retained
