# Muster project context

Muster is a Claude Code plugin. Claude plans and reviews; CLI workers carry
out scoped tasks. The runner enforces worker eligibility and limits, captures
changes and runs done checks. The pane reports progress and review state.

## Changing Muster

- Follow the [repository rules](../AGENTS.md) and [OpenSpec workflow](AGENTS.md).
  Use the OpenSpec 0.16 CLI for development, not as a plugin dependency.
- Run `openspec list` and `openspec list --specs` first. Existing behavior
  lives in `specs/`; proposed changes live in `changes/<change-id>/`.
  Coverage is incremental. For behavior not covered yet, check code, tests
  and the [design](../docs/design.md) before drafting requirements.
- Validate with `openspec validate --all --strict`. Get proposal approval
  before implementation. Archive only after release. Keep links in durable
  documentation pointed at specs rather than temporary change paths.
- Write code, tests, documentation and commits in English. Use invented
  examples. Do not put user paths, credentials, private measurements,
  task artifacts or account details in versioned files.

## Implementation boundaries

- [Runner](../skills/muster/muster.py): Python 3.10+, standard library only.
  Preserve the CLI, existing configs and on-disk formats unless a change
  explicitly covers compatibility and migration.
- [Skill](../skills/muster/SKILL.md): instructions for dispatch, review and
  auto mode. The [pane](../hooks/register.tsx) and [types](../types/index.d.ts)
  consume shared state. Check every reader and writer before changing it.
- Treat worker reports as claims, not verification. Preserve review tied
  to the current diff and the [auto authorization limits](../docs/safety.md).
  Document new network calls, credential use and data handling before rollout.

## Verification and release

Follow [Checks](../AGENTS.md#checks) for the Python runner and Claude plugin.
Use synthetic fixtures and stub provider calls in tests. Update pane tests,
stored shape tags and screenshots when applicable. Do not bump the plugin
version manually; releases are automated.
