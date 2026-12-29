# AGENTS.md

Guidance for coding agents (Claude Code, Codex, others) working **on** this repository. To **use** Muster, see the README.

## What this is

A Claude Code plugin with these parts:

| Part | Path | Language |
|---|---|---|
| `muster` skill (interactive dispatch and the auto goal loop) | `skills/muster/SKILL.md` | Markdown |
| `muster-setup` skill (writes the user's config) | `skills/muster-setup/SKILL.md` | Markdown |
| Runner: run a task, enforce `only` / `caps` and auto limits, price usage, `detect`, `doctor` | `skills/muster/muster.py` | Python 3.10+, standard library only |
| JSON stats view for `/muster-stats` | `skills/muster/stats_view.py` | Python 3.10+, standard library only |
| Pane and band (Claude Code mod) | `hooks/register.tsx`, `hooks/theme.ts`, `types/index.d.ts` | TypeScript, Claude Code hooks API |
| Prices | `prices.json` | JSON, USD per 1M tokens |

The runner, pane and skill share these task files: `prompt.md`, `meta` (key=value), `status`, `log.txt` or `stream.jsonl`, `result.md`, `usage` (JSON), `ctx` (JSON), `review.md` (written by Claude; the pane reads its `Verdict:` and `changes-sha256:` to mark a task reviewed, `Summary:` as the task's result), `decision.md` (written by Claude when only the user can decide; the pane shows it in the inbox until a `Decided:` line). Auto launches pass `run --goal-id <id>`. Task `meta` records `goal_id`, read as `Task.goalId` by the pane.

The session contract is `<runsDir>/.auto-<session>/`. Claude supplies temporary goal cards and closing summaries. `muster.py auto start` installs `goal.md` and archives a previous ended goal's files in `history/<goal_id>/`. Only the runner writes `state.json` (`auto` and `run`), including progress from `auto cycle`. `auto decide` appends `decisions.jsonl`, `auto status` reads live state and `auto end` installs `summary.md` when supplied. The pane reads all four files on its existing poll. Keep hidden directories out of run scans and `.auto-*` out of cleanup. Check all three consumers when changing either contract.

The runner also writes `changes.diff` and `check.txt` for the skill, the SQLite stats ledger at `~/.muster/ledger.db` (config `ledger`) for `auto`, `stats` and `clean`, and the append-only event log at `~/.muster/events.jsonl` (config `events`); the pane does not read any of them. Ledger `pieces` schema 3 adds nullable `goal_id` (schema 2 rows decode with null). `auto_goals` schema 1 stores one row per goal with a frozen end snapshot, never goal or decision text. Cover attribution, limits, cancellation, snapshot recovery and privacy in `tests/test_muster.py`.

The pane also runs `muster.py worktrees <session>` (JSON) in the background for its worktree line and `muster.py workers --json` (5-minute cache in `<runsDir>/.quota-cache.json`, `--refresh` on `r`) for its worker quota header, as `/muster-stats` runs `stats --json`.

## Checks

Run all three before you finish; each must pass. CI (`.github/workflows/ci.yml`) runs the same on every push and pull request, plus an English-only and JSON check.

```bash
python3 -W error::ResourceWarning -m unittest discover -s tests   # runner: usage math, peak, fences, caps, detect, doctor, a full run
claude plugin test .                      # pane and band
claude plugin validate .                  # manifest, hooks module, marketplace
```

## Rules

- English only in code, comments, docs, tests and commit messages.
- `muster.py` stays dependency-free. No pip packages.
- New behaviour in `muster.py` gets a test in `tests/test_muster.py`; new pane rows get an assertion in `tests/pane.test.tsx`.
- When a stored value's shape changes in `hooks/register.tsx`, bump that atom's `shape` tag so old stored values are declined. Auto adds `auto` (`auto-1`) and `Task.goalId` bumps `runs-19` → `runs-20` in `types/index.d.ts`. The `auto/decisions` fold key alone needs no bump. Cover the header, band, fold and wake-ups in `tests/pane.test.tsx`.
- Prices in `prices.json` carry their source and check date in `_note`; update both together. `scripts/update_prices.py` does both: run it rather than editing prices by hand, and add a model by naming it.
- Keep user data out of the repo: no real account names, paths, repos or branches in docs, tests or screenshots. `assets/screenshot.html` is the source of `assets/screenshot.png`.
- A change to what the pane shows (new or changed rows, sections, layout, keys) updates the README's screenshot in the same change: edit `assets/screenshot.html`, then re-render `assets/screenshot.png` from it and look at the result, e.g. `"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --hide-scrollbars --default-background-color=00000000 --force-device-scale-factor=1.3 --window-size=1800,<height> --screenshot=assets/screenshot.png "file://$PWD/assets/screenshot.html"` (raise `<height>` and the `.body` height if the pane grows).
- Workers run with approvals off. Do not widen what the runner does without saying so in `docs/safety.md` (and in the README's Safety summary when it changes a bullet there).

## Pane colors

- Keep every plugin-controlled color, dim style, inverse selection and worker palette in `hooks/theme.ts`. This covers the main pane, To decide, Auto, quota, tasks, agents, stats and the above-prompt band. Leave ordinary text inherited and native focus, button and picker styling to Claude Code.
- Read the session theme atom in each renderer. Use the same semantic token for the same meaning in headers, rows, icons and counts. Use `workerStyle` for worker names, shares and progress. Never put raw color props, ANSI escapes, hex or RGB values in renderers.
- Reuse a token by meaning. If a new role needs independent styling, define it once in the default palette and check every preset. Use Claude Code theme keys. Preserve the worker slot count and hash. Keep Running, Queued, Needs review and To decide distinct. Keep labels or marks so color alone never carries a status.
- Derive behavior, thresholds and wording from state. Never compare resolved colors. Store only the applied and preview IDs in the theme atom. Keep palettes session-local and validate custom data before registration. Never execute theme code or merge arbitrary style props.
- Keep the custom theme contract in sync across `hooks/theme.ts`, `muster.py doctor`, the setup skill, example config and README. A new preset must also work with the chooser and command. Preview must not overwrite the applied theme. Cover Enter, Esc, close and the click controls, and let ordinary pane keys pass through outside the chooser.
- Cover new roles in `tests/pane.test.tsx`, including live switches and relevant empty, folded or warning states. Keep `tests/test_themes.py` passing. Check the default screenshot and light and dark readability when changing colors.

## Releases

Automatic: do not bump the version by hand. On every push to `main`, `.github/workflows/release.yml` checks whether anything the plugin runs changed since the last tag (`skills/`, `hooks/`, `types/`, `prices.json`, `.claude-plugin/`; docs, tests and CI alone do not release). If so, it commits "Bump version to x.y.z", tags `vx.y.z` and creates the GitHub Release. The level comes from labels on the merged pull requests: `major`, `minor` or `patch`; none means minor. A version bumped by hand and not yet tagged is released as it is.

