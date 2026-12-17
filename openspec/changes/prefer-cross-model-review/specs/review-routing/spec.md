## ADDED Requirements

### Requirement: Prefer cross-model review
When dispatching an independent review, the skill SHALL use the actual
implementation worker in task metadata and known model information to put
suitable reviewers from another model family first, subject to explicit
user choices, worker eligibility, fallback roles and tier preferences.
This preference SHALL NOT remove eligible fallbacks or affect implementation
and fix tasks.

#### Scenario: Two accounts use the same family
- **WHEN** a Codex worker made the change and two Codex accounts and a DeepSeek reviewer are equally eligible
- **THEN** the skill lists the DeepSeek reviewer before both Codex accounts

#### Scenario: No alternative is available
- **WHEN** the other family is busy or out of quota
- **THEN** an available same-family worker can review in a fresh context without waiting for the other family

#### Scenario: Explicit preference or insufficient information
- **WHEN** the user selects the reviewer, the tier promotes a worker, or the author's family is unknown
- **THEN** the explicit choice, tier promotion or ordinary ordering respectively still applies
