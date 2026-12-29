export type Task = {
  id: string
  title: string
  worker: string
  // The worker's model and reasoning effort when known, e.g. 'gpt-6-astra high'; else ''.
  model: string
  branch: string
  session: string
  goalId: string
  autoRefused: boolean
  status: string
  // 'reviewed', 'needs review' or 'needs fixes' for a done task with a recorded diff (review.md vs meta's
  // changes_sha256); else ''.
  review: string
  startedMs: number
  queuedMs: number
  after: string[]
  priority: number
  // `<run>/<task>` of the attempt this task reruns (meta's `retry_of`); else ''.
  retryOf: string
  workerExitedMs: number
  finishedMs: number
  summary: string
  reason: string
  logPath: string
  usage: Usage | null
  usageUnreadable: boolean
  // Per-call context tokens (live `now`, max `peak`, and known `window`), from `ctx` or finished `usage`.
  ctx: TaskCtx | null
  progress: string
  lastCmd: string
  // Progress the worker printed as it went ("12/40 (30%)") and an ETA from its rate, both best effort.
  pct: number | null
  pctText: string
  // The step the worker said it starts now, from the same line ("Progress: 4/5 run the iOS tests"); else ''.
  step: string
  etaMs: number
  logMs: number
  // What a running task does once its worker has exited (the done check, saving results), and since when; else ''.
  phase: string
  phaseMs: number
  // Queue wait and execution time in ms of the latest completed done check (meta check_timing); null when absent, invalid or interrupted.
  checkTiming: { waitMs: number; runMs: number } | null
  // decision.md, open while `decided` is ''; else null.
  decision: Decision | null
}
// A question Claude hands the user, from decision.md, in the user's language.
// `decided` is the `Decided:` line's value once answered, else ''.
export type Decision = { question: string; context: string; options: string[]; recommend: string; decided: string }
export type TaskCtx = { now: number; peak: number; window: number | null }
export type Usage = {
  model: string
  input: number
  cached: number
  output: number
  usd: number | null
  billing: 'subscription' | 'metered' | 'unknown'
  peak?: boolean
  api_s?: number
  ctx_peak?: number
  ctx_window?: number
}
export type Run = { name: string; tasks: Task[] }
export type AutoState = {
  version: 1
  id: string
  session_id: string
  status: 'active' | 'complete' | 'blocked' | 'time_limited' | 'task_limited' | 'budget_limited' | 'stopped'
  started: string
  started_at: number
  deadline: string
  deadline_at: number
  max_tasks: number
  max_attempts?: number
  budget_tokens: number | null
  tasks_started: number
  attempts_started: number
  last_cycle_kind: '' | 'progress' | 'verified_wait' | 'no_progress'
  cycle_at: number
  acceptance_done: number
  acceptance_total: number
  blocker_key: string
  blocker_streak: number
  no_progress: number
  ended: string
  ended_at: number
  end_reason: string
}
export type AutoDecision = {
  kind: 'decision'
  decision_id?: string
  by?: 'agent' | 'user'
  goal_id: string
  at: string
  task?: string
  question: string
  choice: string
  why: string
  alternatives?: string
  risk?: string
  outcome?: {
    at: string
    action: string
    result: string
    status?: 'succeeded' | 'failed' | 'unverified'
    evidence?: string
  }
}
export type AutoGoal = {
  state: AutoState
  path: string
  title: string
  decisions: (AutoDecision | null)[]
  decisionNotes: string[]
  summary: string
}
// One worktree a session's tasks ran in, from `muster.py worktrees <session>`. `removed`: the folder is gone.
export type Worktree = {
  path: string
  state: 'in use' | 'dirty' | 'unmerged' | 'merged' | 'unknown' | 'removed'
  branch?: string
  slot?: boolean
  mb?: number
  commits?: number
}
// Free space on the volume of the session's worktrees, and the runner's `minFreeGB` (0: off).
export type Disk = { free_gb: number; min_free_gb: number }

// One quota window of a worker (e.g. 5h or 7d), from `muster.py workers --json`.
export type WorkerWindow = { label: string; left_percent: number; resets_at: number }
export type WorkerBalance = { available: boolean; currency: string; total: number }
export type WorkerQuota = {
  name: string
  type: string
  billing: string
  left_percent: number | null
  resets_at: number
  out_until: number
  plan: string | null
  source: string | null
  credits: boolean
  observed: number
  windows: WorkerWindow[]
  balance_provider: 'opencode-go' | 'deepseek' | null
  balance: WorkerBalance | null
  error: string | null
}

export type StatsTable = {
  columns: string[]
  short: string[]
  keys: number
  has_small: boolean
  note: string | null
  rows: { cells: string[]; bar: number; small: boolean; section: string | null }[]
}
export type StatsView = {
  version: 3
  today: string
  legacy_note: string | null
  days: Record<string, number>
  labels: {
    tabs: string[]
    weekdays: string[]
    less: string
    more: string
    shades: string
    pane_hint: string
  }
  weeks: { days: string[]; month: string; starts_month: boolean; first_label: boolean }[]
  ranges: {
    name: string
    hotkey: string
    metrics: [string, string][]
    usage: string
    types: string | null
    fun: string
    tables: { Repos: StatsTable; Workers: StatsTable; Models: StatsTable }
    sample_note: string | null
  }[]
}
export type StatsState = { loading: true } | { error: string } | { view: StatsView; tab: number; range: number }

// One subagent the session spawned (the Agent tool), as `$.agent.list()` reports it.
export type Agent = {
  id: string
  description: string
  type: string
  status: string
  parentId?: string
  spawnedBy?: string
  name?: string
}

export type ThemeState = { applied: string; preview: string | null }

declare module 'claude-code' {
  interface PluginState {
    'muster': {
      theme: Shaped<ThemeState>
      runs: Shaped<Run[]>
      auto: Shaped<AutoGoal | null>
      stats: Shaped<StatsState | null>
      agents: Shaped<Agent[]>
      notified: Shaped<string[]>
      reminded: Shaped<string[]>
      nudged: Shaped<string[]>
      sent: Shaped<Record<string, string>>
      folds: Shaped<Record<string, boolean>>
      worktrees: Shaped<{ checkedMs: number; items: Worktree[]; disk: Disk | null } | null>
      workers: Shaped<{ checkedMs: number; refreshing?: boolean; items: WorkerQuota[] } | null>
    }
  }
}
