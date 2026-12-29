import { atom, read, update } from 'claude-code'
import type { CommandSpec, EngineInterface, PromptOrigin, Register } from 'claude-code'
import { themeCatalog, themeKey, themeLabel, themes, workerStyle, type Tone } from './theme'

import type { ThemeState, Agent, AutoDecision, AutoGoal, AutoState, Decision, Run, StatsState, StatsTable, StatsView, Task, TaskCtx, Usage, WorkerBalance, WorkerQuota, WorkerWindow, Worktree, Disk } from '../types'

const PANE = 'muster'
const TITLE = 'Muster'
const POLL_MS = 5000

// Change a tag when its value's fields change, so a reload declines old values.
const themeAtom = atom({ plugin: 'muster', key: 'theme' } as const, { applied: 'default', preview: null }, { shape: 'theme-2' })
const runsAtom = atom({ plugin: 'muster', key: 'runs' } as const, [], { shape: 'runs-21' })
const autoAtom = atom({ plugin: 'muster', key: 'auto' } as const, null, { shape: 'auto-3' })
const STATS_TABLES = ['Repos', 'Workers', 'Models'] as const
const statsAtom = atom({ plugin: 'muster', key: 'stats' } as const, null, { shape: 'stats-5' })
// The session's own subagents (`$.agent.list()`), refreshed every poll. They are not Muster runs: no worker,
// no cost; the list is already bound to this session, so it needs no session filter.
// This session's worktrees from `muster.py worktrees`, checked in the background: git and du are too slow to poll.
const worktreesAtom = atom({ plugin: 'muster', key: 'worktrees' } as const, null as { checkedMs: number; items: Worktree[]; disk: Disk | null } | null, { shape: 'worktrees-2' })
// Worktrees are checked this often, and whenever another task of the session finishes.
const WORKTREES_MS = 10 * 60_000
// Configured workers and their remaining quota from `muster.py workers --json` (5m cache, matching OpenUsage).
const workersAtom = atom({ plugin: 'muster', key: 'workers' } as const, null as { checkedMs: number; refreshing?: boolean; items: WorkerQuota[] } | null, { shape: 'workers-3' })
const WORKERS_MS = 5 * 60_000
const WORKERS_MIN_REFRESH_MS = 15_000
const QUOTA_BAR = 10
const LOW_QUOTA = 20
const LOW_BALANCE = 10
const agentsAtom = atom({ plugin: 'muster', key: 'agents' } as const, [] as Agent[], { shape: 'agents-1' })
// Fold the person chose, per run (`<run>`) and per status section (`<run>/<label>`). A run without an entry
// folds once nothing in it runs; a section without one stays open.
const foldsAtom = atom({ plugin: 'muster', key: 'folds' } as const, {}, { shape: 'folds-1' })
const notifiedAtom = atom({ plugin: 'muster', key: 'notified' } as const, [], { shape: 'notified-1' })
// Tasks the dispatching session was already sent back for, so each is reminded once.
const remindedAtom = atom({ plugin: 'muster', key: 'reminded' } as const, [], { shape: 'reminded-1' })
// Inbox choices already sent to Claude, by item key, with what was sent; the row shows that instead of its buttons.
const sentAtom = atom({ plugin: 'muster', key: 'sent' } as const, {}, { shape: 'sent-1' })
// Notices already sent to the session: `<run>/<task>@<log mtime>#<round>` per round of one silence, `<run>/<task>@done`
// per finished task left waiting, so each goes out once.
const nudgedAtom = atom({ plugin: 'muster', key: 'nudged' } as const, [], { shape: 'nudged-1' })
// A silent worker wakes its session after this long, then again each time the silence doubles. Later than `watch`'s
// default 10 minutes, so it is the net for a session that never started `watch` or judged one stall and forgot it.
const STALL_MS = 20 * 60_000
// The pane shows a quiet log after this long, dim at first: a build or test run is quiet too.
const QUIET_MS = 2 * 60_000
// From here the quiet row turns red. Mirrors `watch`'s default stall_min=10 in muster.py.
const RED_QUIET_MS = 10 * 60_000
// A finished task still waiting for review this long wakes its session: one launched outside a background Bash call
// sends no notice of its own, and the Stop hook waits for the whole run.
const WAITING_MS = 3 * 60_000
const WAITING_UNTIL_MS = 24 * 3_600_000

// Cells in the band's overall progress bar.
const BAND_BAR = 8

function parseStats(json: string): StatsView {
  const view: StatsView = JSON.parse(json)
  const text = (v: unknown) => typeof v === 'string'
  const strings = (v: unknown) => Array.isArray(v) && v.every(text)
  const note = (v: unknown) => v === null || text(v)
  if (view?.version !== 3 || !text(view.today) || !note(view.legacy_note)) throw new Error('Invalid stats view (expected version 3)')
  const { labels, days, weeks, ranges } = view
  if (!labels || !strings(labels.tabs) || labels.tabs.length !== STATS_TABLES.length + 1 ||
      !strings(labels.weekdays) || labels.weekdays.length !== 7 || !text(labels.shades) || labels.shades.length !== 5 ||
      ![labels.less, labels.more, labels.pane_hint].every(text)) {
    throw new Error('Invalid stats labels')
  }
  if (!days || typeof days !== 'object' || Array.isArray(days) ||
      !Object.values(days).every(level => Number.isInteger(level) && level >= 1 && level <= 4) ||
      !Array.isArray(weeks) || !weeks.every(week => week && strings(week.days) && week.days.length === 7 &&
        text(week.month) && typeof week.starts_month === 'boolean' && typeof week.first_label === 'boolean')) {
    throw new Error('Invalid stats calendar')
  }
  const validTable = (table: StatsTable) =>
    table && strings(table.columns) && strings(table.short) && table.columns.length === table.short.length &&
    Number.isInteger(table.keys) && table.keys > 0 && table.keys + 1 < table.columns.length &&
    typeof table.has_small === 'boolean' && note(table.note) && Array.isArray(table.rows) && table.rows.every(row =>
      row && strings(row.cells) && note(row.section) && row.cells.length === table.columns.length && typeof row.small === 'boolean' &&
      Number.isInteger(row.bar) && row.bar >= 0 && row.bar <= 10)
  if (!Array.isArray(ranges) || !ranges.length || !ranges.every(range =>
    range && text(range.name) && /^[a-z]$/.test(range.hotkey) && Array.isArray(range.metrics) && range.metrics.every(pair => strings(pair) && pair.length === 2) &&
    text(range.usage) && note(range.types) && text(range.fun) && note(range.sample_note) &&
    range.tables && STATS_TABLES.every(name => validTable(range.tables[name])))) {
    throw new Error('Invalid stats range or table')
  }
  return view
}

const isRunning = (t: Task) => t.status === 'running'
const isFailed = (t: Task) => t.status.startsWith('failed')
const isCanceled = (t: Task) => /^cancell?ed/.test(t.status)
// The runner is through with the task. `done` on disk means the worker and its check succeeded, not that the work
// is accepted: isDone is that.
const isFinished = (t: Task) => t.status === 'done' || isFailed(t) || isCanceled(t)
const needsReview = (t: Task) => t.review === 'needs review'
const needsFixes = (t: Task) => t.review === 'needs fixes'
const needsAttention = (t: Task) => needsReview(t) || needsFixes(t)
// Reviewed, or from before muster recorded diffs (no review state).
const isDone = (t: Task) => t.status === 'done' && !needsAttention(t)
const shownStatus = (t: Task) => (needsAttention(t) ? t.review : t.status)
// A task row leaves out what its section heading already says.
const rowStatus = (t: Task) => (isRunning(t) || isDone(t) ? '' : shownStatus(t))
// Queued by the runner (waiting for a slot or a dependency), or `pending`: the folder exists, no runner yet.
const isQueued = (t: Task) => !isRunning(t) && !isFinished(t)
const isActive = (t: Task) => isRunning(t) || isQueued(t)
const safeSession = (id: string) => !!id && !/[\\/]/.test(id) && !id.includes('..')
const autoOutcomes = {
  complete: ['Goal met', 'positive'],
  blocked: ['Needs you', 'critical'],
  time_limited: ['Time reached', 'caution'],
  task_limited: ['Task limit reached', 'caution'],
  budget_limited: ['Budget reached', 'critical'],
  stopped: ['Stopped', 'inactive'],
} as const

const parseAutoState = (text: string, session: string): AutoState | null => {
  try {
    const s: AutoState = JSON.parse(text)
    if (s?.version !== 1 || s.session_id !== session || typeof s.id !== 'string' || !s.id) return null
    if (typeof s.status !== 'string' || (s.status !== 'active' && !Object.hasOwn(autoOutcomes, s.status))) return null
    if (typeof s.deadline !== 'string' || typeof s.end_reason !== 'string' || typeof s.blocker_key !== 'string' ||
        !['', 'progress', 'verified_wait', 'no_progress'].includes(s.last_cycle_kind)) return null
    if (![s.started_at, s.deadline_at, s.max_tasks, s.tasks_started, s.attempts_started, s.ended_at,
      s.acceptance_done, s.acceptance_total, s.no_progress, s.blocker_streak, s.cycle_at].every(Number.isFinite)) return null
    if (s.max_tasks <= 0 || s.deadline_at <= s.started_at) return null
    if (s.max_attempts !== undefined && (!Number.isFinite(s.max_attempts) || s.max_attempts <= 0)) return null
    if (s.budget_tokens !== null && (!Number.isFinite(s.budget_tokens) || s.budget_tokens <= 0)) return null
    return s
  } catch {
    return null
  }
}

const nonblank = (value: unknown) => typeof value === 'string' && value.trim() !== ''
const parseAutoDecisions = (text: string, id: string) => {
  const decisions: (AutoDecision | null)[] = []
  const byId = new Map<string, AutoDecision>()
  // Only a newline commits a row. A later outcome belongs to its decision, even across intervening choices.
  for (const line of text.split('\n').slice(0, -1)) {
    if (!line.trim()) continue
    let d
    try {
      d = JSON.parse(line)
    } catch {
      decisions.push(null)
      continue
    }
    if (d?.goal_id !== id || !nonblank(d.at)) {
      decisions.push(null)
      continue
    }
    if (d.kind === 'outcome') {
      const decision = byId.get(d.decision_id)
      const { at, action, result, status, evidence } = d
      const verified = status === 'succeeded' || status === 'failed'
      if (!decision || decision.outcome || !nonblank(action) || !nonblank(result) ||
          (status !== undefined && status !== 'unverified' && !verified) ||
          ((verified || evidence !== undefined) && !nonblank(evidence))) {
        decisions.push(null)
        continue
      }
      decision.outcome = { at, action, result, status, evidence }
      continue
    }
    if (d.kind !== 'decision' || typeof d.question !== 'string' || typeof d.choice !== 'string' || !nonblank(d.why) ||
        [d.task, d.alternatives, d.risk].some(v => v !== undefined && typeof v !== 'string') ||
        (d.decision_id !== undefined && (!nonblank(d.decision_id) || byId.has(d.decision_id))) ||
        (d.by !== undefined && (!['agent', 'user'].includes(d.by) || !d.decision_id || !d.question.trim() || !d.choice.trim()))) {
      decisions.push(null)
      continue
    }
    const decision: AutoDecision = { ...d, outcome: undefined }
    decisions.push(decision)
    if (decision.decision_id) byId.set(decision.decision_id, decision)
  }
  return decisions
}

const DECISION_PREVIEW = 5
const decisionStates = {
  failed: { mark: '✗', tone: 'critical', order: 0 },
  pending: { mark: '○', tone: 'caution', order: 1 },
  unverified: { mark: '?', tone: 'caution', order: 2 },
  succeeded: { mark: '✓', tone: 'positive', order: 4 },
} as const

const decisionHistory = (auto: AutoGoal) => {
  const actors = { Agent: 0, User: 0, Unattributed: 0 }
  const counts = { succeeded: 0, failed: 0, pending: 0, unverified: 0 }
  const rows = auto.decisions.flatMap((d, index) => {
    if (!d) return []
    const actor = d.by === 'agent' ? 'Agent' : d.by === 'user' ? 'User' : 'Unattributed'
    const pending = !d.outcome && d.by && auto.state.status === 'active'
    const status = d.outcome?.status ?? (pending ? 'pending' : 'unverified')
    actors[actor]++
    counts[status]++
    const { mark, tone, order } = decisionStates[status]
    const priority = status === 'succeeded' && d.risk?.trim() ? 3 : order
    return [{ d, index, actor, status, mark, tone, priority }]
  })
  const totals = (values: Record<string, number>) => Object.entries(values)
    .filter(([, count]) => count > 0).map(([name, count]) => `${count} ${name}`).join(' · ')
  return {
    rows: rows.sort((a, b) => a.priority - b.priority),
    actors: totals(actors), outcomes: totals(counts),
    corrupt: auto.decisions.length - rows.length,
  }
}

// Queued tasks in the order they will start: ready before waiting on a dependency, then higher priority,
// then first queued; tasks without a runner yet go last.
const startOrder = (a: Task, b: Task) => {
  const rank = (t: Task) => [t.status === 'pending' ? 2 : t.status.includes('waiting for') ? 1 : 0, -t.priority, t.queuedMs]
  const [x, y] = [rank(a), rank(b)]
  return x[0]! - y[0]! || x[1]! - y[1]! || x[2]! - y[2]!
}
// A rerun is the same work again. As in a CI retry, the newest attempt decides how that work stands and the earlier
// ones are history. The runner records the link (`--retry-of`), across names and runs; tasks from before it was
// recorded fall back to the `x`, `x-r2`, `x-r3` naming inside one run.
const attemptOf = (id: string) => {
  const m = /^(.+)-r(\d+)$/.exec(id)
  return { work: m ? m[1]! : id, round: m ? Number(m[2]) : 1 }
}
const lineage = (runs: Run[]) => {
  const byKey = new Map<string, Task>(runs.flatMap(r => r.tasks.map(t => [`${r.name}/${t.id}`, t] as const)))
  const runOf = new Map(runs.flatMap(r => r.tasks.map(t => [t, r.name] as const)))
  // `seen` stops at a link that loops back, which hand-edited meta could hold.
  const trace = (t: Task, seen: Set<Task>): { work: string; round: number } => {
    const parent = byKey.get(t.retryOf)
    if (parent && !seen.has(parent)) {
      const up = trace(parent, seen.add(parent))
      return { work: up.work, round: up.round + 1 }
    }
    const { work, round } = attemptOf(t.id)
    return { work: `${runOf.get(t)}/${work}`, round }
  }
  const workOf = new Map<Task, string>()
  const newest = new Map<string, { task: Task; round: number }>()
  for (const t of runs.flatMap(r => r.tasks)) {
    const { work, round } = trace(t, new Set([t]))
    workOf.set(t, work)
    const seen = newest.get(work)
    // A canceled attempt never replaces one that ran: canceling a rerun leaves the last real result standing.
    const isNewer = !seen
      || (isCanceled(seen.task) !== isCanceled(t) ? isCanceled(seen.task)
        : round !== seen.round ? round > seen.round
        : (t.startedMs || t.queuedMs) > (seen.task.startedMs || seen.task.queuedMs))
    if (isNewer) newest.set(work, { task: t, round })
  }
  const latest = new Set([...newest.values()].map(n => n.task))
  return { latest, newestOf: (t: Task) => newest.get(workOf.get(t)!)!.task }
}
type Lineage = ReturnType<typeof lineage>
const retriedAttempts = (tasks: Task[], attempts: Lineage) => tasks.filter(t => !attempts.latest.has(t) && isFinished(t))
// Something in the run still runs, or its newest work waits for a review or fixes.
const isOpen = (run: Run, attempts: Lineage) => run.tasks.some(t => isActive(t) || (attempts.latest.has(t) && needsAttention(t)))
// decision.md, written by Claude when only the user can decide: `Question:`, `Context:` (may run on several
// lines), `Options:` with one `- ` or `1. ` line each, `Recommend:`. A `Decided:` line closes it; the pane keeps it as history.
const parseDecision = (text: string): Decision | null => {
  if (text.trim() === '') return null
  const d: Decision = { question: '', context: '', options: [], recommend: '', decided: '' }
  let field = ''
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    const head = /^\W*(Question|Context|Options|Recommend|Decided)\W*:\s*(.*)$/i.exec(line)
    if (head) {
      field = head[1]!.toLowerCase()
      if (field === 'decided') d.decided = head[2]! || '?'
      else if (field !== 'options') d[field as 'question' | 'context' | 'recommend'] = head[2]!
      continue
    }
    if (line === '') continue
    if (field === 'options') d.options.push(line.replace(/^(?:[-*•]|\d+[.)])\s*/, ''))
    // Lines of CJK text join without a space, as they read in the file.
    else if (field === 'question' || field === 'context' || field === 'recommend')
      d[field] = d[field] === '' ? line : cells(d[field].at(-1)!) === 2 || cells(line[0]!) === 2 ? d[field] + line : `${d[field]} ${line}`
  }
  return d.question === '' ? null : d
}
type InboxItem = { key: string; task: Task; decision: Decision }
// What only the user can settle, newest attempt only: a question Claude handed over. Reviewed work is merged by
// Claude, not offered here. A rerun of the task replaces it, so an answered question leaves once Claude acts on it.
// Items the user hid (Hide) stay out, by the same id the sent record uses.
const itemId = (i: InboxItem) => `${i.key}|${i.decision.question}`
const HIDDEN = 'hidden'
const decisionsOf = (runs: Run[], sent: Record<string, string>): InboxItem[] =>
  runs
    .flatMap(r => r.tasks.flatMap(t => (t.decision ? [{ key: `${r.name}/${t.id}`, task: t, decision: t.decision }] : [])))
    .filter(i => sent[itemId(i)] !== HIDDEN)
