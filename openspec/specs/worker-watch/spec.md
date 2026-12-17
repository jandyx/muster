# Worker Watch Specification

## Purpose

The runner's `watch` command wakes the coordinator when a worker needs
attention or the run ends. The coordinator decides what to do next.

## Requirements

### Requirement: Report worker silence
The watcher SHALL report a running worker's silence once per unchanged log
modification time after the configured threshold (ten minutes by default).
It SHALL NOT stop a live task because of silence.

#### Scenario: Worker log stops changing
- **WHEN** a running worker's current log reaches the silence threshold
- **THEN** the watcher identifies the task and any known open tool call
- **AND** a subsequent watch does not report the same unchanged silence again

#### Scenario: Done check is still running
- **WHEN** the worker has exited but its done check is running
- **THEN** the quiet worker log does not trigger a stall report

### Requirement: Report context pressure
The watcher SHALL report a running worker at or above 80% of its known
context window once per task and SHALL NOT infer pressure from missing data.

#### Scenario: Context reaches the threshold
- **WHEN** the worker has used exactly 80% of its known window and no context warning has been recorded
- **THEN** the watcher reports the usage and records that it has warned

### Requirement: Report run completion
The watcher SHALL report final task statuses when no task remains pending.

#### Scenario: Run ends
- **WHEN** all tasks have finished
- **THEN** the watcher prints the task statuses and exits successfully
