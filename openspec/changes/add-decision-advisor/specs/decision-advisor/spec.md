## ADDED Requirements

### Requirement: Explicit repository consent
Muster SHALL disable advice unless trusted user configuration explicitly
enables OpenCode Go, the watch check and the exact canonical repository.
A worker configuration or repository file SHALL NOT confer consent.

#### Scenario: No valid opt-in
- **WHEN** settings are absent, disabled, invalid or ambiguous, or the repository is not listed
- **THEN** no advisor input is collected, no advisor credential is read and no advisor request is made
- **AND** existing commands and output remain unchanged

#### Scenario: Linked worktree
- **WHEN** a task runs in a verified worktree of an explicitly allowed main checkout
- **THEN** the task is eligible under the same watch permission
- **AND** an unrelated checkout with a similar name is not eligible

### Requirement: Local candidate detection
The advisor SHALL consider only paired structured tool events with explicit
outcomes and SHALL require at least three failures of the same operation
in the last eight completed calls for that task.

#### Scenario: Repeated failure with intervening edits
- **WHEN** the same operation fails three times among eight calls with edits between attempts
- **THEN** the window is a candidate and the intervening edits remain visible as categories

#### Scenario: Insufficient evidence
- **WHEN** a stream is unsupported, a window is incomplete, or no operation meets the threshold
- **THEN** the advisor makes no scoring request and does not infer failure from silence

### Requirement: Minimal outbound data
The advisor SHALL use a dedicated credential and fixed model and question.
The only task-derived input SHALL be at most eight ordered records with
a window-local integer operation number from 1 to 8, a kind of check, edit
or other, and an outcome of succeeded or failed. It SHALL NOT send raw tool
data, paths, prompts, hashes, timestamps or persistent identifiers.

#### Scenario: Local input contains private text
- **WHEN** two matching operations contain the same private command
- **THEN** the request identifies the repeat by number only, with numbers reassigned for each window

#### Scenario: Unexpected field or value
- **WHEN** any record fails the allowlist
- **THEN** the entire request is skipped before transmission

### Requirement: Bounded subscription use
The advisor SHALL require an available Go quota snapshot for its own
credential no older than five minutes, with more than 20% remaining in
every window and no rate limit. It SHALL score each candidate at most
once and reserve at most three scoring attempts per task without retries
or switching credentials, providers or billing settings.

#### Scenario: Reserve reached
- **WHEN** a quota window has exactly 20% remaining or the snapshot cannot be refreshed
- **THEN** the advisor skips scoring and local monitoring continues

#### Scenario: Concurrent or restarted watchers
- **WHEN** another watcher sees a reserved candidate or three attempts have already been reserved for the task
- **THEN** it sends no additional scoring request for that candidate or beyond the cap

#### Scenario: Provider reports non-subscription billing
- **WHEN** a response indicates billing outside Go
- **THEN** the advisor suspends further scoring and records the reason locally without a worker action

### Requirement: Non-interfering evaluation
The pilot SHALL leave existing wake-ups, exit behavior, status, routing,
review and auto authority unchanged. It SHALL keep evaluation data local
outside repositories and SHALL NOT persist raw requests or responses.

#### Scenario: Valid score arrives
- **WHEN** the expected model and answer return a finite probability from zero through one for the current window
- **THEN** the score is available only for local evaluation and cannot trigger an alert, retry, cancellation, approval or merge

#### Scenario: Scoring fails or becomes stale
- **WHEN** a request times out after two seconds, fails validation, or the task exits or advances before the reply
- **THEN** no score is used and the normal watcher proceeds without waiting for the advisor

#### Scenario: Consent withdrawn
- **WHEN** the user disables the advisor during a run
- **THEN** the running watcher sends no new advisor requests and ignores outstanding scores