const inboxOf = (runs: Run[], attempts: Lineage, sent: Record<string, string>): InboxItem[] =>
  decisionsOf(runs, sent).filter(i => i.decision.decided === '' && attempts.latest.has(i.task))
// Answered questions, from every attempt: a rerun does not erase what the user chose.
const decidedOf = (runs: Run[], sent: Record<string, string>) => decisionsOf(runs, sent).filter(i => i.decision.decided !== '')

// Pane sections inside a run, in display order; a task falls into the first whose test it passes.
const SECTIONS: [string, Tone, (t: Task) => boolean][] = [
  ['Running', 'running', isRunning],
  ['Queued', 'queued', isQueued],
  ['Failed', 'failed', isFailed],
  ['Needs fixes', 'needsFixes', needsFixes],
  ['Needs review', 'needsReview', needsReview],
  ['Canceled', 'plain', isCanceled],
  ['Done', 'done', () => true],
  // Filled from retriedAttempts, which needs the whole run; folded until opened.
  ['Retried', 'plain', () => false],
]
const sectionFor = (t: Task) => SECTIONS.find(([, , test]) => test(t))!
const mark = (t: Task) => (needsFixes(t) ? '!' : needsReview(t) ? '◇' : t.status === 'done' ? '✓' : isRunning(t) ? '…' : isFailed(t) ? '✗' : isCanceled(t) ? '⊘' : '○')

// A subagent's lifecycle: the engine reports `running`, `completed`, `failed`, `killed`, and its own
// waiting states. A waiting one is still active, so it stays in the pane.
const isAgentRunning = (a: Agent) => a.status === 'running'
const isAgentFinished = (a: Agent) => a.status === 'completed' || a.status === 'failed' || a.status === 'killed'
const isAgentActive = (a: Agent) => !isAgentFinished(a)
const agentMark = (a: Agent) => (a.status === 'completed' ? '✓' : isAgentRunning(a) ? '…' : a.status === 'failed' ? '✗' : a.status === 'killed' ? '⊘' : '○')
const agentTone = (a: Agent) => {
  if (a.status === 'completed') return 'done'
  if (isAgentRunning(a)) return 'running'
  if (a.status === 'failed') return 'failed'
  return isAgentActive(a) ? 'queued' : 'plain'
}
const countAgents = (as: Agent[]) => {
  const n = (test: (a: Agent) => boolean) => as.filter(test).length
  const extra = [[n(a => isAgentActive(a) && !isAgentRunning(a)), 'waiting'], [n(a => a.status === 'killed'), 'stopped']]
    .filter(([k]) => k)
    .map(([k, l]) => ` · ${k} ${l}`)
    .join('')
  return `${n(isAgentRunning)} running · ${n(a => a.status === 'completed')} done · ${n(a => a.status === 'failed')} failed${extra}`
}

// meta holds local "YYYY-MM-DD HH:MM:SS" from run-worker.sh
const parseTime = (s: string | undefined) => {
  if (!s) return 0
  const ms = new Date(s.trim().replace(' ', 'T')).getTime()
  return Number.isNaN(ms) ? 0 : ms
}

function parseCheckTiming(value: string | undefined): { waitMs: number; runMs: number } | null {
  if (!value) return null
  try {
    const timing = JSON.parse(value)
    if (timing === null || typeof timing !== 'object' || Array.isArray(timing)) return null
    const { wait_ms: waitMs, run_ms: runMs } = timing
    if (typeof waitMs !== 'number' || !Number.isFinite(waitMs) || waitMs < 0) return null
    if (typeof runMs !== 'number' || !Number.isFinite(runMs) || runMs < 0) return null
    return { waitMs, runMs }
  } catch {
    return null
  }
}

// A worktree branch named after its task (`muster/<id>`, muster.py's default) only repeats the id.
const branchNote = (t: Task) => (t.branch && t.branch !== `muster/${t.id}` ? ` · ⎇ ${t.branch}` : '')

const priceTone = (billing: string) => billing === 'metered' ? 'metered' : 'subscription'

const fmtTokens = (n: number) => (n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}k` : `${n}`)
// "$" is billed money (DeepSeek); "≈$" is the API-equivalent of a ChatGPT-subscription Codex run.
const fmtUsd = (usd: number, billing: string) => `${billing === 'metered' ? '$' : '≈$'}${usd < 0.01 ? usd.toFixed(4) : usd.toFixed(2)}`
const sumUsage = (tasks: Task[]) => {
  const us = tasks.map(t => t.usage).filter((u): u is Usage => u !== null)
  const tokens = us.reduce((a, u) => a + u.input + u.output, 0)
  const billed = us.filter(u => u.billing === 'metered').reduce((a, u) => a + (u.usd ?? 0), 0)
  const equiv = us.filter(u => u.billing !== 'metered').reduce((a, u) => a + (u.usd ?? 0), 0)
  const input = us.reduce((a, u) => a + u.input, 0)
  const cached = input > 0 ? Math.round((us.reduce((a, u) => a + u.cached, 0) / input) * 100) : null
  return { count: us.length, tokens, billed, equiv, cached }
}
// Below this cache hit rate the pane flags it: prompts that keep changing miss the cache and cost more.
const LOW_CACHED = 80
// Output tokens per second of model generation time (`usage.api_s`, excluding tool and `--check` time); when none of
// a worker's tasks carry `api_s`, falls back to worker runtime (`workerExitedMs - startedMs`) and then total wall time.
const tokPerSec = (tasks: Task[]) => {
  const api = tasks.filter(t => t.usage && typeof t.usage.api_s === 'number' && t.usage.api_s > 0)
  if (api.length > 0) {
    const secs = api.reduce((a, t) => a + t.usage!.api_s!, 0)
    return secs > 0 ? Math.round(api.reduce((a, t) => a + t.usage!.output, 0) / secs) : null
  }
  const timed = tasks
    .map(t => ({
      t,
      secs: !t.usage || t.startedMs <= 0
        ? 0
        : t.workerExitedMs > t.startedMs
          ? (t.workerExitedMs - t.startedMs) / 1000
          : t.finishedMs > t.startedMs
            ? (t.finishedMs - t.startedMs) / 1000
            : 0,
    }))
    .filter(x => x.secs > 0)
  const secs = timed.reduce((a, x) => a + x.secs, 0)
  return secs > 0 ? Math.round(timed.reduce((a, x) => a + x.t.usage!.output, 0) / secs) : null
}
// The session's split of tokens by worker, biggest first; past MAX_WORKERS the smallest merge into one row ('').
const MAX_WORKERS = 5
const workerShares = (tasks: Task[]) => {
  const rows = [...new Set(tasks.map(t => t.worker))]
    .map(worker => ({ worker, tasks: tasks.filter(t => t.worker === worker) }))
    .map(r => ({ ...r, tokens: sumUsage(r.tasks).tokens }))
    .filter(r => r.tokens > 0)
    .sort((a, b) => b.tokens - a.tokens)
  if (rows.length <= MAX_WORKERS) return rows
  const rest = rows.slice(MAX_WORKERS - 1)
  return [...rows.slice(0, MAX_WORKERS - 1), { worker: '', tasks: rest.flatMap(r => r.tasks), tokens: rest.reduce((a, r) => a + r.tokens, 0) }]
}
// A share bar, in cells of the Quota bar's width; thin horizontal lines keep adjacent rows from fusing vertically in terminals.
const shareBar = (cells: number) => {
  const halves = Math.max(1, Math.round(cells * 2))
  return '━'.repeat(halves >> 1) + (halves % 2 ? '╸' : '')
}

// A declaration belongs on the progress row. Only text after it can be a newer note.
const readNote = (lines: string[]) => {
  const measure = readPct(lines)
  const progress = (measure ? lines.slice(measure.line + 1) : lines).join('\n').trim()
  return { measure, progress }
}

// A single exec can print thousands of lines. Look back through codex messages, not command output.
const parseProgress = (log: string) => {
  const lines = log.split('\n')
  let end = lines.length
  let measure: ReturnType<typeof readPct> = null
  let progress = ''
  let lastCmd = ''
  for (let i = lines.length - 1; i >= 0 && (!measure || !lastCmd); i--) {
    const line = lines[i]!.trim()
    if (!measure && line === 'codex') {
      const note = readNote(lines.slice(i + 1, end))
      measure = note.measure
      if (!progress) progress = note.progress.split(/\n\s*\n/, 1)[0] ?? ''
    }
    if (line === 'codex' || line === 'exec' || line === 'user' || line.startsWith('hook:')) end = i
    if (lastCmd === '' && line === 'exec' && lines[i + 1]) {
      lastCmd = lines[i + 1]!
        .replace(/ in \/\S+$/, '')
        .replace(/^\/bin\/(z|ba)?sh -lc (['"])(.*?)\2?$/, '$3')
        .trim()
    }
  }
  // Some workers emit plain progress lines without codex message headers.
  if (!measure && end > 0) measure = readPct(lines.slice(0, end))
  return { measure, progress: progress.replace(/[`*]/g, '').replace(/\s+/g, ' ').slice(0, 300), lastCmd: lastCmd.slice(0, 200) }
}

// An agy worker's stream: its text arrives as deltas per step, a tool call as a `tool` step with named parameters.
type AgyStep = { step_index?: number; step_type?: string; text_delta?: string; tool_name?: string; tool_info?: { parameters?: Record<string, unknown> } }
const agySteps = (stream: string) =>
  stream.split('\n').slice(-2000).flatMap(line => {
    if (!line.includes('"step_update"')) return []
    try {
      const step = (JSON.parse(line) as { step_update?: AgyStep }).step_update
      return step ? [step] : []
    } catch {
      return []
    }
  })
// Each agent_response step's text, deltas joined, oldest first.
const agyTexts = (steps: AgyStep[]) => {
  const texts = new Map<number, string>()
  for (const s of steps) if (s.step_type === 'agent_response' && s.text_delta) texts.set(s.step_index ?? -1, (texts.get(s.step_index ?? -1) ?? '') + s.text_delta)
  return [...texts.values()]
}
const parseAgy = (stream: string) => {
  const steps = agySteps(stream)
  const tool = steps.filter(s => s.step_type === 'tool' && s.tool_name && s.tool_name !== 'update_steps').at(-1)
  const arg = Object.values(tool?.tool_info?.parameters ?? {}).find(v => typeof v === 'string' && v !== '')
  const latest = agyTexts(steps).filter(t => t.trim()).at(-1) ?? ''
  const { progress } = readNote(latest.split('\n'))
  const lastCmd = tool ? `${tool.tool_name} ${typeof arg === 'string' ? arg : ''}`.trim() : ''
  return { progress: progress.replace(/[`*#]/g, '').replace(/\s+/g, ' ').slice(0, 300), lastCmd: lastCmd.replace(/\s+/g, ' ').slice(0, 200) }
}

// Structured checklist progress from an agy worker's `update_steps` tool calls, preferring whichever of `update_steps`
// or a text `Progress:` line came later in the stream.
const readAgyPct = (stream: string): { pct: number; text: string; step: string } | null => {
  const steps = agySteps(stream)
  let checklist: { idx: number; measure: { pct: number; text: string; step: string } } | null = null
  for (let i = steps.length - 1; i >= 0; i--) {
    const s = steps[i]!
    if (s.step_type !== 'tool' || s.tool_name !== 'update_steps') continue
    const raw = s.tool_info?.parameters?.steps
    if (!Array.isArray(raw)) continue
    const items = raw.filter(
      (x): x is { status?: string; title?: string } =>
        Boolean(x && typeof x === 'object' && typeof (x as { title?: unknown }).title === 'string'),
    )
    if (items.length === 0) continue
    const done = items.filter(x => x.status === 'done' || x.status === 'skipped').length
    const pct = Math.round((done / items.length) * 100)
    const active = items
      .filter(x => x.status === 'in_progress')
      .map(x => (x.title ?? '').trim())
      .filter(Boolean)
    const step = active.join(' · ').replace(/[`*]/g, '').replace(/\s+/g, ' ').slice(0, 120)
    checklist = { idx: s.step_index ?? i, measure: { pct, text: `${done}/${items.length} (${pct}%)`, step } }
    break
  }
  const byStep = new Map<number, string>()
  for (let i = 0; i < steps.length; i++) {
    const s = steps[i]!
    if (s.step_type === 'agent_response' && s.text_delta) {
      const k = s.step_index ?? i
      byStep.set(k, (byStep.get(k) ?? '') + s.text_delta)
    }
  }
  let textPct: { idx: number; measure: { pct: number; text: string; step: string } } | null = null
  for (const [idx, text] of [...byStep.entries()].reverse()) {
    const m = readPct(text.split('\n'))
    if (m) {
      textPct = { idx, measure: m }
      break
    }
  }
  if (checklist && textPct) return textPct.idx > checklist.idx ? textPct.measure : checklist.measure
  return checklist?.measure ?? textPct?.measure ?? null
}

// Tool calls and thinking events can put thousands of lines between progress reports.
const parseClaude = (stream: string) => {
  let progress = ''
  let lastCmd = ''
  let measure: ReturnType<typeof readPct> = null
  const lines = stream.split('\n')
  for (let i = lines.length - 1; i >= 0 && (!measure || !lastCmd); i--) {
    const line = lines[i]!
    if (!/"type"\s*:\s*"assistant"/.test(line)) continue
    let ev: { type?: string; message?: { content?: { type: string; text?: string; name?: string; input?: Record<string, unknown> }[] } }
    try {
      ev = JSON.parse(line)
    } catch {
      continue
    }
    if (ev.type !== 'assistant' || !Array.isArray(ev.message?.content)) continue
    for (const c of [...ev.message.content].reverse()) {
      if (!measure && c?.type === 'text' && typeof c.text === 'string') {
        const note = readNote(c.text.split('\n'))
        measure = note.measure
        if (!progress) progress = note.progress
      }
      if (lastCmd === '' && c?.type === 'tool_use') {
        const input = c.input ?? {}
        const arg = input.command ?? input.file_path ?? input.pattern ?? input.description ?? input.prompt ?? ''
        lastCmd = c.name === 'Bash' ? String(arg) : `${c.name} ${String(arg)}`.trim()
      }
    }
  }
  return { measure, progress: progress.replace(/[`*#]/g, '').replace(/\s+/g, ' ').slice(0, 300), lastCmd: lastCmd.replace(/\s+/g, ' ').slice(0, 200) }
}

// The latest tool call of a subagent as the pane shows it: a Bash command alone, anything else with its tool
// name and most telling argument. A tool with no such argument still shows its name.
const callText = (e: Record<string, unknown>) => {
  const arg = [e.command, e.file_path, e.pattern, e.description, e.prompt, e.url, e.query].find(v => typeof v === 'string' && v !== '')
  const tool = typeof e.tool === 'string' ? e.tool : ''
  const text = typeof arg !== 'string' ? tool : tool === 'Bash' ? arg : `${tool} ${arg}`
  return text.replace(/\s+/g, ' ').trim().slice(0, 200)
}

// Progress the worker declared on its own line: "Progress: 45%" or "Progress: 12/40", optionally followed by the step
// it starts now ("Progress: 4/5 run the iOS tests"). Any other number in a log belongs to a command's output (`df`
// printed 1% for a task half done), so it is not read as the task's progress.
const readPct = (lines: string[]) => {
  for (let i = lines.length - 1; i >= 0; i--) {
    const at = /^\s*progress:\s*(?:(\d{1,3})%|(\d{1,6})\s*\/\s*(\d{1,6}))(?:\s*[·:\-–—]?\s+(.*?))?\s*$/i.exec(lines[i]!)
    if (!at) continue
    const step = (at[4] ?? '').replace(/[`*]/g, '').slice(0, 120)
    if (at[1] !== undefined && Number(at[1]) <= 100) return { pct: Number(at[1]), text: `${Number(at[1])}%`, step, line: i }
    const [done, total] = [Number(at[2]), Number(at[3])]
    // 0/N counts only with a step: it names the first one.
    if ((done > 0 || step !== '') && total > 0 && done <= total) return { pct: Math.round((done / total) * 100), text: `${done}/${total} (${Math.round((done / total) * 100)}%)`, step, line: i }
  }
  return null
}

const fmtEta = (ms: number) => {
  const m = Math.ceil(ms / 60000)
  return m < 1 ? '~<1m' : m < 60 ? `~${m}m` : `~${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}m`
}

// Why a failed task died: the log's last line that looks like an error. A failed codex task leaves
// result.md empty, so this is the only reason there is.
const failureLine = (log: string) =>
  (log
    .split('\n')
    .map(l => l.trim())
    .filter(l => l !== '' && !l.startsWith('hook:'))
    .reverse()
    .find(l => /error|fail|panic/i.test(l)) ?? ''
  )
    .replace(/^\d{4}-\d\d-\d\dT[\d:.]+Z\s+/, '')
    .replace(/[`*]/g, '')
    .replace(/\s+/g, ' ')
    .slice(0, 300)

const reportSummary = (report: string) => {
  // Skip headings and the routine DONE status, keeping concerns and blockers.
  const first = report.split('\n')
    .filter(line => !/^\s*#/.test(line) && !/^\W*Status\W*:\W*DONE\W*$/i.test(line))
    .map(line => line.replace(/^[>*\-\s]+/, '').trim())
    .find(Boolean) ?? ''
  return first
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1') // [report.md](/long/path) -> report.md
    .replace(/[`*]/g, '') // underscores stay: DONE_WITH_CONCERNS is a word, not emphasis
    .replace(/\s+/g, ' ')
    .trim()
}

// Older goals sometimes have prose under Decisions but no log. Notes are not counted as decisions.
const autoReport = (text: string) => {
  const sections = text.split(/^(?=#{1,6}[ \t])/m)
  const notes = sections.find(s => /^#{1,6}[ \t]+(?:Decisions|\u51b3\u7b56)[ \t]*$/im.test(s))
  const result = sections.find(s => /^#{1,6}[ \t]+(?:Result|Outcome|\u7ed3\u679c)[ \t]*$/im.test(s))
  const body = result ?? sections.filter(s => s !== notes).join('\n')
  const summary = reportSummary(body) || (notes || result ? '' : body.trim().replace(/\s+/g, ' '))
  const decisionNotes = notes
    ? notes.replace(/^[^\n]*/, '').split(/^[ \t]*(?:[-*+] |\d+[.)] )/m)
      .map(note => note.replace(/[`*]/g, '').replace(/\s+/g, ' ').trim()).filter(Boolean)
    : []
  return { summary, decisionNotes }
}

// Detail rows wrap to a few lines instead of one: enough to read, not enough for one task to fill the pane.
const MAX_LINES = { progress: 3, command: 2, summary: 2 }
// Terminal cells a character takes: East Asian wide and full-width forms take two.
const cells = (ch: string) => {
  const c = ch.codePointAt(0) ?? 0
  return (c >= 0x1100 && c <= 0x115f) || (c >= 0x2e80 && c <= 0xa4cf) || (c >= 0xac00 && c <= 0xd7a3) ||
    (c >= 0xf900 && c <= 0xfaff) || (c >= 0xfe30 && c <= 0xfe4f) || (c >= 0xff00 && c <= 0xff60) ||
    (c >= 0xffe0 && c <= 0xffe6) || (c >= 0x1f300 && c <= 0x1faff) || (c >= 0x20000 && c <= 0x3fffd)
    ? 2
    : 1
}
const NO_LINE_START = '\u3002\uff0c\u3001\uff1b\uff1a\uff01\uff1f\uff09\u300d\u300f\u300b\u3011,.;:!?)'
const width = (text: string) => [...text].reduce((a, c) => a + cells(c), 0)
// Button labels for a decision's options: each choice's name, the text before a full-width colon or a `: ` (so 12:30 and URLs stay
// whole), when it fits one row; else "Option N". Names that repeat number every button.
const choiceNames = (options: string[], cols: number) => {
  const numbered = options.map((_, i) => `Option ${i + 1}`)
  const names = options.map((o, i) => {
    const name = o.split(/\uff1a|:\s/)[0]!.trim()
    return name !== o.trim() && name !== '' && width(name) + 8 <= cols ? name : numbered[i]!
  })
  return new Set(names).size < names.length ? numbered : names
}
// Packs buttons, each drawn as "[ label ]", into rows of `cols` cells after a 4-cell lead, two cells between them.
const buttonRows = <T,>(items: T[], label: (t: T) => string, cols: number) => {
  const rows: T[][] = []
  let used = cols
  for (const it of items) {
    const w = width(label(it)) + 4
    if (rows.length === 0 || used + 2 + w > cols) {
      rows.push([it])
      used = 4 + w
    } else {
      rows.at(-1)!.push(it)
      used += 2 + w
    }
  }
  return rows
}
// Splits text into lines of `width` cells, breaking at the last space when there is one; past `max` lines it
// keeps `max` and ends the last with "…".
const wrapCells = (text: string, cols: number, max: number) => {
  const w = Math.max(10, cols)
  const lines: string[] = []
  let line = ''
  for (const ch of text.trim()) {
    if (width(line) + cells(ch) > w) {
      // Break at a space only near the line's end; CJK text has few spaces, and an early one wastes the row.
      const space = line.lastIndexOf(' ')
      if (space > 0 && ch !== ' ' && width(line.slice(0, space)) >= w * 0.6) {
        lines.push(line.slice(0, space))
        line = line.slice(space + 1)
      } else if (NO_LINE_START.includes(ch) && [...line].length > 1) {
        // Closing punctuation never starts a line: the character before it moves down with it.
        lines.push([...line].slice(0, -1).join(''))
        line = [...line].at(-1)!
      } else {
        lines.push(line)
        line = ''
      }
      if (ch === ' ') continue
    }
    line += ch
  }
  if (line !== '') lines.push(line)
  if (lines.length <= max) return lines
  const kept = lines.slice(0, max)
  let last = kept[max - 1]!
  while (last !== '' && width(last) + 1 > w) last = [...last].slice(0, -1).join('')
  kept[max - 1] = `${last}…`
  return kept
}

// A codex log's header: the 8192 characters from its banner (MCP errors can precede it). No banner, no header,
// since the log also echoes the prompt.
const codexHeader = (text: string) => {
  const i = text.search(/^OpenAI Codex/m)
  return i < 0 ? '' : text.slice(i, i + 8192)
}

// The worker's model from its log while it runs: codex prints `model:` in its header, a claude worker names it
// in the stream's init event.
const liveModel = (text: string, isStream: boolean) => {
  if (!isStream) return /^model: (\S+)/m.exec(codexHeader(text))?.[1] ?? ''
  for (const line of text.split('\n', 200)) {
    if (!line.includes('"init"')) continue
    try {
      const o = JSON.parse(line) as { type?: string; subtype?: string; model?: unknown }
      if (o.type === 'system' && o.subtype === 'init' && typeof o.model === 'string') return o.model
    } catch {
      // not a JSON line
    }
  }
  return ''
}
const liveEffort = (text: string) => /^reasoning effort: (\S+)/m.exec(codexHeader(text))?.[1] ?? ''

const fmtElapsed = (ms: number) => {
  if (ms <= 0) return ''
  const s = Math.floor(ms / 1000)
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m${String(s % 60).padStart(2, '0')}s`
}

const autoTime = (ms: number) => {
  if (ms < 3600000) return fmtElapsed(ms).replace(/m00s$/, 'm') || '0s'
  return `${Math.floor(ms / 3600000)}h ${Math.floor(ms / 60000) % 60}m`
}
const autoTokens = (n: number) => fmtTokens(n).replace(/(\.\d)0M$/, '$1M').replace('.0M', 'M')
const limitTone = (n: number, max: number): Tone | undefined => n >= max ? 'critical' : n >= max * 0.8 ? 'caution' : undefined
const autoInfo = (auto: AutoGoal, runs: Run[], agents: Agent[], now: number) => {
  const s = auto.state
  const tasks = runs.flatMap(r => r.tasks).filter(t => t.session === s.session_id && t.goalId === s.id)
  const usage = sumUsage(tasks)
  const unknown = tasks.some(t => t.usageUnreadable)
  const partial = usage.count < tasks.length
  const priced = tasks.filter(t => t.usage && t.usage.usd !== null)
  const active = s.status === 'active'
  const [word, tone]: readonly [string, Tone] = s.status !== 'active' ? autoOutcomes[s.status]
    : s.last_cycle_kind === 'verified_wait' ? ['Waiting', 'waiting']
    : tasks.some(isActive) || agents.some(isAgentActive) ? ['Pursuing', 'auto'] : ['Idle', 'caution']
  const remaining = s.deadline_at * 1000 - now
  const duration = (s.deadline_at - s.started_at) * 1000
  const elapsed = autoTime((active ? now : s.ended_at * 1000) - s.started_at * 1000)
  const timeTone: Tone = !active ? 'inactive' : remaining <= 0 ? 'critical' : remaining < duration * 0.2 ? 'caution' : 'text'
  const taskTone = limitTone(s.tasks_started, s.max_tasks)
  const budgetTone = s.budget_tokens ? limitTone(usage.tokens, s.budget_tokens) : undefined
  return {
    word, tone, elapsed, active, timeTone, taskTone, usage,
    remaining: autoTime(remaining),
    prefixTone: remaining <= duration * 0.2 || taskTone || budgetTone ? 'caution' : 'auto',
    tokens: unknown ? 'unknown' : `${partial ? '≥' : ''}${autoTokens(usage.tokens)}`,
    tokenTone: budgetTone === 'critical' && !unknown ? 'critical' : unknown || partial ? 'caution' : budgetTone,
    partialCost: priced.length < tasks.length,
    metered: priced.some(t => t.usage?.billing === 'metered'),
    subscription: priced.some(t => t.usage?.billing !== 'metered'),
  } as const
}

const fmtShortDate = (epochSec: number) => {
  if (!epochSec) return ''
  const d = new Date(epochSec * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

const quotaBarParts = (leftPct: number) => {
  const halves = Math.max(0, Math.min(QUOTA_BAR * 2, Math.round((leftPct / 100) * QUOTA_BAR * 2)))
  const full = halves >> 1
  const half = halves % 2
  return {
    fill: '━'.repeat(full) + (half ? '╸' : ''),
    rest: '─'.repeat(QUOTA_BAR - full - half),
  }
}

const bottleneckWindow = (windows: WorkerWindow[]) =>
  windows.reduce<WorkerWindow | null>(
    (best, w) => (!best || w.left_percent < best.left_percent || (w.left_percent === best.left_percent && (w.resets_at || 0) > (best.resets_at || 0)) ? w : best),
    null,
  )

const windowOrder = (label: string) => label === '5h' ? 0 : label === '7d' ? 1 : 2

const fmtBalance = (balance: WorkerBalance) => {
  const prefix = balance.currency === 'CNY' ? '¥' : balance.currency === 'USD' ? '$' : `${balance.currency} `
  const amount = Math.abs(balance.total).toFixed(2)
  const sign = balance.total < 0 && amount !== '0.00' ? '-' : ''
  return `${sign}${prefix}${amount}`
}

const balanceTone = (balance: WorkerBalance) => (!balance.available || balance.total <= 0 ? 'critical' : balance.total < LOW_BALANCE ? 'caution' : 'positive')

// Pane title: the prompt's first line, minus heading marks and a leading "Task:" label (full-width colon too).
// Prompts should open with `# <short title>`; older ones drop straight into the rules block, so fall back to their
// first prose line, then to the task id (which is what those runs used to show alone).
const titleOf = (prompt: string, id: string) => {
  const lines = prompt.split('\n').filter(l => l.trim() !== '')
  const rules = lines.findIndex(l => /^Rules for this task\s*[:\uFF1A]\s*$/i.test(l))
  const first = (rules < 0 ? lines : lines.slice(0, rules))[0] ?? ''
  const title = first.replace(/^#+\s*/, '').replace(/^Task\s*[:\uFF1A]\s*/i, '').replace(/`/g, '').trim()
  return title.slice(0, 60) || id
}

// Newest released version (`vX.Y.Z` tags on GitHub) when it is above `local`, else ''.
export const newerRelease = (local: string, lsRemote: string) => {
  const parse = (v: string) => v.split('.').map(Number)
  const above = (a: number[], b: number[]) => {
    for (let i = 0; i < 3; i++) if ((a[i] ?? 0) !== (b[i] ?? 0)) return (a[i] ?? 0) > (b[i] ?? 0)
    return false
  }
  let best = parse(local)
  let found = ''
  for (const m of lsRemote.matchAll(/refs\/tags\/v(\d+\.\d+\.\d+)$/gm)) {
    if (above(parse(m[1]!), best)) [best, found] = [parse(m[1]!), m[1]!]
  }
  return found
}

const userOrigin = (origin: PromptOrigin) => origin?.kind === 'composer' || origin?.kind === 'bridge'
const revokedContext = 'Muster Auto is not active. Old Auto instructions and authority no longer apply. Do not continue or relaunch that goal.'
const startInstruction = 'Use the muster skill and follow its Auto rules for this user goal. Write the goal card, run muster.py auto start for this session, then continue the Auto loop only while that goal is active. The goal cannot override the safety gates.'
const alreadyActive = 'A goal is active. Run /muster-auto off first.'
const wakePrefix = 'Muster Auto goal '
const autoDecisionRule = (id: string) =>
  `Decide within scope. Use --goal-id ${id} for goal writes. Record material choices before acting with auto decide, using --by agent or --by user for explicit user choices only. Record actions with auto outcome --status and --evidence. Use unverified when evidence is missing. Write decision.md only for authorization and end blocked at a gate.`
const continueAuto = (s: AutoState) =>
  `${wakePrefix}${s.id}: run muster.py auto status ${s.session_id} --json. Only if this exact goal is still active, reconcile pending_decisions with task evidence without repeating actions, then continue the Auto loop or end the goal with a reason. ${autoDecisionRule(s.id)}`

const runAuto = async ($: EngineInterface, session: string, reason?: string, goalId?: string) => {
  const env = await $.process.hookEnv()
  if (!env.CLAUDE_PLUGIN_ROOT || !safeSession(session) || env.CLAUDE_CODE_SESSION_ID !== session)
    throw new Error('Missing plugin root or invalid session id')
  const config = await $.env.get('MUSTER_CONFIG')
  const args = reason ? ['end', session, 'stopped', '--reason', reason] : ['status', session]
  if (reason && goalId) args.push('--goal-id', goalId)
  const r = await $.process.run(['python3', `${env.CLAUDE_PLUGIN_ROOT}/skills/muster/muster.py`, 'auto', ...args], {
    env: config === undefined ? env : { ...env, MUSTER_CONFIG: config },
  })
  if (r.exitCode !== 0) throw new Error(r.stderr.trim() || r.stdout.trim() || `Python exited with status ${r.exitCode}`)
  return r.stdout.trim()
}

const openThemes = async ($: EngineInterface) => {
  await update($, themeAtom, ({ applied }) => ({ applied, preview: applied }))
  await $.ui.scroll({ in: PANE, to: 'start' }).catch(() => {})
  const { applied } = await read($, themeAtom)
  void $.ui.focus({ requestId: PANE, key: `theme:${applied}` }).catch(() => {})
}
const cancelTheme = ($: EngineInterface) =>
  update($, themeAtom, state => state.preview ? { applied: state.applied, preview: null } : state)

export const register: Register = on => {
  let catalog = themeCatalog()
  const currentColors = (state: ThemeState) => catalog.get(state.preview ?? state.applied) ?? themes.default
  let updateChecked = false
  let primed = false
  const opened = new Set<string>()
  // Each subagent's latest tool call, by `agentId`, for the pane. In memory: a reload starts them blank until
  // the agent calls a tool again. Never stored, so a busy fleet costs no state writes.
  const agentActs = new Map<string, string>()

  // runsAtom lags by up to POLL_MS; the Stop hook refreshes it so a review.md written just before the turn ended counts.
  let refreshRuns = async () => {}
  let readAuto = async (_session: string, _details = false): Promise<AutoGoal | null> => null
  let stopAuto = async (_reason: string, _explicit: boolean, _goal?: string) => ''
  let activationIssue = async (_session: string) => ''
  let refreshWorkers = async (_force = false) => {}
  let stickyOff = async (_session: string) => false
  let lastSaid = ''
  let sessionId = ''
  let turn: { id: string; session: string; goal: string; waiting: boolean; queued: boolean; blocked: boolean } | undefined
  let revoked = ''
  let revokeNext = ''
  let pendingStart: { session: string; text: string } | undefined
  let revoking: Promise<string> | undefined
  let wake: { id: string; cycle: string; tasks: number; accepted: number; count: number; pending: string } | undefined
  const activeId = (auto: AutoGoal | null) =>
    auto?.state.status === 'active' && auto.state.id !== revoked && !revoking ? auto.state.id : ''
  // Scope before grouping retries so an unrelated attempt cannot hide work or inherit Auto authority.
  const reminderRuns = (runs: Run[], session: string, goal: string) =>
    runs.map(r => ({ ...r, tasks: r.tasks.filter(t => t.session === session && !t.autoRefused && t.goalId === goal) }))

  on('session.start', async ($, e, next) => {
    // A refused registration must not end this hook here: the poller and the pane hooks below would never be set up.
    const commands: CommandSpec[] = [
      { name: 'muster-panel', description: 'Open the Muster pane' },
      { name: 'muster-theme', description: 'Preview or apply a Muster theme for this session', argumentHint: '[name]', immediate: true },
      { name: 'muster-auto', description: 'Start, inspect or stop a Muster Auto goal', argumentHint: '<goal> | status | off', immediate: true },
      { name: 'muster-stats', description: 'Open Muster stats' },
    ]
    for (const command of commands) await $.command.register(command).catch(() => {})
    const home = (await $.env.get('HOME')) ?? ''
    // runsDir comes from ~/.muster/config.json (MUSTER_CONFIG overrides the path); default ~/.muster/runs.
    const expand = (p: string) => p.replace(/^~(?=\/|$)/, home)
    const configPath = expand((await $.env.get('MUSTER_CONFIG')) ?? '~/.muster/config.json')
    const config: { runsDir?: string; theme?: unknown; themes?: unknown } = await $.fs
      .read(configPath)
      // `//` comments allowed, stripped outside strings: same pattern as JSON_COMMENT in muster.py.
      .then(
        t =>
          JSON.parse((typeof t === 'string' ? t : '{}').replace(/"(?:\\.|[^"\\\n])*"|\/\/[^\n]*/g, m => (m[0] === '"' ? m : ''))) ?? {},
        () => ({}),
      )
      .catch(() => ({}))
    catalog = themeCatalog(config.themes)
    const applied = typeof config.theme === 'string' && catalog.has(config.theme) ? config.theme : 'default'
    await update($, themeAtom, () => ({ applied, preview: null }))
    const root = expand(config.runsDir ?? '~/.muster/runs')
    // Runs are bound to the session that dispatched them (muster.py records it).
    // Unknown session id: show everything, as before.
    const isMine = (run: Run) => !sessionId || run.tasks.some(t => t.session === sessionId)

    const readText = (path: string) => $.fs.read(path).then(t => (typeof t === 'string' ? t : ''), () => '')

    const reported = new Set<string>()
    activationIssue = async session => {
      if (!safeSession(session) || (await $.process.hookEnv()).CLAUDE_CODE_SESSION_ID !== session)
        return 'Muster Auto needs a valid CLAUDE_CODE_SESSION_ID for this session.'
      if ((await readAuto(session))?.state.status === 'active' || pendingStart?.session === session) return alreadyActive
      return ''
    }
    readAuto = async (session, details = false) => {
      if (!safeSession(session)) return null
      const dir = `${root}/.auto-${session}`
      const raw = await readText(`${dir}/state.json`)
      if (!raw && !await $.fs.exists(dir)) return null
      const state = parseAutoState(raw, session)
      const goal = state ? await readText(`${dir}/goal.md`) : ''
      if (!state || !goal.trim()) {
        const file = `${dir}/${state ? 'goal.md' : 'state.json'}`
        if (!reported.has(file)) {
          reported.add(file)
          $.ui.toast(`Muster Auto: missing or invalid ${file}`)
        }
        return null
      }
      const [log, summary] = details
        ? await Promise.all([readText(`${dir}/decisions.jsonl`), readText(`${dir}/summary.md`)])
        : ['', '']
      const path = `${dir.startsWith('/') ? dir : e.cwd + '/' + dir}/goal.md`
      const decisions = parseAutoDecisions(log, state.id)
      const report = autoReport(state.status === 'active' ? '' : summary)
      return { state, path, title: titleOf(goal, state.id), decisions, ...report }
    }

    // Branch of a worktree or repo, read from .git without running git.
    const readBranch = async (cwd: string | undefined) => {
      if (!cwd) return ''
      const dotGit = await readText(`${cwd}/.git`)
      const gitDir = dotGit.startsWith('gitdir:') ? dotGit.slice(7).trim() : `${cwd}/.git`
      const head = (await readText(`${gitDir}/HEAD`)).trim()
      return head.startsWith('ref: refs/heads/') ? head.slice(16) : head.slice(0, 7)
    }

    // ETA from the progress rate: a reading has to move for 10s before it estimates, and a drop starts a new
    // phase. In memory only, so a reload just loses the estimate until progress moves again.
    const rates = new Map<string, { pct: number; at: number }>()
    const etaOf = (key: string, pct: number, at: number) => {
      const prev = rates.get(key)
      if (!prev || pct < prev.pct) {
        rates.set(key, { pct, at })
        return 0
      }
      const dt = at - prev.at
      if (pct === 100 || dt < 10000 || pct === prev.pct) return 0
      rates.set(key, { pct, at })
      return (100 - pct) / ((pct - prev.pct) / dt)
    }

    const loadTasks = async (name: string): Promise<Task[]> => {
      // Task ids never start with a dot or underscore: folders like `.pagecache` are not tasks.
      const dirs = (await $.fs.list(`${root}/${name}`)).filter(d => d.kind === 'dir' && !/^[._]/.test(d.name)).map(d => d.name).sort()
      const tasks = await Promise.all(
        dirs.map(async (id): Promise<Task | null> => {
          const dir = `${root}/${name}/${id}`
          const [status, meta, result, prompt, usageText, ctxText, reviewText, decisionText] = await Promise.all([
            readText(`${dir}/status`),
            readText(`${dir}/meta`),
            readText(`${dir}/result.md`),
            readText(`${dir}/prompt.md`),
            readText(`${dir}/usage`),
            readText(`${dir}/ctx`),
            readText(`${dir}/review.md`),
            readText(`${dir}/decision.md`),
          ])
          // A folder with none of these is not a task, e.g. notes Claude saved in the run folder.
          if (!status && !meta && !prompt) return null
          let usage: Usage | null = null
          try {
            usage = usageText ? (JSON.parse(usageText) as Usage) : null
            if (usage !== null && (!Number.isFinite(usage.input) || !Number.isFinite(usage.output) ||
                (usage.usd !== null && !Number.isFinite(usage.usd)))) usage = null
          } catch {
            usage = null
          }
          const kv = Object.fromEntries(
            meta.split('\n').filter(l => l.includes('=')).map(l => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1)]),
          )
          const tidy = reportSummary(result)
          const branch = await readBranch(kv.cwd)
          // A runner that died without writing its final status (killed, crashed, machine slept) leaves `running`
          // behind; muster.py records its pid, so a dead pid means the task is lost, not running.
          const pid = Number(kv.pid ?? 0)
          const isOrphan =
            /^(running|queued)/.test(status.trim()) &&
            pid > 0 &&
            (await $.process.run(['kill', '-0', String(pid)], { timeoutMs: 2000 }).then(r => r.exitCode !== 0, () => false))
          const isLive = status.trim() === 'running' && !isOrphan
          let ctx: TaskCtx | null = null
          try {
            const raw = ctxText ? (JSON.parse(ctxText) as Partial<TaskCtx>) : null
            if (raw && typeof raw.now === 'number' && typeof raw.peak === 'number' && (raw.now > 0 || raw.peak > 0)) {
              const win = typeof raw.window === 'number' && raw.window > 0 ? raw.window : null
              ctx = { now: raw.now, peak: raw.peak, window: win }
            }
          } catch {
            ctx = null
          }
          const usageWin = usage !== null && typeof usage.ctx_window === 'number' && usage.ctx_window > 0 ? usage.ctx_window : null
          if (!isLive) {
            if (ctx === null && usage !== null && typeof usage.ctx_peak === 'number' && usage.ctx_peak > 0) {
              ctx = { now: usage.ctx_peak, peak: usage.ctx_peak, window: usageWin }
            } else if (ctx !== null && ctx.window === null && usageWin !== null) {
              ctx = { ...ctx, window: usageWin }
            }
          }
          // shortcut: reads the whole log each poll while running; switch to a tail read if logs grow past a few MB.
          // meta's `type` is the worker kind muster.py ran: claude and agy write stream.jsonl, codex a plain log.
          const isStream = kv.type === 'claude' || kv.type === 'agy'
          const liveFile = `${dir}/${isStream ? 'stream.jsonl' : 'log.txt'}`
          const liveText = isLive ? await readText(liveFile) : ''
          const live = !isLive
            ? { progress: '', lastCmd: '', measure: null }
            : kv.type === 'claude'
              ? parseClaude(liveText)
              : kv.type === 'agy'
                ? { ...parseAgy(liveText), measure: readAgyPct(liveText) }
                : parseProgress(liveText)
          const { measure } = live
          const etaMs = measure === null ? 0 : etaOf(`${name}/${id}`, measure.pct, Date.now())
          const logMs = isLive ? ((await $.fs.stat(liveFile).catch(() => undefined))?.mtimeMs ?? 0) : 0
          // muster.py records why in meta (`last_error`); older runs: result.md says why, or the log's error line.
          const failed = isOrphan || status.trim().startsWith('failed')
          const reason = !failed ? '' : (kv.last_error ?? '') || (tidy === '' ? failureLine(await readText(`${dir}/log.txt`)) : '')
          // A done task whose diff muster recorded counts as reviewed once review.md approves that same diff: its
          // `Verdict:` line and meta's `changes_sha256`, so a review of an earlier diff does not count. Older tasks
          // (no `changes` in meta) show no review state.
          // The last `Verdict:` line counts, so a quoted or earlier approval cannot outvote a later "Needs fixes".
          const verdict = ([...reviewText.matchAll(/^\W*Verdict\W*:\W*(.*?)\W*$/gim)].at(-1)?.[1] ?? '').toLowerCase()
          const coversDiff = !kv.changes_sha256 || reviewText.includes(kv.changes_sha256)
          const approved = (verdict === 'approved' || verdict === 'user override') && coversDiff
          const fixes = verdict === 'needs fixes' && coversDiff
          // A task that changed nothing was a read-only review: its verdict is about what it read, and the review is done.
          const readOnly = kv.changes?.startsWith('0 files') ?? false
          const review = status.trim() !== 'done' || kv.changes === undefined ? '' : approved || (fixes && readOnly) ? 'reviewed' : fixes ? 'needs fixes' : 'needs review'
          // Claude's one-line account of the change in review.md (`Summary:`), in the user's language.
          const reviewSummary = /^\W*Summary\W*:\s*(.+)$/im.exec(reviewText)?.[1]?.trim() ?? ''
          // After the worker exits its log goes quiet on purpose; meta says what the runner is doing instead.
          const phase = !isLive ? '' : kv.check_started ? 'running done check' : kv.check_waiting ? 'waiting for done check' : kv.worker_exited ? 'saving results' : ''
          return {
            id,
            review,
            branch,
            session: kv.session ?? '',
            goalId: kv.goal_id ?? '',
            autoRefused: kv.failure === 'auto_limit' || status.startsWith('failed: refused, auto '),
            title: titleOf(prompt, id),
            // A queued task has no `worker` yet, only the `workers` it may start on.
            worker: kv.worker ?? (kv.workers ? kv.workers.split(',').join('|') : '?'),
            // meta once the worker is done (muster.py reads it from the log head); while it runs, the log itself.
            model: [kv.model ?? usage?.model ?? liveModel(liveText, isStream), kv.effort ?? liveEffort(liveText)].filter(Boolean).join(' '),
            status: isOrphan ? 'failed: lost (runner exited without a final status)' : status.trim() || 'pending',
            startedMs: parseTime(kv.started),
            queuedMs: parseTime(kv.queued),
            after: (kv.after ?? '').split(',').filter(Boolean),
            priority: Number(kv.priority ?? 0) || 0,
            retryOf: kv.retry_of ?? '',
            workerExitedMs: parseTime(kv.worker_exited),
            finishedMs: parseTime(kv.finished),
            summary: (reviewSummary || tidy).slice(0, 400),
            decision: parseDecision(decisionText),
            reason,
            logPath: failed ? (kv.log_path ?? '') : '',
            usage,
            usageUnreadable: !!kv.goal_id && !usage && (!!usageText || await $.fs.exists(`${dir}/usage`)),
            ctx,
            progress: kv.type === 'agy' && measure?.step ? '' : live.progress,
            lastCmd: live.lastCmd,
            pct: measure?.pct ?? null,
            pctText: measure?.text ?? '',
            step: measure?.step ?? '',
            etaMs,
            logMs,
            phase,
            phaseMs: phase === '' ? 0 : parseTime(kv.check_started ?? kv.check_waiting ?? kv.worker_exited),
            checkTiming: parseCheckTiming(kv.check_timing),
          }
        }),
      )
      return tasks.filter((t): t is Task => t !== null)
    }

    // Any session may launch a task into any run, so a run belongs to every session that owns one of its tasks.
    // A task's session never changes: each task dir's meta is read once and kept.
    const sessionOf = new Map<string, string>()
    const runSessions = async (name: string) => {
      const dirs = (await $.fs.list(`${root}/${name}`).catch(() => [])).filter(d => d.kind === 'dir' && !/^[._]/.test(d.name))
      const out = new Set<string>()
      for (const d of dirs) {
        const key = `${name}/${d.name}`
        let owner = sessionOf.get(key)
        if (owner === undefined) {
          // The runner makes a task dir before it writes meta; cache only once a meta has been read.
          const meta = await readText(`${root}/${key}/meta`)
          if (!meta) continue
          owner = /^session=(.*)$/m.exec(meta)?.[1] ?? ''
          sessionOf.set(key, owner)
        }
        out.add(owner)
      }
      return out
    }
    // The pane keeps every run of this session: the session line on top sums them all.
    const loadRuns = async (): Promise<Run[]> => {
      if (!(await $.fs.exists(root))) return []
      const names = (await $.fs.list(root)).filter(r => r.kind === 'dir' && !r.name.startsWith('.')).map(r => r.name).sort().reverse()
      const mine: string[] = []
      for (const name of names) {
        if (!sessionId || (await runSessions(name)).has(sessionId)) mine.push(name)
      }
      return Promise.all(mine.reverse().map(async name => ({ name, tasks: await loadTasks(name).catch(() => []) })))
    }

    let finishedSeen = -1
    let checking = false
    const checkWorktrees = async () => {
      if (checking || !sessionId) return
      checking = true
      try {
        const env = await $.process.hookEnv()
        if (!env.CLAUDE_PLUGIN_ROOT) return
        const config = await $.env.get('MUSTER_CONFIG')
        const r = await $.process.run(['python3', `${env.CLAUDE_PLUGIN_ROOT}/skills/muster/muster.py`, 'worktrees', sessionId], {
          env: config === undefined ? env : { ...env, MUSTER_CONFIG: config }, timeoutMs: 120_000,
        })
        if (r.exitCode !== 0 || r.isStdoutTruncated) return
        const view = JSON.parse(r.stdout) as { version?: number; worktrees?: Worktree[]; disk?: Disk | null }
        if (view?.version !== 1 || !Array.isArray(view.worktrees)) return
        const checkedMs = await $.clock.now()
        await update($, worktreesAtom, () => ({ checkedMs, items: view.worktrees!, disk: view.disk ?? null }))
      } catch {
        // A failed check keeps the last one; the next finish or timer tries again.
      } finally {
        checking = false
      }
    }

    let workersActive = false
    let checkingWorkers = false
    let lastForceMs = -Infinity
    const checkWorkers = async (force = false) => {
      workersActive = true
      if (checkingWorkers) return
      checkingWorkers = true
      try {
        const nowMs = await $.clock.now()
        if (force && nowMs - lastForceMs < WORKERS_MIN_REFRESH_MS) return
        if (force) {
          lastForceMs = nowMs
          await update($, workersAtom, old => (old ? { ...old, refreshing: true } : old))
        }
        const env = await $.process.hookEnv()
        if (!env.CLAUDE_PLUGIN_ROOT) return
        const config = await $.env.get('MUSTER_CONFIG')
        const argv = ['python3', `${env.CLAUDE_PLUGIN_ROOT}/skills/muster/muster.py`, 'workers', '--json', ...(force ? ['--refresh'] : [])]
        const r = await $.process.run(argv, {
          env: config === undefined ? env : { ...env, MUSTER_CONFIG: config }, timeoutMs: 30_000,
        })
        if (r.exitCode !== 0 || r.isStdoutTruncated) return
        const view = JSON.parse(r.stdout) as { version?: number; checked_at?: number; workers?: WorkerQuota[] }
        if (view?.version !== 1 || !Array.isArray(view.workers)) return
        const checkedMs = typeof view.checked_at === 'number' && view.checked_at > 0 ? Math.round(view.checked_at * 1000) : await $.clock.now()
        await update($, workersAtom, () => ({ checkedMs, refreshing: false, items: view.workers! }))
      } catch {
        // A failed check keeps the last one; the next timer or manual refresh tries again.
      } finally {
        checkingWorkers = false
        await update($, workersAtom, old => (old?.refreshing ? { ...old, refreshing: false } : old)).catch(() => {})
      }
    }

    const poll = async () => {
      // Re-read each poll: /clear and resume move the session to a new id.
      const session = await $.session.id().catch(() => '')
      if (session !== sessionId) {
        sessionId = session
        await update($, autoAtom, () => null)
      }
      const [runs, auto] = await Promise.all([loadRuns().catch(() => [] as Run[]), readAuto(session, true)])
      if (session !== sessionId) return
      await update($, autoAtom, () => auto?.state.status === 'active' && auto.state.id === revoked ? null : auto)
      // A run another session also launched into shows only this session's tasks, and ones whose meta is not written yet.
      const all = runs
        .map(r => (sessionId ? { ...r, tasks: r.tasks.filter(t => t.session === sessionId || t.session === '') } : r))
        .filter(isMine)
      const shown = [...all].reverse()
      await update($, runsAtom, () => shown)
      const settled = all.flatMap(r => r.tasks).filter(isFinished).length
      if (all.length > 0 && settled !== finishedSeen) {
        finishedSeen = settled
        void checkWorktrees()
        void checkWorkers(false)
      }

      // The session's own subagents, which the engine scopes to this session already.
      const agents = await $.agent.list().catch(() => [] as Agent[])
      await update($, agentsAtom, () => agents)
      // Drop calls of agents this session no longer lists, so a long session's map stays bounded.
      const listed = new Set(agents.map(a => a.id))
      for (const id of agentActs.keys()) if (!listed.has(id)) agentActs.delete(id)

      const key = (r: Run, t: Task) => `${r.name}/${t.id}`
      const finished = all.flatMap(r => r.tasks.filter(isFinished).map(t => key(r, t)))
      if (!primed) {
        // Tasks already finished before this session started do not toast.
        primed = true
        await update($, notifiedAtom, old => [...new Set([...old, ...finished])].slice(-500))
      } else {
        const seen = new Set(await read($, notifiedAtom))
        const fresh = all.flatMap(r => r.tasks.filter(t => isFinished(t) && !seen.has(key(r, t))).map(t => ({ r, t })))
        for (const { r, t } of fresh) $.ui.toast(`muster ${t.title} (${t.worker}): ${shownStatus(t)}`)
        if (fresh.length) await update($, notifiedAtom, old => [...old, ...fresh.map(({ r, t }) => key(r, t))].slice(-500))
      }

      if (sessionId !== '') await nudge(all, session, activeId(auto))

      const active = shown.filter(r => r.tasks.some(isActive))
      const unseen = active.filter(r => !opened.has(r.name))
      if (unseen.length) {
        for (const r of unseen) opened.add(r.name)
        void $.ui.open({ id: PANE, title: TITLE }).catch(() => {})
      }
    }
    const nudge = async (all: Run[], session: string, goal: string) => {
      const runs = reminderRuns(all, session, goal)
      const attempts = lineage(runs)
      const mine = runs.flatMap(r => r.tasks.map(t => ({ r, t })))
      const silent = mine.filter(({ t }) => isRunning(t) && t.phase === '' && t.logMs > 0)
      const waiting = mine.filter(({ t }) => attempts.latest.has(t) && (needsReview(t) || isFailed(t)) && t.finishedMs > 0)
      if (silent.length === 0 && waiting.length === 0) return
      const now = await $.clock.now()
      const sent = new Set(await read($, nudgedAtom))
      const notices: [string, string][] = []
      for (const { r, t } of silent) {
        if (now - t.logMs < STALL_MS) continue
        const round = Math.floor(Math.log2((now - t.logMs) / STALL_MS))
        const last =
          round >= 2 ? ' This is the third notice for this silence: unless you can name the command still running and why it takes this long, cancel it now.' : ''
        notices.push([
          `${r.name}/${t.id}@${t.logMs}#${round}`,
          `Muster: task ${r.name}/${t.id} ("${t.title}") on ${t.worker} has written nothing to its log for ${fmtElapsed(now - t.logMs)} (${t.logPath}). Read the log tail and check whether its process is still doing work. If a command you expect to take this long is running, say so in one line and leave it; otherwise cancel it with \`muster.py cancel\`${t.goalId ? ' and follow the Auto retry limits.' : ' and relaunch it or ask the user.'}${last}`,
        ])
      }
      for (const { r, t } of waiting) {
        if (now - t.finishedMs < WAITING_MS || now - t.finishedMs > WAITING_UNTIL_MS) continue
        notices.push([
          `${r.name}/${t.id}@done`,
          `Muster: task ${r.name}/${t.id} ("${t.title}") on ${t.worker} ended ${fmtElapsed(now - t.finishedMs)} ago (${t.review || t.status}) and is waiting for you. Handle it now as step 6 of the muster skill says: review it, launch its fix, or rerun it. Launch every \`muster.py run\` as its own Bash call with run_in_background, never detached, so its end reaches you.`,
        ])
      }
      const fresh = notices.filter(([key]) => !sent.has(key))
      if (fresh.length === 0) return
      await update($, nudgedAtom, old => [...old, ...fresh.map(([key]) => key)].slice(-500))
      if (activeId(await readAuto(session)) !== goal || session !== sessionId) return
      const lines = fresh.map(([, line]) => line)
      if (goal) lines.push(autoDecisionRule(goal))
      const text = `${lines.join('\n\n')}\n\nAnswer in the language the user writes in, not the language of this notice.`
      if (turn) turn.queued = true
      void $.prompt.submit({ text }).then(r => {
        if (r.drop !== undefined) $.ui.toast(`Muster reminder dropped: ${r.drop}`)
      }, error => $.ui.toast(`Muster reminder failed: ${error}`))
    }
    // No caller may see a rejected poll: an unhandled rejection from the 5s timer counts the plugin as runaway and the
    // engine unloads its module (commands and pane) for the rest of the session.
    refreshRuns = () => poll().catch(() => {})
    stopAuto = async (reason, explicit, goal) => {
      try {
        const session = await $.session.id()
        const auto = await readAuto(session)
        if (!explicit && (auto?.state.status !== 'active' || auto.state.id === revoked || (goal && goal !== auto.state.id))) return ''
        revoked = auto?.state.id ?? ''
        if (!explicit) revokeNext = session
        const text = await runAuto($, session, reason, auto?.state.id)
        const ended = await readAuto(session, true)
        if (session === sessionId) await update($, autoAtom, () => ended?.state.status === 'active' ? null : ended)
        return text || 'Muster Auto stopped.'
      } catch (error) {
        const text = `Muster Auto stop failed: ${error}`
        if (!explicit) $.ui.toast(text)
        return text
      }
    }
    refreshWorkers = checkWorkers
    stickyOff = session => $.fs.exists(`${root}/.off-${session}`).catch(() => false)

    // The band above the prompt replaced the status line; clear what an older version pinned.
    $.ui.status(undefined)
    $.clock.every(POLL_MS, () => void poll().catch(() => {}))
    $.clock.every(WORKTREES_MS, () => void checkWorktrees())
    $.clock.every(WORKERS_MS, () => {
      if (workersActive) void checkWorkers(false)
    })
    void poll().catch(() => {})

    return next(e)
  })

  // Stop arrives before the abort, without waiting for this hook. Invalidate the turn synchronously.
  const revoke = (reason: string, explicit = false) => {
    const interrupted = turn
    turn = undefined
    pendingStart = undefined
    wake = undefined
    if (revoking) return revoking
    revoking = stopAuto(reason, explicit, interrupted?.goal).finally(() => { revoking = undefined })
    return revoking
  }

  on('session.stop', async ($, e, next) => {
    const stopped = revoke('interrupted by user')
    const result = await next(e)
    await stopped
    return result
  })

  on('command.run', { command: 'muster-auto' }, async ($, e) => {
    if (!userOrigin(e.origin)) return { text: 'Only a user can run /muster-auto.' }
    const goal = e.args.trim()
    if (/^(off|stop)$/i.test(goal))
      return { text: await revoke('user ran /muster-auto off', true), context: [revokedContext] }
    const session = await $.session.id()
    try {
      if (!goal || /^status$/i.test(goal)) {
        await $.ui.open({ id: PANE, title: TITLE, focus: true })
        return { text: await runAuto($, session) }
      }
      const issue = await activationIssue(session)
      if (issue) return { text: issue }
      await $.ui.open({ id: PANE, title: TITLE })
      revokeNext = ''
      const start = { session, text: `${startInstruction}\n\nUser goal:\n${goal}` }
      pendingStart = start
      // The host refuses prompt.submit inside command.run. Release the command before starting the first turn.
      $.clock.after(0, async () => {
        try {
          if (await $.session.id() !== session || pendingStart !== start) return
          const auto = await readAuto(session)
          if (pendingStart !== start) return
          if (auto?.state.status === 'active') return $.ui.toast(alreadyActive)
          const result = await $.prompt.submit({ text: start.text })
          if (result.drop !== undefined) $.ui.toast(`Muster Auto dropped: ${result.drop}`)
        } catch (error) {
          $.ui.toast(`Muster Auto start failed: ${error}`)
        } finally {
          if (pendingStart === start) pendingStart = undefined
        }
      })
      return { text: 'Muster Auto goal queued.' }
    } catch (error) {
      return { text: `Muster Auto failed: ${error}` }
    }
  })

  on('turn.start', async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    const current = { id: e.turnId, session: '', goal: '', waiting: false, queued: false, blocked: false }
    turn = current
    current.session = await $.session.id()
    current.goal = activeId(await readAuto(current.session))
    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    const current = turn
    if (current && current.id !== e.turnId) return next(e)
    if (e.reason === 'aborted') await revoke('interrupted by user')
    const result = await next(e)
    if (!current || current !== turn || e.reason !== 'answer' || current.waiting || current.queued) return result
    const session = current.session
    const id = activeId(await readAuto(session))
    if (!id || (current.goal && current.goal !== id) || wake?.pending) return result

    await refreshRuns()
    const tasks = reminderRuns(await read($, runsAtom), session, id).flatMap(r => r.tasks)
    if (tasks.some(isActive) || (await read($, agentsAtom)).some(isAgentActive)) return result
    const auto = await readAuto(session)
    if (!auto || activeId(auto) !== id || await $.session.id() !== session || current !== turn || current.queued || wake?.pending) return result

    const s = auto.state
    const accepted = tasks.filter(isDone).length + s.acceptance_done
    const cycle = [s.cycle_at, s.last_cycle_kind, s.no_progress, s.tasks_started, accepted].join('/')
    if (!wake || wake.id !== id || s.tasks_started > wake.tasks || accepted > wake.accepted)
      wake = { id, cycle: '', tasks: s.tasks_started, accepted, count: 0, pending: '' }
    if (wake.cycle === cycle || wake.count >= 2) return result

    const sent = wake
    sent.cycle = cycle
    sent.count++
    sent.pending = continueAuto(s)
    void $.prompt.submit({ text: sent.pending }).then(r => {
      if (r.drop !== undefined) $.ui.toast(`Muster Auto wake-up dropped: ${r.drop}`)
    }, error => $.ui.toast(`Muster Auto wake-up failed: ${error}`)).finally(() => { sent.pending = '' })
    return result
  })

  // Stop is the only event with the session's background jobs and scheduled wakes.
  on('classic.Stop', async ($, e, next) => {
    const current = turn?.session === e.session_id ? turn : undefined
    const waitingForHost = !!(e.background_tasks?.length || e.session_crons?.length)
    const result = await next(e)
    if (current) current.waiting = waitingForHost || !!result.preventContinuation
    if (e.stop_hook_active || waitingForHost || result.preventContinuation) return result
    await refreshRuns()
    if (sessionId !== e.session_id) return result
    const auto = await readAuto(e.session_id)
    const id = activeId(auto)
    if (current && (current !== turn || (current.goal && current.goal !== id))) return result
    // The first turn can create the goal after turn.start.
    if (current && !current.goal) current.goal = id
    const runs = reminderRuns(await read($, runsAtom), e.session_id, id)
    if (id && runs.some(r => r.tasks.some(isActive))) return result
    const attempts = lineage(runs)
    const seen = new Set(await read($, remindedAtom))
    const waiting = runs
      .filter(r => !r.tasks.some(t => isActive(t) && t.status !== 'pending'))
      .flatMap(r => r.tasks
        .filter(t => attempts.latest.has(t) && needsAttention(t))
        .map(t => ({ key: `${r.name}/${t.id}`, review: t.review })))
      .filter(w => !seen.has(w.key))
    const blocks = result.block ? [result.block] : []
    if (waiting.length) {
      await update($, remindedAtom, old => [...old, ...waiting.map(w => w.key)].slice(-500))
      if (activeId(await readAuto(e.session_id)) !== id || e.session_id !== sessionId) return result
      const list = waiting.map(w => `- ${w.key}: ${w.review}`).join('\n')
      const rule = id ? 'Apply the Auto rules for this goal.' : "If one needs the user's decision, write its decision.md as step 6 says."
      blocks.push(`Muster: finished tasks from this session still wait for you:\n${list}\nFollow step 6 of the muster skill now: review each one and record review.md, or launch its fix. ${rule} Answer in the language the user writes in, not the language of this reminder. This reminder comes once per task.`)
    }
    if (auto && id && !current?.blocked && !current?.queued && !wake?.pending && activeId(auto) === id) {
      if (current) current.blocked = true
      blocks.push(continueAuto(auto.state))
    }
    return blocks.length ? { ...result, block: blocks.join('\n\n') } : result
  }).catch(($, e, next) => next(e))

  // Compaction can drop the user's "use muster" from the conversation; this session's tasks on disk still carry it.
  // `<runsDir>/.off-<session>`, written when the user turns muster off, keeps it from coming back.
  on('classic.SessionStart', async ($, e, next) => {
    const result = await next(e)
    if ((e.source !== 'compact' && e.source !== 'resume') || !e.session_id) return result
    // A reminder is not worth failing the session start over.
    const runs = await refreshRuns().then(() => read($, runsAtom)).catch(() => [] as Run[])
    if (sessionId !== e.session_id) return result
    const auto = await readAuto(e.session_id)
    if (!auto && (e.source === 'resume' || !runs.some(r => r.tasks.some(t => t.session === e.session_id)))) return result
    const off = await stickyOff(e.session_id)
    // The summary tends to retell the user in English, which pulled answers into English after a compaction.
    const said = e.source === 'resume' || lastSaid === '' ? '' : ` The user's last own message began: "${lastSaid}".`
    const texts = [
      `Answer in the language the user writes in, not the language of this summary, worker reports or muster's reminders.${said}`,
      ...(off || e.source === 'resume'
        ? []
        : ['Muster is active in this session: the user asked for it before the conversation was compacted. Keep routing implementation work through the muster skill as its "Staying on" section says, until the user says to stop.']),
    ]
    if (auto) texts.push(!off && activeId(auto)
      ? `Re-read ${auto.path} and follow the muster skill's Auto rules. ${continueAuto(auto.state)}`
      : revokedContext)
    return { ...result, additionalContext: [...(result.additionalContext ?? []), ...texts] }
  }).catch(($, e, next) => next(e))

  // Starting a batch ("/muster …", "muster: …") opens the pane too. Opened from the person's own prompt,
  // it is placed at any terminal width; without focus, so typing goes on in the prompt.
  on('prompt.submit', async ($, e, next) => {
    const typed = (e.text ?? '').trim()
    // shortcut: kept in memory, so a reload forgets it until the user's next message.
    // Only the person's own words: an inbox choice or a stall notice is a plugin's English, sent asUser or not.
    if (typed !== '' && !typed.startsWith('/') && e.origin?.kind !== 'plugin') lastSaid = typed.slice(0, 80)
    if (e.origin?.kind === 'plugin' && e.origin.name === PANE && e.text.startsWith(wakePrefix)) {
      const sent = wake
      const session = await $.session.id()
      if (!sent || sent.pending !== e.text || activeId(await readAuto(session)) !== sent.id || wake !== sent)
        return { drop: 'Muster Auto goal changed or ended.' }
    }
    if (userOrigin(e.origin) && /^muster\s+auto\s*:\s*\S/i.test(typed)) {
      const session = await $.session.id()
      const issue = await activationIssue(session)
      if (issue) return { drop: issue }
      await $.ui.open({ id: PANE, title: TITLE })
      revokeNext = ''
      return next({ ...e, context: [...(e.context ?? []), startInstruction] })
    }
    if (e.turnId && turn?.id === e.turnId && userOrigin(e.origin)) turn.queued = true
    if (/^\s*(\/muster(?!-(?:stats|auto)(?:\s|$))(:muster)?\b|muster\s*:)/i.test(e.text ?? '')) {
      void $.ui.open({ id: PANE, title: TITLE }).catch(() => {})
      void refreshWorkers(false)
      // Say when a newer release is out, once per session on first use; never waits on or fails the prompt.
      if (!updateChecked) {
        updateChecked = true
        void (async () => {
          const root = (await $.process.hookEnv()).CLAUDE_PLUGIN_ROOT
          if (!root) return
          const manifest = await $.fs.read(`${root}/.claude-plugin/plugin.json`)
          const local = String(JSON.parse(typeof manifest === 'string' ? manifest : '{}').version ?? '')
          const tags = await $.process.run(['git', 'ls-remote', '--tags', '--refs', 'https://github.com/jandyx/muster'], { timeoutMs: 10000 })
          const latest = local && tags.exitCode === 0 ? newerRelease(local, tags.stdout) : ''
          if (latest) $.ui.toast(`muster ${latest} is out (you have ${local}): claude plugin marketplace update muster && claude plugin update muster@muster`)
        })().catch(() => {})
      }
    }
    if (revokeNext && revokeNext === await $.session.id()) {
      revokeNext = ''
      return next({ ...e, context: [...(e.context ?? []), revokedContext] })
    }
    return next(e)
  }).catch(($, e, next) => next(e))

  // Remember each subagent's latest tool call for the pane; the main loop carries no agentId, so its calls stay
  // out. Best effort: bookkeeping must never stand in a tool call's way.
  on('tool.call', ($, e, next) => {
    if (e.agentId) {
      try {
        const text = callText(e as unknown as Record<string, unknown>)
        if (text !== '') agentActs.set(e.agentId, text)
      } catch {
        // A pane detail is not worth failing a call over.
      }
    }
    return next(e)
  }).catch(($, e, next) => next(e))

  on('command.run', { command: 'muster-stats' }, async $ => {
    await update($, statsAtom, () => ({ loading: true as const }))
    await $.ui.open({ id: 'muster-stats', title: 'Muster stats', focus: true })
    let stderr = ''
    let view: StatsView
    try {
      const env = await $.process.hookEnv()
      if (!env.CLAUDE_PLUGIN_ROOT) throw new Error('CLAUDE_PLUGIN_ROOT is unset')
      const config = await $.env.get('MUSTER_CONFIG')
      const report = await $.process.run(['python3', `${env.CLAUDE_PLUGIN_ROOT}/skills/muster/muster.py`, 'stats', '--json'], {
        env: config === undefined ? env : { ...env, MUSTER_CONFIG: config }, timeoutMs: 30000,
      })
      stderr = report.stderr.trim()
      if (report.exitCode !== 0) throw new Error(`Python exited with status ${report.exitCode}`)
      if (report.isStdoutTruncated) throw new Error('Python output was truncated')
      view = parseStats(report.stdout)
    } catch (error) {
      const reason = stderr || (error instanceof Error ? error.message : String(error))
      const text = `Muster stats failed: ${reason.split(/\r?\n/, 1)[0]}`
      await update($, statsAtom, () => ({ error: text }))
      return { text }
    }
    await update($, statsAtom, () => ({ view, tab: 0, range: 0 }))
    const range = view.ranges[0]!
    const metrics = range.metrics.map(([label, value]) => `${label}: ${value}`)
    return { text: [...metrics, range.usage, range.types, range.fun].filter(Boolean).join('\n') }
  })

  on('command.run', { command: 'muster-theme' }, async ($, e) => {
    const name = e.args.trim()
    const usage = `Usage: /muster-theme ${[...catalog.keys()].join(' | ')}`
    if (!name) {
      const opened = await $.ui.open({ id: PANE, title: TITLE, focus: true })
      if (!opened.isPlaced) return { text: usage }
      await openThemes($)
      return { text: `Muster theme: ${(await read($, themeAtom)).applied}. Preview in the pane.` }
    }
    if (!catalog.has(name)) return { text: usage }
    await update($, themeAtom, () => ({ applied: name, preview: null }))
    return { text: `Muster theme for this session: ${name}.` }
  })

  let focusedElement: string | undefined
  on('ui.focus', { component: 'Pane', requestId: PANE }, async ($, e, next) => {
    const result = await next(e)
    if (result.deny) return result
    focusedElement = e.element
    if (e.origin.kind === 'person' && e.element?.startsWith('theme:')) {
      const id = e.element.slice('theme:'.length)
      if (catalog.has(id)) await update($, themeAtom, old => old.preview ? { ...old, preview: id } : old)
    }
    return result
  }).catch(($, e, next) => next(e))

  on('ui.key', { component: 'Pane', requestId: PANE, key: ['up', 'down', 'return', 'escape'] }, async ($, e, next) => {
    const state = await read($, themeAtom)
    const change = themeKey(state, e, [...catalog.keys()], focusedElement)
    if (!change) return next(e)
    await update($, themeAtom, () => change)
    if (change.preview) void $.ui.focus({ requestId: PANE, key: `theme:${change.preview}` }).catch(() => {})
    return {}
  }).catch(($, e, next) => next(e))

  on('ui.close', { id: PANE }, async ($, e, next) => {
    await cancelTheme($)
    return next(e)
  }).catch(($, e, next) => next(e))

  on('command.run', { command: 'muster-panel' }, async $ => {
    // The command hands the pane the keyboard: ↑↓ scroll, Enter folds, Esc back to the prompt.
    await $.ui.open({ id: PANE, title: TITLE, focus: true })
    void refreshWorkers(false)
    // Same rows as text, so a session that cannot show the pane still gets the state in its own context.
    const runs = await read($, runsAtom)
    const agents = (await read($, agentsAtom)).filter(isAgentActive)
    const auto = await read($, autoAtom)
    const info = auto && autoInfo(auto, runs, agents, await $.clock.now())
    const waiting = inboxOf(runs, lineage(runs), await read($, sentAtom))
    const rows = [
      ...(auto && info ? [`∞ Auto mode · ${info.word} · ⏱ ${info.elapsed} · ${auto.title} · ${auto.state.tasks_started}/${auto.state.max_tasks} tasks`] : []),
      ...waiting.map(i => `to decide · ${i.decision.question} · ${i.key}`),
      ...runs.flatMap(r =>
        r.tasks.filter(isActive).map(t => `${t.id} · ${t.worker} · ${t.status}${t.pctText ? ` · ${t.pctText}` : ''} · ${t.title}`),
      ),
      ...agents.map(a => `${a.type} · ${a.status} · ${a.description}${agentActs.has(a.id) ? ` · ${agentActs.get(a.id)}` : ''}`),
    ]
    return {
      text: rows.length === 0 ? 'Muster pane focused. Nothing runs right now.' : `Muster pane focused (Esc returns).\n${rows.join('\n')}`,
    }
  })

  const selectStats = (field: 'tab' | 'range', index: number) => (state: StatsState | null) =>
    state && 'view' in state && state[field] !== index ? { ...state, [field]: index } : state

  on('ui.focus', { requestId: 'muster-stats' }, async ($, e, next) => {
    const button = /^stats-(tab|range)-(\d+)$/.exec(e.element ?? '')
    if (button) await update($, statsAtom, selectStats(button[1] === 'tab' ? 'tab' : 'range', Number(button[2])))
    return next(e)
  }).catch(($, e, next) => next(e))

  on('ui.render', { component: 'Pane', requestId: 'muster-stats' }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const colors = currentColors(await read($, themeAtom))
    const state = await read($, statsAtom)
    if (!state) return <Box/>
    if ('loading' in state) return <Box flexDirection="column"><Text {...colors.muted}>Loading stats…</Text></Box>
    if ('error' in state) return <Box flexDirection="column"><Text {...colors.critical}>{state.error}</Text></Box>
    const { view, tab } = state
    const { labels } = view
    const range = view.ranges[state.range]!
    const columns = e.props.bodyColumns
    const rangeLine = <Box flexDirection="row">{view.ranges.map((r, i) => [
      i > 0 && <Text {...colors.muted}> · </Text>,
      <Button plain key={`stats-range-${i}`} hotkey={r.hotkey} onPress={() => void update($, statsAtom, selectStats('range', i))}>
        <Text bold={i === state.range} {...(i === state.range ? colors.statsAccent : colors.muted)}>{r.name}</Text>
      </Button>,
    ])}</Box>
    const overview = () => {
      const count = Math.max(0, Math.min(53, Math.floor((columns - 4) / 2)))
      const weeks = count ? view.weeks.slice(-count) : []
      let months = ''
      for (const [i, week] of weeks.entries()) {
        if (week.starts_month || (i === 0 && (weeks.length === 1 || week.first_label))) {
          months = months.padEnd(Math.min(i * 2, Math.max(0, columns - 7))) + week.month
        }
      }
      return <Box flexDirection="column">
        <Text {...colors.muted}>{'    '}{months}</Text>
        {labels.weekdays.map((label, weekday) => <Text>
          <Text {...colors.muted}>{label.padEnd(4)}</Text>{weeks.map(week => {
            const level = view.days[week.days[weekday]!] ?? 0
            return <Text {...(level ? colors.statsAccent : colors.muted)}>{labels.shades[level]!.repeat(2)}</Text>
          })}
        </Text>)}
        <Text {...colors.muted}>{labels.less} <Text {...colors.statsAccent}>{[...labels.shades.slice(1)].join(' ')}</Text> {labels.more}</Text>
        {rangeLine}
        {(() => {
          // Two columns sized to the longest left pair; one pair per line when both do not fit.
          const pairWidth = ([label, value]: [string, string]) => width(`${label} ${value}`)
          const lefts = range.metrics.filter((_, i) => i % 2 === 0)
          const rights = range.metrics.filter((_, i) => i % 2 === 1)
          const leftWidth = Math.max(0, ...lefts.map(pairWidth)) + 3
          const twoColumns = leftWidth + Math.max(0, ...rights.map(pairWidth)) <= columns
          const pair = ([label, value]: [string, string]) => <Text>{label} <Text {...colors.statsAccent}>{value}</Text></Text>
          if (!twoColumns) return range.metrics.map(pair)
          return lefts.map((left, i) => <Box flexDirection="row">
            <Box width={leftWidth}>{pair(left)}</Box>
            {rights[i] && pair(rights[i]!)}
          </Box>)
        })()}
        <Text {...colors.muted}>{range.usage}</Text>
        {range.types && <Text>{range.types}</Text>}
        <Text {...colors.statsHighlight}>{range.fun}</Text>
        {view.legacy_note && <Text {...colors.muted}>{view.legacy_note}</Text>}
      </Box>
    }
    const tableRows = () => {
      const table = range.tables[STATS_TABLES[tab - 1]!]
      const rate = table.keys + 1
      const sizes = table.columns.map(() => 0)
      for (const row of table.rows) {
        row.cells.forEach((cell, i) => {
          sizes[i] = Math.max(sizes[i]!, width(cell) + (i === rate ? 11 : 0))
        })
      }
      const widths = (header: string[]) => header.map((label, i) => Math.min(columns, Math.max(sizes[i]!, width(label))))
      const totalWidth = (sizes: number[]) => sizes.reduce((sum, n) => sum + n, sizes.length - 1)
      const header = totalWidth(widths(table.columns)) <= columns ? table.columns : table.short
      const widthsUsed = widths(header)
      let excess = totalWidth(widthsUsed) - columns
      while (excess > 0) {
        const largest = Math.max(...widthsUsed.slice(0, table.keys))
        if (largest <= 3) break
        widthsUsed[widthsUsed.indexOf(largest)] = largest - 1
        excess--
      }
      const line = (fields: string[], row?: (typeof table.rows)[number]) => <Text wrap="clip" {...(row ? colors.plain : colors.muted)}>{fields.map((field, i) => {
        const bar = row && i === rate ? ' ' + labels.shades[4]!.repeat(row.bar) + labels.shades[0]!.repeat(10 - row.bar) : ''
        const used = widthsUsed[i]!
        const pad = ' '.repeat(Math.max(0, used - width(field) - bar.length))
        const key = i < table.keys
        let content = field
        if (key && width(field) > used) {
          content = ''
          for (const ch of field) {
            if (width(content) + cells(ch) >= used) break
            content += ch
          }
          content += '…' + ' '.repeat(Math.max(0, used - width(content) - 1))
        }
        return <Text>{i > 0 && ' '}{!key && pad}<Text {...(row?.small && i === rate ? colors.muted : colors.plain)}>{content}</Text>{bar && <Text {...colors.statsAccent}>{bar}</Text>}{key && pad}</Text>
      })}</Text>
      return <Box flexDirection="column">
        {rangeLine}
        {line(header)}
        {table.rows.map((row, i) => [
          row.section && row.section !== table.rows[i - 1]?.section &&
            <Box marginTop={i > 0 ? 1 : 0}><Text bold {...colors.statsHighlight}>{row.section}</Text></Box>,
          line(row.cells, row),
        ])}
        {table.has_small && range.sample_note && <Text {...colors.muted}>{range.sample_note}</Text>}
        {table.note && <Text {...colors.muted}>{table.note}</Text>}
      </Box>
    }
    return <Box flexDirection="column">
      <Box flexDirection="row" gap={3}>{labels.tabs.map((name, i) =>
        <Button plain key={`stats-tab-${i}`} hotkey={String(i + 1)} autoFocus={i === tab || undefined} onPress={() => void update($, statsAtom, selectStats('tab', i))}>
          <Text bold={i === tab} {...(i === tab ? colors.selected : colors.plain)}>{name}</Text>
        </Button>)}</Box>
      {tab === 0 ? overview() : tableRows()}
      <Text {...colors.muted}>{labels.pane_hint}</Text>
    </Box>
  }).catch(($, e) => {
    const { Box } = $.ui.resolve(e)
    return <Box/>
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const theme = await read($, themeAtom)
    const { applied, preview } = theme
    const colors = currentColors(theme)
    const picker = preview ? (
      <Box flexDirection="column" marginBottom={1}>
        <Text bold>Choose a theme</Text>
        {[...catalog.keys()].map(id => (
          <Button plain key={`theme:${id}`} onPress={() => void update($, themeAtom, old => ({ ...old, preview: id }))}>
            <Text bold={id === preview} {...(id === preview ? colors.selected : colors.plain)}>
              {id === preview ? '› ' : '  '}{id === applied ? '●' : '○'} {themeLabel(id)}
            </Text>
          </Button>
        ))}
        <Box flexDirection="row" flexWrap="wrap" gap={2}>
          <Text {...colors.running}>… Running</Text>
          <Text {...colors.queued}>○ Queued</Text>
          <Text {...colors.needsReview}>◇ Needs review</Text>
          <Text {...colors.toDecide}>⚖ To decide</Text>
        </Box>
        <Box flexDirection="row" flexWrap="wrap" gap={2}>
          <Text {...colors.auto}>∞ Auto</Text>
          <Text {...colors.done}>✓ Done</Text>
          <Text {...colors.failed}>✗ Failed</Text>
          <Text {...colors.needsFixes}>! Needs fixes</Text>
        </Box>
        <Box flexDirection="row" flexWrap="wrap" gap={2}>
          <Button key="apply-theme" onPress={() => void update($, themeAtom, () => ({ applied: preview, preview: null }))}>Apply</Button>
          <Button key="cancel-theme" onPress={() => void cancelTheme($)}>Cancel</Button>
        </Box>
        {e.surface === 'terminal' && <Text {...colors.muted}>↑↓ preview · Enter apply · Esc cancel</Text>}
      </Box>
    ) : (
      <Button key="theme" plain onPress={() => void openThemes($)}>Theme {themeLabel(applied)} ▾</Button>
    )
    const runs = await read($, runsAtom)
    const agents = await read($, agentsAtom)
    const workers = await read($, workersAtom)
    const folds = await read($, foldsAtom)
    const now = await $.clock.now()
    const auto = await read($, autoAtom)
    const info = auto && autoInfo(auto, runs, agents, now)
    const history = auto && decisionHistory(auto)
    const decisionCount = history?.rows.length ?? 0
    const fromSummary = !decisionCount && !!auto?.decisionNotes.length
    const AutoHeader = () => {
      if (!auto || !info) return null
      const s = auto.state
      const { word, tone, active, timeTone, usage, partialCost } = info
      const maxAttempts = s.max_attempts ?? s.max_tasks * 3
      const attemptsTone = limitTone(s.attempts_started, maxAttempts)
      const priced = (usd: number, billing: string) =>
        <Text {...colors[partialCost ? 'caution' : priceTone(billing)]}>{partialCost ? '≥' : ''}{fmtUsd(usd, billing)}</Text>
      return (
        <Box flexDirection="column" marginBottom={1}>
          <Text>
            <Text bold>∞ Auto mode</Text> · <Text {...colors[tone]} bold={active ? word === 'Pursuing' : s.status !== 'stopped'}>{word}</Text>
            {' · '}<Text {...colors[timeTone]}>⏱ {info.elapsed}</Text>
          </Text>
          <Text>{'  '}{auto.title}</Text>
          <Text>
            {'  '}
            {s.acceptance_total > 0 && <Text {...(s.acceptance_done === s.acceptance_total ? colors.positive : colors.plain)}>Acceptance {s.acceptance_done}/{s.acceptance_total} · </Text>}
            {active
              ? <Text {...colors[timeTone]}>{info.remaining} left (until {s.deadline.slice(11, 16)})</Text>
              : <Text {...colors[tone]}>{s.end_reason || word}</Text>}
            {' · '}<Text {...colors[info.taskTone ?? 'plain']}>{s.tasks_started}/{s.max_tasks} tasks</Text>
            {' · '}<Text {...colors[attemptsTone ?? 'muted']}>attempts {s.attempts_started}/{maxAttempts}</Text>
            {' · '}<Text {...colors[info.tokenTone ?? 'plain']}>{info.tokens}{s.budget_tokens && `/${autoTokens(s.budget_tokens)}`} worker tokens</Text>
            {' · '}{info.metered && priced(usage.billed, 'metered')}
            {info.metered && info.subscription && ' + '}
            {info.subscription && priced(usage.equiv, 'subscription')}
            {!info.metered && !info.subscription && '-'}
            {' · '}{fromSummary ? <Text {...colors.muted}>decisions in summary</Text> : <Text>{decisionCount} decisions</Text>}
            {s.no_progress > 0 && <Text {...(s.no_progress >= 2 ? colors.caution : colors.plain)}> · no-progress {s.no_progress}/3</Text>}
            {s.blocker_streak > 0 && <Text {...(s.blocker_streak >= 2 ? colors.caution : colors.plain)}> · blocker {s.blocker_key} ×{s.blocker_streak}/3</Text>}
            {s.last_cycle_kind && s.cycle_at > 0 && <Text {...colors.muted}> · cycle: {s.last_cycle_kind} {autoTime(now - s.cycle_at * 1000)} ago</Text>}
          </Text>
        </Box>
      )
    }
    const isWorkersFolded = folds.workers ?? false
    const WorkersHeader = () => {
      if (workers === null || workers.items.length === 0) return null
      const wWidth = Math.max(...workers.items.map(w => w.name.length))
      const ageMs = Math.max(0, now - workers.checkedMs)
      const ageMin = Math.floor(ageMs / 60_000)
      const nextMin = Math.max(1, Math.ceil((WORKERS_MS - ageMs) / 60_000))
      const statusNote = workers.refreshing
        ? 'refreshing…'
        : ageMs < WORKERS_MS
          ? `next in ${nextMin}m`
          : `updated ${ageMin}m ago`
      return (
        <Box flexDirection="column" marginBottom={1}>
          <Button key="workers" plain onPress={() => void update($, foldsAtom, old => ({ ...old, workers: !isWorkersFolded }))}>
            <Text bold>{isWorkersFolded ? '▸' : '▾'} Quota</Text> <Text {...colors.muted}>· {statusNote}</Text>
          </Button>
          {!isWorkersFolded &&
            workers.items.map(w => {
              const isOut = w.out_until * 1000 > now
              if (isOut || w.left_percent !== null) {
                const left = w.left_percent ?? 0
                const barTone = isOut || (left <= 0 && !w.credits) ? 'critical' : left <= LOW_QUOTA ? 'caution' : 'positive'
                const bar = quotaBarParts(isOut ? 0 : left)
                const windows = w.windows ?? []
                const main = bottleneckWindow(windows)
                const visible = windows
                  .filter(win => win === main || (win.label && win.label !== 'month'))
                  .sort((a, b) => windowOrder(a.label) - windowOrder(b.label))
                const resetLabel = main?.label ? main.label + ' ' : ''
                const creditNote = left <= 0 && w.credits ? ' (credits)' : ''
                const reset = w.resets_at ? ` · ${resetLabel}resets ${fmtShortDate(w.resets_at)}` : ''
                return (
                  <Text {...colors.muted}>
                    {'  '}
                    <Text {...workerStyle(colors, w.name)}>{w.name.padEnd(wWidth)}</Text>
                    {'  '}
                    {bar.fill && <Text {...colors[barTone]}>{bar.fill}</Text>}
                    {bar.rest && <Text {...colors.muted}>{bar.rest}</Text>}
                    {'  '}
                    {visible.map((win, i) => <Text>
                      {i > 0 && ' · '}
                      <Text {...(win === main ? colors[barTone] : colors.plain)}>{win.label && win.label + ' '}{win.left_percent}%</Text>
                    </Text>)}
                    {!main && !isOut && <Text {...colors[barTone]}>{left}% left</Text>}
                    {isOut ? (
                      <Text>{main && ' · '}<Text {...colors.critical}>OUT until {fmtShortDate(w.out_until)}</Text></Text>
                    ) : creditNote + reset}
                  </Text>
                )
              }
              const untracked = w.billing === 'metered' && !w.balance_provider
              const note = w.error ? `UNKNOWN · ${w.error}` : untracked ? 'metered' : 'UNKNOWN'
              return (
                <Text {...colors.muted}>
                  {'  '}
                  <Text {...workerStyle(colors, w.name)}>{w.name.padEnd(wWidth)}</Text>
                  {' '.repeat(QUOTA_BAR + 4)}
                  {w.billing === 'metered' && w.balance ? (
                    <Text>Balance <Text {...colors[balanceTone(w.balance)]}>{fmtBalance(w.balance)}</Text> · metered</Text>
                  ) : (
                    <Text {...(w.error ? colors.caution : colors.plain)}>{note}</Text>
                  )}
                </Text>
              )
            })}
        </Box>
      )
    }
    if (!auto && runs.length === 0 && agents.length === 0) {
      return (
        <Box flexDirection="column">
          {picker}
          {workers !== null && workers.items.length > 0 && (
            <Box flexDirection="column">
              <Box flexDirection="row" gap={2}>
                <Button key="refresh-quota" hotkey="r" plain onPress={() => void refreshWorkers(true)}>Refresh quota</Button>
              </Box>
              <Text> </Text>
              {WorkersHeader()}
            </Box>
          )}
          <Text {...colors.muted}>No Muster runs yet.</Text>
          <Text {...colors.muted}>Tasks appear here when Claude dispatches work to your workers.</Text>
        </Box>
      )
    }
    const attempts = lineage(runs)
    const isFolded = (run: Run) => folds[run.name] ?? !isOpen(run, attempts)
    const isAgentsFolded = folds.agents ?? !agents.some(isAgentActive)
    const isFinishedAgentsFolded = folds['agents/finished'] ?? true
    const isDecidedFolded = folds['inbox/decided'] ?? true
    const autoFolded = folds['auto/decisions'] ?? false
    const moreKey = `auto/more/${auto?.state.id}`
    const moreFolded = folds[moreKey] ?? true
    const notesKey = `auto/notes/${auto?.state.id}`
    const notesFolded = folds[notesKey] ?? true
    const notesPreview = fromSummary ? 2 : 0
    const decisionKey = (d: AutoDecision, index: number) => `auto/decision/${auto?.state.id}/${d.decision_id ?? 'row-' + index}`
    const finishedAgents = agents.filter(isAgentFinished)
    const keys = [
      ...runs.flatMap(r => [r.name, ...SECTIONS.map(([label]) => `${r.name}/${label}`)]),
      ...(agents.length > 0 ? ['agents', 'agents/finished'] : []),
      'inbox',
      'inbox/decided',
      'auto/decisions',
      ...(auto ? [moreKey, notesKey] : []),
      ...(history?.rows.map(row => decisionKey(row.d, row.index)) ?? []),
    ]
    const setAll = (folded: boolean) => () => void update($, foldsAtom, old => ({ ...old, ...Object.fromEntries(keys.map(k => [k, folded])) }))
    const toggle = (run: Run) => () => void update($, foldsAtom, old => ({ ...old, [run.name]: !isFolded(run) }))
    // Room for a detail line: the body less its 4-cell indent and the 2-cell marker.
    const bodyWidth = e.props.bodyColumns ?? 80
    const detailWidth = bodyWidth - 6
    const Worker = (w: string) => <Text bold {...workerStyle(colors, w)}>{w}</Text>
    const Tok = (n: number) => <Text bold>{fmtTokens(n)}</Text>
    const Usd = (usd: number, billing: string) => <Text bold {...colors[priceTone(billing)]}>{fmtUsd(usd, billing)}</Text>
    const Cached = (pct: number) => <Text {...(pct < LOW_CACHED ? colors.caution : colors.plain)}>{pct}% cached</Text>
    const ctxPctTone = (pct: number) => pct >= 80 ? 'critical' : pct >= 60 ? 'caution' : 'plain'
    const SumLine = (tasks: Task[], lead: string, withCached = false) => {
      const s = sumUsage(tasks)
      if (s.count === 0) return null
      return (
        <Text {...colors.muted}>
          {lead}{Tok(s.tokens)} tokens
          {withCached && s.cached !== null && <Text> · {Cached(s.cached)}</Text>}
          {s.billed > 0 && <Text> · {Usd(s.billed, 'metered')} billed</Text>}
          {s.equiv > 0 && <Text> · {Usd(s.equiv, 'subscription')} sub</Text>}
        </Text>
      )
    }
    const count = (run: Run) => {
      const latest = run.tasks.filter(t => attempts.latest.has(t))
      const n = (test: (t: Task) => boolean) => latest.filter(test).length
      // Only what is there: the session line and the band already say when nothing runs or fails.
      return ([[run.tasks.filter(isRunning).length, 'running'], [n(isDone), 'done'], [n(isFailed), 'failed'], [n(needsFixes), 'needs fixes'], [n(needsReview), 'needs review'], [n(isQueued), 'queued'], [n(isCanceled), 'canceled'], [retriedAttempts(run.tasks, attempts).length, 'retried']] as const)
        .filter(([k]) => k > 0).map(([k, l]) => `${k} ${l}`).join(' · ')
    }
    // The session's worker spend, which neither the status line (Claude's own usage) nor the band (what needs you) shows.
    const all = runs.flatMap(r => r.tasks)
    const shares = workerShares(all)
    const shareTotal = shares.reduce((a, r) => a + r.tokens, 0)
    // Shared with the Quota rows above, so names, bars and percentages line up in one column.
    const nameWidth = Math.max(...shares.map(r => (r.worker || 'other').length), ...(workers?.items.map(w => w.name.length) ?? []))
    const shareRows = shares.map(r => ({ ...r, pct: Math.round((r.tokens / shareTotal) * 100), tps: tokPerSec(r.tasks), cached: sumUsage(r.tasks).cached, bar: shareBar((r.tokens / shares[0]!.tokens) * QUOTA_BAR) }))
    const tpsWidth = Math.max(0, ...shareRows.map(r => String(r.tps ?? '').length))
    const worktrees = await read($, worktreesAtom)
    const WorktreeLine = () => {
      // Free space always shows; it turns warning under twice the runner's limit, error once tasks are held.
      const disk = worktrees?.disk
      const limit = disk ? disk.min_free_gb || 10 : 0
      const held = disk && disk.free_gb < limit
      const low = disk && disk.free_gb < 2 * limit
      const diskStyle = held ? colors.critical : low ? colors.caution : colors.plain
      if (worktrees === null || (worktrees.items.length === 0 && !disk)) return null
      const here = worktrees.items.filter(w => w.state !== 'removed')
      const n = (state: Worktree['state']) => worktrees.items.filter(w => w.state === state).length
      const mb = here.reduce((a, w) => a + (w.mb ?? 0), 0)
      const parts = ([['in use', n('in use')], ['dirty', n('dirty')], ['unmerged', n('unmerged')], ['merged', n('merged')], ['unknown', n('unknown')], ['cleaned', n('removed')]] as const).filter(([, k]) => k > 0)
      return (
        <Text {...colors.muted}>
          {'  '}⎇ {here.length} worktrees
          {parts.map(([label, k]) => <Text {...(label === 'dirty' ? colors.caution : colors.plain)}> · {k} {label}</Text>)}
          {mb > 0 ? <Text {...diskStyle}> · {mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb} MB`}</Text> : ''}
          {disk ? <Text {...diskStyle} bold={!!low}> · {disk.free_gb.toFixed(1)} GB free{held ? ', new tasks held' : ''}</Text> : ''} · checked {fmtElapsed(now - worktrees.checkedMs)} ago
        </Text>
      )
    }
    const SessionHeader = () => {
      const retried = runs.reduce((a, r) => a + retriedAttempts(r.tasks, attempts).length, 0)
      return (
        <Box flexDirection="column" marginBottom={1}>
          <Text>
            <Text bold>Σ</Text> <Text {...colors.muted}>{runs.length} runs · {all.filter(t => attempts.latest.has(t)).length} tasks{retried > 0 ? ` · ${retried} retried` : ''}</Text>
          </Text>
          {SumLine(all, '  ', true)}
          {WorktreeLine()}
          {shareRows.length > 0 &&
            shareRows.map(r => (
              <Text {...colors.muted}>
                {'  '}
                {r.worker ? <Text {...workerStyle(colors, r.worker)}>{r.worker.padEnd(nameWidth)}</Text> : 'other'.padEnd(nameWidth)}
                {'  '}
                <Text {...(r.worker ? workerStyle(colors, r.worker) : colors.plain)}>{r.bar}</Text>
                <Text {...colors.muted}>{'─'.repeat(QUOTA_BAR - r.bar.length)}</Text>
                {'  '}{String(r.pct).padStart(3)}%
                {tpsWidth > 0 && (r.tps === null ? ' '.repeat(tpsWidth + 8) : `  ${String(r.tps).padStart(tpsWidth)} tok/s`)}
                {r.cached !== null && <Text>  {Cached(r.cached)}</Text>}
              </Text>
            ))}
        </Box>
      )
    }
    // The inbox: what only the user can settle, at the top. A choice goes to Claude as the user's own message; Other only
    // fills the prompt box for the user's own answer.
    const sent = await read($, sentAtom)
    const inbox = inboxOf(runs, attempts, sent)
    const isInboxFolded = inbox.length > 0 && (folds.inbox ?? false)
    const decided = decidedOf(runs, sent)
    const record = (id: string, label: string | undefined) =>
      update($, sentAtom, old => Object.fromEntries([...Object.entries(old).filter(([k]) => k !== id), ...(label === undefined ? [] : [[id, label]])].slice(-50)))
    // Marked before sending: submit resolves only once the prompt has gone through every UserPromptSubmit hook, which
    // can outlast a press's time budget. A prompt that does not enter takes the mark back.
    const choose = (id: string, label: string, text: string) => async () => {
      await record(id, label)
      void $.prompt.submit({ text, asUser: true }).then(
        async r => {
          if (r.drop !== undefined) await record(id, undefined)
        },
        () => record(id, undefined),
      )
    }
    const fill = (text: string) => async () => {
      if (!(await $.prompt.fill({ text })).isFilled) $.ui.toast('muster: the prompt box is busy; close the dialog and try again')
    }
    const InboxRow = (item: InboxItem) => {
      const { key, task: t, decision: d } = item
      const id = itemId(item)
      const said = sent[id]
      const lines = (text: string, max: number, lead = '     ') => wrapCells(text, detailWidth - 1, max).map(line => <Text>{lead}{line}</Text>)
      // Self-contained, so a session that has not loaded the muster skill still knows where the answer goes.
      const origin = t.goalId ? `Auto goal ${t.goalId}` : 'Interactive task'
      const recordOnly = !!t.goalId || !!activeId(auto)
      const scope = recordOnly ? ` (${origin}. Record only. Do not start or resume a goal, act under another goal, or bypass approval gates.)` : ''
      const ask = `Muster decision for ${key}, "${d.question}"${scope}`
      const names = choiceNames(d.options, detailWidth - 1)
      const nextStep = recordOnly ? '' : ', then carry it out as step 6 of the muster skill says'
      const after = (n: string) => ` (Append "Decided: ${n}" to that task's decision.md in the muster runsDir${nextStep}. The pane wrote this message in English; reply in the language of my own earlier messages.)`
      return (
        <Box flexDirection="column" marginTop={1}>
          <Text bold {...colors.toDecide}>{'  '}{d.question}</Text>
          {lines(d.context, 4)}
          {d.options.map((o, i) => wrapCells(`${i + 1}. ${o}`, detailWidth - 1, 2).map((line, j) => <Text>{'     '}{j === 0 ? '' : '   '}{line}</Text>))}
          {d.recommend !== '' && lines(`→ ${d.recommend}`, 2)}
          {said !== undefined ? (
            <Text {...colors.decided}>{'     '}✓ sent: {said} · waiting for Claude</Text>
          ) : (
            buttonRows(
              [
                ...d.options.map((o, i) => (
                  <Button key={`decide:${key}:${i + 1}`} onPress={choose(id, names[i]!, `${ask}: option ${i + 1}, ${o}.${after(`option ${i + 1}`)}`)}>{names[i]}</Button>
                )),
                <Button key={`other:${key}`} onPress={fill(`${ask}: `)}>Other…</Button>,
                <Button key={`hide:${key}`} onPress={() => void record(id, HIDDEN)}>Hide</Button>,
              ].map((b, i) => [b, i < names.length ? names[i]! : i === names.length ? 'Other…' : 'Hide'] as const),
              ([, label]) => label,
              detailWidth - 1,
            ).map(row => (
              <Box flexDirection="row" gap={2}>
                <Text>{'    '}</Text>
                {row.map(([b]) => b)}
              </Box>
            ))
          )}
          <Text {...colors.muted}>{'     '}{key}{branchNote(t)}</Text>
        </Box>
      )
    }
    // Keep prose readable even when the pane spans the entire terminal.
    const decisionWidth = Math.max(10, Math.min(detailWidth, 90))
    const AutoDecisionRow = ({ d, index, actor, status, mark, tone }: ReturnType<typeof decisionHistory>['rows'][number]) => {
      const key = decisionKey(d, index)
      const folded = folds[key] ?? true
      const choice = d.choice.replace(/\s+/g, ' ').trim() || 'Choice not recorded'
      const time = bodyWidth >= 40 ? `${d.at.slice(11, 16)}  ` : ''
      const meta = `${time}${actor.padEnd(5)}  `
      const title = wrapCells(choice, detailWidth - width(meta), 1)[0]
      const details = () => {
        const runName = d.task?.split('/')[0]
        const run = runs.find(r => r.name === runName)
        const task = run?.tasks.find(t => `${run.name}/${t.id}` === d.task &&
          t.goalId === d.goal_id && t.session === auto?.state.session_id)
        const review = task?.review
        const fields = [
          ['Question', d.question], ['Choice', title !== choice ? choice : undefined], ['Why', d.why], ['Alternatives', d.alternatives],
          ['Risk', d.risk], ['Action', d.outcome?.action], ['Status', status], ['Outcome', d.outcome?.result || 'Not recorded'],
          ['Evidence', d.outcome?.evidence], ['Task', d.task], ['Task status', task?.status],
          ['Review', review && review !== 'needs review' ? `${d.task}/review.md · ${review}` : review],
          ['Check', task?.checkTiming && `${d.task}/check.txt`], ['Log', task?.logPath],
          ['Decided', d.at], ['Outcome logged', d.outcome?.at],
        ]
        return fields.map(([label, value]) => value && (
          <Box marginTop={label === 'Action' || label === 'Task' ? 1 : 0}>
            <Text><Text {...colors.muted}>{label}: </Text>{value.replace(/\s+/g, ' ')}</Text>
          </Box>
        ))
      }
      return (
        <Box flexDirection="column" marginBottom={folded ? 0 : 1}>
          <Button key={key} plain onPress={() => void update($, foldsAtom, old => ({ ...old, [key]: !folded }))}>
            <Text>
              {'  '}{folded ? '▸' : '▾'} <Text {...colors[tone]}>{mark}</Text> <Text {...colors.muted}>{meta}</Text><Text bold={!folded}>{title}</Text>
            </Text>
          </Button>
          {!folded ? (
            <Box flexDirection="column" marginLeft={6} width={decisionWidth}>{details()}</Box>
          ) : d.outcome && status !== 'succeeded' && (
            <Text {...colors.muted}>{'      '}{wrapCells(`Outcome: ${d.outcome.result.replace(/\s+/g, ' ')}`, decisionWidth, 1)[0]}</Text>
          )}
        </Box>
      )
    }
    // An answered question: what was asked and what the user chose (the button's name, else the Decided line).
    const DecidedRow = (item: InboxItem) => (
      <Box flexDirection="column" marginTop={1}>
        <Text {...colors.muted}>{'    '}{item.decision.question}</Text>
        <Text>{'     '}<Text {...colors.decided}>✓ {sent[itemId(item)] ?? item.decision.decided}</Text><Text {...colors.muted}> · {item.key}</Text></Text>
      </Box>
    )
    // Subagent rows: running first, then waiting; finished ones sit under their own fold.
    const agentRows = (list: Agent[]) =>
      [...list]
        .sort((a, b) => Number(isAgentRunning(b)) - Number(isAgentRunning(a)))
        .map(a => {
          // Only a live agent's latest call says where it is now; a finished one's is history.
          const act = isAgentActive(a) ? (agentActs.get(a.id) ?? '') : ''
          return (
            <Box flexDirection="column" marginTop={1}>
              <Text {...colors[agentTone(a)]}>
                {'  '}{agentMark(a)} {a.description}
              </Text>
              <Text {...colors.muted}>
                {'    '}{Worker(a.type)} · {a.status}
              </Text>
              {act !== '' &&
                wrapCells(act, detailWidth, MAX_LINES.command).map((line, i) => (
                  <Text {...colors.muted}>
                    {'    '}
                    {i === 0 ? '$' : ' '} {line}
                  </Text>
                ))}
            </Box>
          )
        })
    return (
      <Box flexDirection="column">
        {preview ? picker : <Box flexDirection="row" gap={2} flexWrap="wrap">
          <Button key="expand-all" hotkey="e" plain onPress={setAll(false)}>Expand all</Button>
          <Button key="collapse-all" hotkey="c" plain onPress={setAll(true)}>Collapse all</Button>
          <Button key="refresh-quota" hotkey="r" plain onPress={() => void refreshWorkers(true)}>Refresh quota</Button>
          {picker}
        </Box>}
        {!preview && <Text {...colors.muted}>{e.props.isFocused ? '↑↓ scroll · Enter folds · r refreshes quota' : 'Click or ctrl+x tab here to scroll and fold'}</Text>}
        <Text> </Text>
        {AutoHeader()}
        {WorkersHeader()}
        {runs.length > 0 && SessionHeader()}
        {(inbox.length > 0 || decided.length > 0) && (
          <Box flexDirection="column" marginBottom={1}>
            {inbox.length > 0 && <Button key="inbox" plain onPress={() => void update($, foldsAtom, old => ({ ...old, inbox: !isInboxFolded }))}>
              {isInboxFolded ? '▸' : '▾'} <Text bold {...colors.toDecide}>⚖️ To decide · {inbox.length}</Text>
            </Button>}
            {!isInboxFolded && inbox.map(InboxRow)}
            {!isInboxFolded && decided.length > 0 && (
              <Box marginTop={1}>
                <Button key="inbox/decided" plain onPress={() => void update($, foldsAtom, old => ({ ...old, 'inbox/decided': !isDecidedFolded }))}>
                  <Text {...colors.muted}>{'  '}{isDecidedFolded ? '▸' : '▾'} Decided · {decided.length}</Text>
                </Button>
              </Box>
            )}
            {!isInboxFolded && !isDecidedFolded && decided.map(DecidedRow)}
          </Box>
        )}
        {auto && info && history && (
          <Box flexDirection="column" marginBottom={1}>
            <Button key="auto/decisions" plain onPress={() => void update($, foldsAtom, old => ({ ...old, 'auto/decisions': !autoFolded }))}>
              <Text bold>{autoFolded ? '▸' : '▾'} <Text {...colors.auto}>∞</Text> Auto decisions · {fromSummary ? 'from summary' : decisionCount}</Text>
            </Button>
            {!autoFolded && decisionCount > 0 && <Text {...colors.muted}>{'  '}{history.actors} · {history.outcomes}</Text>}
            {!autoFolded && history.corrupt > 0 && (
              <Text {...colors.caution}>{'  '}{history.corrupt} corrupt decision log {history.corrupt === 1 ? 'row' : 'rows'}</Text>
            )}
            {!autoFolded && !info.active && auto.summary && (
              <Box flexDirection="column" marginLeft={2} marginTop={1}>
                {wrapCells(auto.summary, bodyWidth - 10, MAX_LINES.summary).map((line, i) => (
                  <Text>{i ? '        ' : <Text bold {...colors[info.tone]}>Result: </Text>}{line}</Text>
                ))}
              </Box>
            )}
            {!autoFolded && decisionCount > 0 && (
              <Box flexDirection="column" marginTop={1}>
                {history.rows.slice(0, DECISION_PREVIEW).map(AutoDecisionRow)}
              </Box>
            )}
            {!autoFolded && decisionCount > DECISION_PREVIEW && (
              <Button key={moreKey} plain onPress={() => void update($, foldsAtom, old => ({ ...old, [moreKey]: !moreFolded }))}>
                <Text {...colors.muted}>{'  '}{moreFolded ? '▸' : '▾'} More decisions · {decisionCount - DECISION_PREVIEW}</Text>
              </Button>
            )}
            {!autoFolded && !moreFolded && history.rows.slice(DECISION_PREVIEW).map(AutoDecisionRow)}
            {!autoFolded && auto.decisionNotes.length > 0 && (
              <Box flexDirection="column" marginTop={1}>
                {auto.decisionNotes.length > notesPreview && (
                  <Button key={notesKey} plain onPress={() => void update($, foldsAtom, old => ({ ...old, [notesKey]: !notesFolded }))}>
                    <Text {...colors.muted}>{'  '}{notesFolded ? '▸' : '▾'} Summary notes · {auto.decisionNotes.length}</Text>
                  </Button>
                )}
                {auto.decisionNotes.slice(0, notesFolded ? notesPreview : undefined).map((note, index) => (
                  <Box flexDirection="column" marginTop={index ? 1 : 0}>
                    {wrapCells(note, decisionWidth, notesFolded ? 4 : Infinity).map((line, i) => (
                      <Text>{i ? '      ' : '    • '}{line}</Text>
                    ))}
                  </Box>
                ))}
              </Box>
            )}
          </Box>
        )}
        {agents.length > 0 && (
          <Box flexDirection="column" marginBottom={1}>
            <Button key="agents" plain onPress={() => void update($, foldsAtom, old => ({ ...old, agents: !isAgentsFolded }))}>
              {isAgentsFolded ? '▸' : '▾'} Claude agents <Text {...colors.muted}>{countAgents(agents)}</Text>
            </Button>
            {!isAgentsFolded && agentRows(agents.filter(isAgentActive))}
            {!isAgentsFolded && finishedAgents.length > 0 && (
              <Box marginTop={1}>
                <Button
                  key="agents/finished"
                  plain
                  onPress={() => void update($, foldsAtom, old => ({ ...old, 'agents/finished': !isFinishedAgentsFolded }))}
                >
                  <Text {...colors.muted}>{'  '}{isFinishedAgentsFolded ? '▸' : '▾'} Finished · {finishedAgents.length}</Text>
                </Button>
              </Box>
            )}
            {!isAgentsFolded && !isFinishedAgentsFolded && agentRows(finishedAgents)}
          </Box>
        )}
        {runs.map(run => (
          <Box flexDirection="column" marginBottom={1}>
            <Button key={`run:${run.name}`} plain onPress={toggle(run)}>
              {isFolded(run) ? '▸' : '▾'} {run.name} <Text {...colors.muted}>{count(run)}</Text>
            </Button>
            {SumLine(run.tasks, '  Σ ')}
            {!isFolded(run) &&
              [...new Set(run.tasks.map(t => t.worker))].length > 1 &&
              [...new Set(run.tasks.map(t => t.worker))].map(w => {
                const line = SumLine(run.tasks.filter(t => t.worker === w), '')
                return line === null ? null : <Text {...colors.muted}>{'    '}{Worker(w)}: {line}</Text>
              })}
            {!isFolded(run) &&
              SECTIONS.flatMap(section => {
                const [label, tone] = section
                const retried = retriedAttempts(run.tasks, attempts)
                const tasks = label === 'Retried' ? retried : run.tasks.filter(t => !retried.includes(t) && sectionFor(t) === section)
                if (label === 'Queued') tasks.sort(startOrder)
                // Place in its worker's line, for tasks only a slot holds back (not a dependency, not unlaunched).
                const place = new Map<Task, number>()
                const perWorker = new Map<string, number>()
                for (const t of tasks) {
                  if (!/^queued(?!, waiting for)/.test(t.status)) continue
                  const n = (perWorker.get(t.worker) ?? 0) + 1
                  perWorker.set(t.worker, n)
                  place.set(t, n)
                }
                if (tasks.length === 0) return []
                const key = `${run.name}/${label}`
                const isSectionFolded = folds[key] ?? label === 'Retried'
                const header = (
                  <Box marginTop={1}>
                    <Button key={`section:${key}`} plain onPress={() => void update($, foldsAtom, old => ({ ...old, [key]: !isSectionFolded }))}>
                      <Text bold {...colors[tone]}>{'  '}{isSectionFolded ? '▸' : '▾'} {label} · {tasks.length}</Text>
                    </Button>
                  </Box>
                )
                if (isSectionFolded) return [header]
                return [header, ...tasks.map(t => (
                <Box flexDirection="column" marginTop={1}>
                  <Text {...colors[label === 'Retried' ? sectionFor(t)[1] : tone]}>
                    {'  '}{mark(t)} {t.title}
                    {needsReview(t) && ' · needs review'}
                    {needsFixes(t) && ' · needs fixes'}
                  </Text>
                  <Text>
                    <Text {...colors.muted}>
                      {'    '}{t.id} · {Worker(t.worker)}{t.model ? ` · ${t.model}` : ''}{place.has(t) ? ` · ${t.status.replace(/^queued/, `queued #${place.get(t)}`)}` : rowStatus(t) ? ` · ${rowStatus(t)}` : ''}{t.after.length > 0 ? ` · after ${t.after.join(', ')}` : ''}
                    </Text>
                    {isQueued(t) && <Text {...colors.muted}> · </Text>}
                    {isQueued(t) && (t.priority !== 0 ? <Text {...colors.caution} bold>P{t.priority}</Text> : <Text {...colors.muted}>P0</Text>)}
                    <Text {...colors.muted}>{t.startedMs > 0 ? ` · ${fmtElapsed((t.finishedMs || now) - t.startedMs)}` : ''}{branchNote(t)}</Text>
                  </Text>
                  {isFailed(t) &&
                    t.reason !== '' &&
                    wrapCells(t.reason, detailWidth, MAX_LINES.summary).map((line, i) => (
                      <Text {...colors.critical}>
                        {'    '}
                        {i === 0 ? '↳' : ' '} {line}
                      </Text>
                    ))}
                  {isFailed(t) &&
                    t.logPath !== '' &&
                    wrapCells(`log ${t.logPath}`, detailWidth, MAX_LINES.command).map(line => (
                      <Text {...colors.muted}>
                        {'    '}  {line}
                      </Text>
                    ))}
                  {t.usage !== null && (
                    <Text {...colors.muted}>
                      {'    '}in {Tok(t.usage.input)}
                      {t.usage.input > 0 ? ` (${Math.round((t.usage.cached / t.usage.input) * 100)}% cached)` : ''} · out {Tok(t.usage.output)}
                      {t.usage.usd === null ? ' · no price' : <Text> · {Usd(t.usage.usd, t.usage.billing)}</Text>}
                      {t.usage.peak && <Text bold {...colors.critical}> peak</Text>}
                      {isFinished(t) && t.ctx !== null && t.ctx.peak > 0 && (
                        <Text>
                          {' · peak ctx '}{Tok(t.ctx.peak)}
                          {t.ctx.window !== null ? ` (${Math.round((t.ctx.peak / t.ctx.window) * 100)}%)` : ''}
                        </Text>
                      )}
                    </Text>
                  )}
                  {isFinished(t) && t.checkTiming !== null && (
                    <Text {...colors.muted}>
                      {'    '}check waited {fmtElapsed(t.checkTiming.waitMs) || '0s'} · ran {fmtElapsed(t.checkTiming.runMs) || '0s'}
                    </Text>
                  )}
                  {isRunning(t) && t.pctText !== '' && (
                    <Text>
                      {'    '}<Text bold {...workerStyle(colors, t.worker)}>▰ {t.pctText}</Text>
                      {t.step !== '' && ` ${t.step}`}
                      <Text {...colors.muted}>{t.pct === 100 ? ' · finishing' : t.etaMs > 0 ? ` · ${fmtEta(t.etaMs)}` : ''}</Text>
                    </Text>
                  )}
                  {isRunning(t) && t.ctx !== null && t.ctx.now > 0 && (() => {
                    const pct = t.ctx.window !== null ? Math.round((t.ctx.now / t.ctx.window) * 100) : null
                    return (
                      <Text {...colors.muted}>
                        {'    '}ctx {Tok(t.ctx.now)}
                        {t.ctx.window !== null && (
                          <Text>
                            {' / '}{Tok(t.ctx.window)}{' '}
                            <Text {...colors[ctxPctTone(pct!)]}>({pct}%)</Text>
                          </Text>
                        )}
                      </Text>
                    )
                  })()}
                  {isRunning(t) &&
                    t.progress !== '' &&
                    wrapCells(t.progress, detailWidth, MAX_LINES.progress).map((line, i) => (
                      <Text>
                        {'    '}
                        {i === 0 ? <Text {...colors.running}>↻</Text> : ' '} {line}
                      </Text>
                    ))}
                  {isRunning(t) &&
                    t.lastCmd !== '' &&
                    wrapCells(t.lastCmd, detailWidth, MAX_LINES.command).map((line, i) => (
                      <Text {...colors.muted}>
                        {'    '}
                        {i === 0 ? '$' : ' '} {line}
                      </Text>
                    ))}
                  {isRunning(t) && t.phase !== '' && (
                    <Text {...colors.muted}>{'    '}{[t.phase, fmtElapsed(now - t.phaseMs)].filter(Boolean).join(' · ')}</Text>
                  )}
                  {isRunning(t) && t.phase === '' && t.logMs > 0 && now - t.logMs > QUIET_MS && (
                    <Text {...(now - t.logMs >= RED_QUIET_MS ? colors.critical : colors.muted)}>
                      {'    '}no output for {fmtElapsed(now - t.logMs)}
                    </Text>
                  )}
                  {t.summary !== '' &&
                    isFinished(t) &&
                    wrapCells(t.summary, detailWidth, MAX_LINES.summary).map((line, i) => (
                      <Text {...colors.muted}>
                        {'    '}
                        {i === 0 ? '↳' : ' '} {line}
                      </Text>
                    ))}
                </Box>
              ))]
              })}
          </Box>
        ))}
      </Box>
    )
  }).catch(($, e) => {
    const { Box } = $.ui.resolve(e)
    return <Box/>
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    // A run stays in the band while a task runs or its newest work still needs review or fixes.
    const runs = await read($, runsAtom)
    const attempts = lineage(runs)
    const active = runs.filter(r => isOpen(r, attempts))
    // Claude's own subagents count while one is still going; a finished one leaves the band quiet.
    const activeAgents = (await read($, agentsAtom)).filter(isAgentActive)
    // Work waiting for the user keeps the band up even after its run has finished.
    const asks = inboxOf(runs, attempts, await read($, sentAtom)).length
    const auto = await read($, autoAtom)
    const showAuto = !!activeId(auto)
    if (e.props.hasSurvey || (!showAuto && active.length === 0 && activeAgents.length === 0 && asks === 0)) return next(e)
    const colors = currentColors(await read($, themeAtom))
    const { Box, Text } = $.ui.resolve(e)
    const now = await $.clock.now()
    const info = showAuto && auto ? autoInfo(auto, runs, activeAgents, now) : null
    // One line across all runs, short enough for a docked pane: what needs you, most urgent first. The bar's number
    // already says what is accepted; the pane has the per-run detail.
    const inBand = active.flatMap(r => r.tasks)
    const tasks = [...new Set(inBand.map(attempts.newestOf))]
    const running = inBand.filter(isRunning)
    // Canceled work is no longer planned. Only accepted work fills the bar, so a full bar means all of it passed.
    const planned = tasks.length - tasks.filter(isCanceled).length
    const accepted = tasks.filter(isDone).length
    const filled = planned > 0 ? Math.floor((accepted / planned) * BAND_BAR) : 0
    const counts = ([
      [isQueued, '○', 'queued', 'queued'],
      [isFailed, '✗', 'failed', 'failed'],
      [needsFixes, '!', 'fix', 'needsFixes'],
      [needsReview, '◇', 'review', 'needsReview'],
    ] as const).map(([test, sign, label, tone]) => ({ n: tasks.filter(test).length, sign, label, tone })).filter(c => c.n > 0)
    const only = running.length === 1 ? running[0]! : undefined
    const parts = [
      asks > 0 && <Text {...colors.toDecide} bold>⚖️ {asks} to decide</Text>,
      planned > 0 && (
        <Text>
          <Text {...colors.done}>{'█'.repeat(filled)}</Text>
          <Text {...colors.muted}>{'░'.repeat(BAND_BAR - filled)}</Text>
          <Text> {accepted}/{planned}</Text>
        </Text>
      ),
      only && (
        <Text>
          <Text {...colors.running}>◐ {only.title.length > 20 ? `${only.title.slice(0, 19)}…` : only.title}</Text>
          <Text> </Text>
          <Text bold {...workerStyle(colors, only.worker)}>{only.worker}</Text>
          <Text {...colors.muted}> {fmtElapsed(now - only.startedMs)}</Text>
        </Text>
      ),
      running.length > 1 && (
        <Text>
          <Text {...colors.running}>◐ running</Text>
          <Text {...colors.muted}> ×{running.length}</Text>
        </Text>
      ),
      ...counts.map(c => (
        <Text>
          <Text {...colors[c.tone]}>{c.sign} {c.label}</Text>
          <Text {...colors.muted}> ×{c.n}</Text>
        </Text>
      )),
      activeAgents.length > 0 && (
        <Text {...(activeAgents.some(isAgentRunning) ? colors.running : colors.queued)}>
          ◐ agents<Text {...colors.muted}> ×{activeAgents.length}</Text>
        </Text>
      ),
    ].filter(Boolean)
    return (
      <Box flexDirection="row" flexWrap="wrap">
        {info && <Text bold {...colors[info.prefixTone]}>∞ auto</Text>}
        {auto && info && planned === 0 && <Text> · {auto.state.tasks_started}/{auto.state.max_tasks} · {info.remaining.replace(' ', '')} left</Text>}
        {info && parts.length > 0 && <Text> · </Text>}
        {parts.length > 0 && <Text {...colors.brand} bold>⇉ muster </Text>}
        {parts.map((part, i) => (
          <Text>
            {part}
            {i < parts.length - 1 && <Text {...colors.muted}> | </Text>}
          </Text>
        ))}
      </Box>
    )
  }).catch(($, e, next) => next(e))
}
