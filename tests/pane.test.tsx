import { expect, mock, test } from 'claude-code/testing'
import { themeCatalog, themeKey, themeLabel, themes } from '../hooks/theme'

const R = '/h/.muster/runs'
const files: Record<string, string> = {
  [`${R}/20261105-1130-x/A/status`]: 'done\n',
  [`${R}/20261105-1130-x/A/meta`]: 'worker=codex-a\ntype=codex\ncwd=/x\nsession=S1\nstarted=2026-11-05 11:30:00\nfinished=2026-11-05 11:31:40\nexit=0\n',
  [`${R}/20261105-1130-x/A/result.md`]: '## Summary\nretry logic added, see [report.md](/h/.muster/runs/x/A/report.md)\n',
  [`${R}/20261101-0900-old/Z/status`]: 'done\n',
  [`${R}/20261101-0900-old/Z/meta`]: 'worker=codex-b\ntype=codex\nsession=S1\nstarted=2026-11-05 11:00:00\n',
  [`${R}/20261105-1130-x/A/prompt.md`]: '# Task: add `retry` backoff\n\nRules...\n',
  ['/x/.git']: 'gitdir: /repo/.git/worktrees/x\n',
  ['/repo/.git/worktrees/x/HEAD']: 'ref: refs/heads/feat/retry\n',
  [`${R}/20261104-0800-foreign/F/status`]: 'running\n',
  [`${R}/20261104-0800-foreign/F/meta`]: 'worker=codex-c\ntype=codex\nsession=OTHER\nstarted=2026-11-05 11:00:00\n',
  [`${R}/20261105-1130-x/A/usage`]: '{"model":"gpt-6-astra","input":1508687,"cached":1431680,"output":14136,"usd":2.9085,"billing":"subscription"}',
  [`${R}/20261105-1130-x/B/usage`]: '{"model":"deepseek-flash","input":28449,"cached":0,"output":3,"usd":0.0085,"billing":"metered","peak":true}',
  [`${R}/20261105-1130-x/G/status`]: 'running\n',
  [`${R}/20261105-1130-x/G/meta`]: 'worker=codex-b\ntype=codex\ncwd=/x\nsession=S1\nstarted=2026-11-05 11:30:00\n',
  [`${R}/20261105-1130-x/G/log.txt`]: "exec\n/bin/zsh -lc 'npm test -- retry' in /x\n succeeded in 1s:\nok\n\ncodex\nRetry tests pass, now updating `README`.\n\nhook: PreToolUse\n",
  [`${R}/20261105-1130-x/B/stream.jsonl`]: "{\"type\": \"assistant\", \"message\": {\"content\": [{\"type\": \"tool_use\", \"name\": \"Read\", \"input\": {\"file_path\": \"/x/README.md\"}}]}}\n{\"type\": \"assistant\", \"message\": {\"content\": [{\"type\": \"text\", \"text\": \"Read README, starting the review.\"}]}}\n",
  [`${R}/20261105-1130-x/L/status`]: 'running\n',
  [`${R}/20261105-1130-x/L/meta`]: 'worker=codex-a\ntype=codex\ncwd=/x\nsession=S1\npid=4242\nstarted=2026-11-05 11:30:00\n',
  [`${R}/20261105-1130-x/L/prompt.md`]: '# Lost task\n',
  [`${R}/20261105-1130-x/P/prompt.md`]: '# Queued task\n',
  [`${R}/20261105-1130-x/B/status`]: 'running\n',
  [`${R}/20261105-1130-x/B/meta`]: 'worker=deepseek\ntype=claude\ncwd=/x\nsession=S1\nstarted=2026-11-05 11:30:00\n',
}
const dir = (name: string) => ({ name, kind: 'dir' as const, size: 0, mtimeMs: 0, isLink: false })
const PANE = {
  plugin: 'muster', component: 'Pane', requestId: 'muster',
  props: { title: 'Muster', isFocused: false, bodyColumns: 50, placement: 'dock', scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const

test('the pane shows each task of the newest run', { timeoutMs: 30_000 }, async ($, on) => {
  on('command.register', () => ({ value: { command: 'muster-panel' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('env.get', (_, e: any) => ({ value: e.name === 'HOME' ? '/h' : 'S1' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.list', (_, e: any) => ({
    value: e.path === R ? [dir('20261101-0900-old'), dir('20261104-0800-foreign'), dir('20261105-1130-x')] : e.path.endsWith('-x') ? [dir('A'), dir('B'), dir('G'), dir('L'), dir('P'), dir('notes')] : e.path.endsWith('-old') ? [dir('Z')] : e.path.endsWith('-foreign') ? [dir('F')] : [],
  }))
  on('fs.read', (_, e: any) => (e.path in files ? { value: files[e.path]! } : { deny: 'ENOENT' }))
  on('clock.every', () => ({ value: undefined }))
  on('clock.now', () => ({ value: new Date('2026-11-05T11:32:00').getTime() }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('session.id', () => ({ value: 'S1' }))
  on('process.run', (_, e: any) => ({ value: processReport('', e.argv[2] === '4242' ? 1 : 0) }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Button', text: /20261105-1130-x/ }))?.text).toMatch(/▾ 20261105-1130-x/)
    expect((await ui.find({ type: 'Text', text: /add retry/ }))?.text).toMatch(/✓ add retry backoff/)
    expect((await ui.find({ type: 'Text', text: /A · codex-a/ }))?.text).toMatch(/A · codex-a · gpt-6-astra · 1m40s · ⎇ feat\/retry/)
    expect((await ui.find({ type: 'Text', text: /retry logic/ }))?.text).toMatch(/↳ retry logic added, see report\.md$/)
    expect((await ui.find({ type: 'Text', text: /B · deepseek/ }))?.text).toMatch(/B · deepseek · deepseek-flash · \d/)
    expect((await ui.find({ type: 'Button', text: /20261101-0900-old/ }))?.text).toMatch(/[▸▾] 20261101-0900-old 1 done$/)
    expect(await ui.find({ type: 'Button', text: /foreign/ })).toBeUndefined()
    // A folder with no status, meta or prompt.md (Claude's notes) is not a queued task.
    expect(await ui.find({ type: 'Text', text: /notes/ })).toBeUndefined()
    expect((await ui.find({ type: 'Text', text: /in 1\.51M/ }))?.text).toMatch(/in 1\.51M \(95% cached\) · out 14k · ≈\$2\.91/)
    expect((await ui.find({ type: 'Text', text: /in 28k/ }))?.text).toMatch(/out 3 · \$0\.0085 peak/)
    expect((await ui.find({ type: 'Text', text: /Σ 1\.55M/ }))?.text).toMatch(/Σ 1\.55M tokens · \$0\.0085 billed · ≈\$2\.91 sub/)
    // The session line on top: the foreign run stays out; cache rate and the worker split by tokens, biggest first.
    expect((await ui.find({ type: 'Text', text: /runs · / }))?.text).toMatch(/^Σ 2 runs · \d+ tasks$/)
    expect((await ui.find({ type: 'Text', text: /cached · / }))?.text).toMatch(/^ {2}1\.55M tokens · 93% cached · \$0\.0085 billed/)
    expect((await ui.find({ type: 'Text', text: /codex-a +━/ }))?.text).toMatch(/^ {2}codex-a {3}━{10} {3}98%  141 tok\/s  95% cached$/)
    expect((await ui.find({ type: 'Text', text: /deepseek +╸/ }))?.text).toMatch(/^ {2}deepseek {2}╸─{9} {4}2% {11} {2}0% cached$/)
    expect((await ui.find({ type: 'Text', text: /codex-a: / }))?.text).toMatch(/codex-a: 1\.52M tokens · ≈\$2\.91 sub/)
    // No empty subtotal row is drawn for a worker without usage.
    expect(await ui.find({ type: 'Text', text: /^\s*codex-b: $/ })).toBeUndefined()
    expect((await ui.find({ type: 'Text', text: /Retry tests/ }))?.text).toMatch(/↻ Retry tests pass, now updating README\./)
    expect((await ui.find({ type: 'Text', text: /npm test/ }))?.text).toMatch(/\$ npm test -- retry$/)
    expect((await ui.find({ type: 'Text', text: /Read README/ }))?.text).toMatch(/↻ Read README, starting the review\./)
    expect((await ui.find({ type: 'Text', text: /Read \/x\/README/ }))?.text).toMatch(/\$ Read \/x\/README\.md/)
    expect((await ui.find({ type: 'Text', text: /Lost task/ }))?.text).toMatch(/✗ Lost task/)
    expect((await ui.find({ type: 'Text', text: /L · / }))?.text).toMatch(/failed: lost/)
    // Tasks sit under status sections: running first, then not yet started, failed, done.
    const heads = (await ui.findAll({ type: 'Button' })).map((r: any) => r.text as string).filter(r => /^\s*▾ \w+ · \d+$/.test(r))
    expect(heads.slice(0, 4).map(h => h.trim())).toEqual(['▾ Running · 2', '▾ Queued · 1', '▾ Failed · 1', '▾ Done · 1'])
    // A task with no meta yet has no start time, so no elapsed time is shown.
    expect((await ui.find({ type: 'Text', text: /P · / }))?.text).toMatch(/P · \? · pending · P0$/)
    expect((await ui.find({ type: 'Text', text: /○/ }))?.text).toMatch(/○ /)
    // A section folds on its own; the rest of the run stays.
    await ui.press({ key: 'section:20261105-1130-x/Done' })
    expect(await ui.find({ type: 'Text', text: /retry logic/ })).toBeUndefined()
    expect((await ui.find({ type: 'Button', text: /Done · 1/ }))?.text).toMatch(/▸ Done · 1/)
    expect((await ui.find({ type: 'Text', text: /Lost task/ }))?.text).toMatch(/✗ Lost task/)
    await ui.press({ key: 'expand-all' })
    // Folding the newest run hides its rows; expanding all brings them back.
    await ui.press({ key: 'run:20261105-1130-x' })
    expect(await ui.find({ type: 'Text', text: /retry logic/ })).toBeUndefined()
    await ui.press({ key: 'expand-all' })
    expect((await ui.find({ type: 'Text', text: /retry logic/ }))?.text).toMatch(/↳ retry logic added, see report\.md$/)
    await ui.unmount()
  }
})

test('the band above the prompt colors each running run', async ($, on) => {
  on('command.register', () => ({ value: { command: 'muster-panel' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('env.get', (_, e: any) => ({ value: e.name === 'HOME' ? '/h' : 'S1' }))
  on('fs.exists', () => ({ value: true }))
  on('fs.list', (_, e: any) => ({ value: e.path === R ? [dir('20261105-1130-x')] : e.path.endsWith('-x') ? [dir('A'), dir('B'), dir('G'), dir('L')] : [] }))
  on('fs.read', (_, e: any) => (e.path in files ? { value: files[e.path]! } : { deny: 'ENOENT' }))
  on('clock.every', () => ({ value: undefined }))
  on('clock.now', () => ({ value: new Date('2026-11-05T11:32:00').getTime() }))
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('session.id', () => ({ value: 'S1' }))
  on('process.run', (_, e: any) => ({ value: processReport('', e.argv[2] === '4242' ? 1 : 0) }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ui = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })

  expect(await ui.find({ type: 'Text', text: /codex-a/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /1\/4/ }))?.text).toMatch(/1\/4/)
  expect((await ui.find({ type: 'Text', text: /running/ }))?.text).toMatch(/◐ running ×2/)
  await ui.unmount()
})

test('a muster prompt opens the pane; other prompts do not', async ($, on) => {
  const clock = mock.clock(on)
  const opened: string[] = []
  const registered: string[] = []
  on('command.register', (_, e) => {
    registered.push(e.name)
    return { value: { command: e.name } }
  })
  on('ui.open', (_, e: any) => {
    opened.push(e.id)
    return { value: { isPlaced: true } }
  })
  on('env.get', () => ({ value: undefined }))
  on('fs.exists', () => ({ value: false }))
  on('fs.read', () => ({ deny: 'ENOENT' }))
  on('ui.status', () => ({ value: undefined }))
  on('session.id', () => ({ value: 'S1' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('prompt.submit', (_, e: any) => ({ text: e.text }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.settle()
  expect(registered).toContain('muster-stats')

  await $.prompt.submit({ text: 'fix the login bug', wait: false, origin: { kind: 'composer' } })
  await $.prompt.submit({ text: '/muster-stats', wait: false, origin: { kind: 'composer' } })
  expect(opened).toEqual([])
  await $.prompt.submit({ text: '/muster profile the slowest tests', wait: false, origin: { kind: 'composer' } })
  await $.prompt.submit({ text: 'muster: audit the serial group', wait: false, origin: { kind: 'composer' } })
  expect(opened).toEqual(['muster', 'muster'])
})

// A small engine stand-in over an in-memory runs folder, for the cases below.
const mountWith = async (
  $: any,
  on: any,
  tree: Record<string, string>,
  opts: {
    config?: string; session?: string; clock?: boolean; agents?: any[]; toasts?: string[]; run?: (argv: string[]) => any
    registered?: { name: string; immediate?: boolean; argumentHint?: string }[]; opened?: string[]
  } = {},
) => {
  const dirs = new Map<string, Set<string>>()
  for (const path of Object.keys(tree)) {
    const parts = path.split('/')
    for (let i = 1; i < parts.length; i++) {
      const parent = parts.slice(0, i).join('/') || '/'
      if (!dirs.has(parent)) dirs.set(parent, new Set())
      if (i < parts.length - 1) dirs.get(parent)!.add(parts[i]!)
    }
  }
  on('command.register', (_: any, e: any) => {
    opts.registered?.push(e)
    return { value: { command: e.name } }
  })
  on('ui.open', (_: any, e: any) => {
    opts.opened?.push(e.id)
    return { value: { isPlaced: true } }
  })
  on('env.get', (_: any, e: any) => ({ value: e.name === 'HOME' ? '/h' : undefined }))
  on('fs.exists', (_: any, e: any) => ({ value: dirs.has(e.path) || e.path in tree }))
  on('fs.list', (_: any, e: any) => ({
    value: [...(dirs.get(e.path) ?? [])].map(name => ({ name, kind: 'dir', size: 0, mtimeMs: 0, isLink: false })),
  }))
  on('fs.read', (_: any, e: any) =>
    e.path === '/h/.muster/config.json' && opts.config !== undefined
      ? { value: opts.config }
      : e.path in tree
        ? { value: tree[e.path] }
        : { deny: 'ENOENT' },
  )
  if (!opts.clock) {
    on('clock.every', () => ({ value: undefined }))
    on('clock.now', () => ({ value: new Date('2026-11-05T11:32:00').getTime() }))
  }
  on('ui.status', () => ({ value: undefined }))
  on('ui.toast', (_: any, e: any) => {
    opts.toasts?.push(JSON.stringify(e))
    return { value: undefined }
  })
  on('session.id', () => ({ value: opts.session ?? 'S1' }))
  on('agent.list', () => ({ value: opts.agents ?? [] }))
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin', CLAUDE_CODE_SESSION_ID: opts.session ?? 'S1' } }))
  on('process.run', (_: any, e: any) => ({ value: opts.run?.(e.argv) ?? { stdout: '', stderr: '', exitCode: 0 } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
}

const task = (status: string, extra = '') => ({ status: `${status}\n`, meta: `worker=w1\ntype=codex\nsession=S1\nstarted=2026-11-05 11:00:00\n${extra}` })
const tree = (root: string, runs: Record<string, Record<string, { status: string; meta: string; title?: string }>>) => {
  const out: Record<string, string> = {}
  for (const [run, tasks] of Object.entries(runs))
    for (const [id, t] of Object.entries(tasks)) {
      out[`${root}/${run}/${id}/status`] = t.status
      out[`${root}/${run}/${id}/meta`] = t.meta
      out[`${root}/${run}/${id}/prompt.md`] = `# ${t.title ?? `task ${id}`}\n`
    }
  return out
}

test('runsDir comes from the config file', async ($, on) => {
  await mountWith($, on, tree('/data/runs', { '20261105-0900-custom': { A: task('done') } }), {
    config: JSON.stringify({ runsDir: '/data/runs' }),
  })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: /custom/ }))?.text).toMatch(/20261105-0900-custom/)
  await ui.unmount()
})

test('runsDir is read from a config with // comments', async ($, on) => {
  await mountWith($, on, tree('/data/runs', { '20261105-0900-custom': { A: task('done') } }), {
    config: '{\n  // where runs go\n  "runsDir": "/data/runs" // not "~/x"\n}',
  })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: /custom/ }))?.text).toMatch(/20261105-0900-custom/)
  await ui.unmount()
})

test('a finished run starts folded, a running one open', async ($, on) => {
  await mountWith(
    $,
    on,
    tree('/h/.muster/runs', {
      '20261105-0900-old': { A: { ...task('done'), title: 'old work' } },
      '20261105-1000-live': { B: { ...task('running', 'pid=0\n'), title: 'live work' } },
    }),
  )
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: /old/ }))?.text).toMatch(/^▸/)
  expect((await ui.find({ type: 'Button', text: /live/ }))?.text).toMatch(/^▾/)
  expect(await ui.find({ type: 'Text', text: /old work/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /live work/ }))?.text).toMatch(/… live work/)
  await ui.unmount()
})

test('a prompt with no title line shows its first prose line, not the bare task id', async ($, on) => {
  const t = tree('/h/.muster/runs', {
    '20261105-1000-x': { A: { ...task('running', 'pid=0\n') }, B: { ...task('running', 'pid=0\n') } },
  })
  t['/h/.muster/runs/20261105-1000-x/A/prompt.md'] = 'Rules for this task:\n- Do not push.\n'
  t['/h/.muster/runs/20261105-1000-x/B/prompt.md'] = 'Fix the workflow timeline\nRules for this task:\n- Do not push.\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /… Fix the workflow timeline/ }))?.text).toMatch(/… Fix the workflow timeline/)
  expect((await ui.find({ type: 'Text', text: /… A$/ }))?.text).toMatch(/… A$/)
  expect(await ui.find({ type: 'Text', text: /Rules for this task/ })).toBeUndefined()
  await ui.unmount()
})

test('a running task shows only the progress it declared, not numbers from command output', async ($, on) => {
  const t = tree('/h/.muster/runs', {
    '20261105-1000-x': { A: { ...task('running', 'pid=0\n'), title: 'building' }, B: { ...task('running', 'pid=0\n'), title: 'reading' } },
  })
  t['/h/.muster/runs/20261105-1000-x/A/log.txt'] = 'codex\nbuilding\nProgress: 12/40\nStep 39/40: compiling serde\n/dev/disk3s1 460Gi 350Gi 70Gi 84% 6.3M 735M 1% /System/Volumes/Data\n'
  t['/h/.muster/runs/20261105-1000-x/B/log.txt'] = 'reading /Users/x/sessions/2026/11/05/log.txt\nversion 1.2/3 ok\nStep 3/7 done, 45% cached\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /▰ 12\/40 \(30%\)/ }))?.text).toMatch(/▰ 12\/40 \(30%\)$/)
  expect(await ui.find({ type: 'Text', text: /Progress:/ })).toBeUndefined()
  expect(await ui.findAll({ type: 'Text', text: /^    ▰/ })).toHaveLength(1)
  await ui.unmount()
})

test('the step a worker declares with its progress replaces its last note, and a default branch is not repeated', async ($, on) => {
  const t = tree('/h/.muster/runs', {
    '20261105-1000-x': {
      A: { ...task('running', 'pid=0\ncwd=/wa\n'), title: 'building' },
      B: { ...task('running', 'pid=0\ncwd=/wb\n'), title: 'starting' },
      C: { ...task('running', 'pid=0\n'), title: 'plain' },
    },
  })
  t['/h/.muster/runs/20261105-1000-x/A/log.txt'] = 'codex\nUpdated the existing tests and added coverage.\n\nProgress: 4/5 run the iOS unit tests\n'
  t['/h/.muster/runs/20261105-1000-x/B/log.txt'] = 'Progress: 0/3 read the parser\n'
  t['/h/.muster/runs/20261105-1000-x/C/log.txt'] = 'codex\nLooking around.\n\nProgress: 0/3\n'
  t['/wa/.git'] = 'gitdir: /repo/.git/worktrees/wa\n'
  t['/repo/.git/worktrees/wa/HEAD'] = 'ref: refs/heads/muster/A\n'
  t['/wb/.git'] = 'gitdir: /repo/.git/worktrees/wb\n'
  t['/repo/.git/worktrees/wb/HEAD'] = 'ref: refs/heads/feat/b\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /▰ 4\/5/ }))?.text).toMatch(/▰ 4\/5 \(80%\) run the iOS unit tests$/)
  expect(await ui.find({ type: 'Text', text: /Updated the existing tests/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /▰ 0\/3/ }))?.text).toMatch(/▰ 0\/3 \(0%\) read the parser$/)
  // A bare 0/N is no reading, and with no step the last note stays.
  expect((await ui.find({ type: 'Text', text: /Looking around/ }))?.text).toMatch(/↻ Looking around\.$/)
  expect((await ui.find({ type: 'Text', text: /^↻$/ }))?.props.color).toBe('suggestion')
  expect((await ui.find({ type: 'Text', text: /^\s+A · w1/ }))?.text).not.toMatch(/⎇/)
  expect((await ui.find({ type: 'Text', text: /^\s+B · w1/ }))?.text).toMatch(/⎇ feat\/b$/)
  await ui.unmount()
})

test('codex keeps the same progress row through long commands and shows only newer notes', async ($, on) => {
  const clock = mock.clock(on, { now: new Date('2026-11-05T11:32:00').getTime() })
  const t = tree(R, { '20261105-1000-x': { A: task('running', 'pid=0\n') } })
  const path = R + '/20261105-1000-x/A/log.txt'
  t[path] = 'codex\nProgress: 0/5 check the release flow\n\nexec\ncat report\n' + 'output\n'.repeat(650)
  await mountWith($, on, t, { clock: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const row = await ui.find({ type: 'Text', text: /▰ 0\/5 \(0%\) check the release flow$/ })
  expect(row).toBeDefined()
  expect(row?.props.dimColor).toBeUndefined()
  const count = await ui.find({ type: 'Text', text: /^▰ 0\/5 \(0%\)$/ })
  const worker = await ui.find({ type: 'Text', text: /^w1$/ })
  expect(worker?.props.color).toBeDefined()
  expect(count?.props.color).toBe(worker?.props.color)
  expect(count?.props.bold).toBe(true)
  expect(await ui.find({ type: 'Text', text: /↻|Progress:/ })).toBeUndefined()
  t[path] += 'Progress: 99% from command output\n\ncodex\nReading the report.\n'
  await clock.advance(5000)
  expect(await ui.find({ type: 'Text', text: /▰ 0\/5 \(0%\) check the release flow$/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /↻ Reading the report\./ })).toBeDefined()
  t[path] += 'codex\nProgress: 2/5 run the tests\n'
  await clock.advance(5000)
  expect(await ui.find({ type: 'Text', text: /▰ 2\/5 \(40%\) run the tests/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /↻|Progress:|check the release flow/ })).toBeUndefined()
  await ui.unmount()
})

test('a claude worker\'s progress comes from its own text, on any line, and never from a tool result', async ($, on) => {
  const meta = 'worker=w1\ntype=claude\nsession=S1\nstarted=2026-11-05 11:00:00\npid=0\n'
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: { status: 'running\n', meta, title: 'claude worker' } } })
  t['/h/.muster/runs/20261105-1000-x/A/stream.jsonl'] = [
    { type: 'assistant', message: { content: [{ type: 'text', text: 'Finished the parser.\nProgress: 3/5' }] } },
    { type: 'user', message: { content: [{ type: 'tool_result', content: 'Progress: 99%' }] } },
  ].map(e => JSON.stringify(e)).join('\n') + '\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /▰/ }))?.text).toMatch(/▰ 3\/5 \(60%\)$/)
  await ui.unmount()
})

test('a claude worker keeps its step through long tool runs and shows only newer notes', async ($, on) => {
  const clock = mock.clock(on, { now: new Date('2026-11-05T11:32:00').getTime() })
  const meta = 'worker=w1\ntype=claude\nsession=S1\nstarted=2026-11-05 11:00:00\npid=0\n'
  const t = tree(R, { '20261105-1000-x': { A: { status: 'running\n', meta, title: 'research' } } })
  const path = R + '/20261105-1000-x/A/stream.jsonl'
  const text = (text: string) => JSON.stringify({ type: 'assistant', message: { content: [{ type: 'text', text }] } }) + '\n'
  t[path] = text('Progress: 1/9 check sources') + text('Trying another source.') +
    '{"type":"system","subtype":"thinking_tokens"}\n'.repeat(450) +
    '{"type":"user","message":{"content":[{"type":"tool_result","content":"Progress: 99%"}]}}\n' +
    '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash","input":{"command":"pwd"}}]}}\n'
  await mountWith($, on, t, { clock: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /▰ 1\/9 \(11%\) check sources/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /↻ Trying another source/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /\$ pwd/ })).toBeDefined()
  t[path] += text('Progress: 8/9 write report')
  await clock.advance(5000)
  expect(await ui.find({ type: 'Text', text: /▰ 8\/9 \(89%\) write report/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /↻|check sources/ })).toBeUndefined()
  await ui.unmount()
})

test('an agy worker shows its joined text deltas and last tool call', async ($, on) => {
  const meta = 'worker=g1\ntype=agy\nsession=S1\nstarted=2026-11-05 11:00:00\npid=0\n'
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: { status: 'running\n', meta, title: 'agy worker' } } })
  const step = (s: object) => JSON.stringify({ event: 'step_update', step_update: s })
  t['/h/.muster/runs/20261105-1000-x/A/stream.jsonl'] = [
    step({ step_index: 2, step_type: 'tool', tool_name: 'write_file', tool_info: { parameters: { Path: '/x/main.go' } } }),
    step({ step_index: 3, step_type: 'agent_response', text_delta: 'Wrote the pa' }),
    step({ step_index: 3, step_type: 'agent_response', text_delta: 'rser.\nProgress: 3/5' }),
  ].join('\n') + '\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /▰/ }))?.text).toMatch(/▰ 3\/5 \(60%\)$/)
  expect(await ui.find({ type: 'Text', text: /write_file \/x\/main\.go/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /Progress:/ })).toBeUndefined()
  await ui.unmount()
})

test('an agy worker feeds update_steps into the progress bar and skips it as the last command', async ($, on) => {
  const meta = 'worker=g1\ntype=agy\nsession=S1\nstarted=2026-11-05 11:00:00\npid=0\n'
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: { status: 'running\n', meta, title: 'agy steps' } } })
  const step = (s: object) => JSON.stringify({ event: 'step_update', step_update: s })
  t['/h/.muster/runs/20261105-1000-x/A/stream.jsonl'] = [
    step({ step_index: 1, step_type: 'agent_response', text_delta: 'Exploring the repo.' }),
    step({ step_index: 2, step_type: 'tool', tool_name: 'read_file', tool_info: { parameters: { Path: '/repo/src/b.ts' } } }),
    step({
      step_index: 3,
      step_type: 'tool',
      tool_name: 'update_steps',
      tool_info: {
        parameters: {
          steps: [
            { status: 'done', title: 'Read the source' },
            { status: 'in_progress', title: 'Apply the fix' },
            { status: 'pending', title: 'Run the test suite' },
          ],
        },
      },
    }),
  ].join('\n') + '\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // Progress bar uses 1/3 (33%) from update_steps, and its active step replaces the prose note.
  expect((await ui.find({ type: 'Text', text: /▰/ }))?.text).toMatch(/▰ 1\/3 \(33%\) Apply the fix$/)
  expect(await ui.find({ type: 'Text', text: /Exploring the repo/ })).toBeUndefined()
  // The last real tool call stays visible instead of bare `update_steps`.
  expect(await ui.find({ type: 'Text', text: /read_file \/repo\/src\/b\.ts/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /\$ update_steps/ })).toBeUndefined()
  await ui.unmount()
})

test('a refused task shows as failed with its reason', async ($, on) => {
  await mountWith(
    $,
    on,
    tree('/h/.muster/runs', {
      '20261105-1000-x': {
        A: { ...task('failed: refused, worker w1 already runs 3 of 3 tasks (caps)'), title: 'over the cap' },
        B: { ...task('running', 'pid=0\n'), title: 'keeps the run open' },
      },
    }),
  )
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /over the cap/ }))?.text).toMatch(/✗ over the cap/)
  expect((await ui.find({ type: 'Text', text: /refused/ }))?.text).toMatch(/3 of 3 tasks/)
  await ui.unmount()
})

test('a failed task with no result shows the error line from its log', async ($, on) => {
  const t = tree('/h/.muster/runs', {
    '20261105-1000-x': {
      A: { ...task('failed: exit 101'), title: 'broke' },
      B: { ...task('running', 'pid=0\n'), title: 'keeps the run open' },
    },
  })
  t['/h/.muster/runs/20261105-1000-x/A/log.txt'] =
    'exec\n/bin/zsh -lc "make test" in /x\n\n2026-11-09T03:01:13.414647Z ERROR codex_core::session: failed to record rollout items: thread-store internal error: No space left on device (os error 28)\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /broke/ }))?.text).toMatch(/✗ broke/)
  expect((await ui.find({ type: 'Text', text: /ERROR codex_core/ }))?.text).toMatch(/^\s+↳ ERROR codex_core::session: failed to record/)
  await ui.unmount()
})

test('a failed task shows last_error and log_path from meta', async ($, on) => {
  await mountWith(
    $,
    on,
    tree('/h/.muster/runs', {
      '20261105-1000-x': {
        A: {
          ...task('failed: disk full (ENOSPC), 1.2G free on /', 'last_error=Error: ENOSPC: no space left on device, write\nlog_path=/h/.muster/runs/20261105-1000-x/A/log.txt\n'),
          title: 'filled the disk',
        },
        B: { ...task('running', 'pid=0\n'), title: 'keeps the run open' },
      },
    }),
  )
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /no space left/ }))?.text).toMatch(/^\s+↳ Error: ENOSPC: no space left on device/)
  expect((await ui.find({ type: 'Text', text: /^\s+log / }))?.text).toMatch(/^\s+log \/h\/\.muster\/runs\/20261105-1000-x\/A\/log/)
  await ui.unmount()
})

test('queued tasks show their dependencies and priority, in the order they will start', async ($, on) => {
  // Queued tasks have no `started` yet, so no elapsed time.
  const q = (status: string, extra: string) => ({ status: `${status}\n`, meta: `worker=w1\ntype=codex\nsession=S1\npid=0\n${extra}` })
  await mountWith(
    $,
    on,
    tree('/h/.muster/runs', {
      '20261105-1000-q': {
        A: { ...task('running', 'pid=0\npriority=7\n'), title: 'base work' },
        B: { ...q('queued, waiting for A', 'queued=2026-11-05 10:00:01\nafter=A\npriority=9\n'), title: 'needs base' },
        C: { ...q('queued, w1 runs 3 of 3', 'queued=2026-11-05 10:00:05\n'), title: 'late plain' },
        D: { ...q('queued, w1 runs 3 of 3', 'queued=2026-11-05 10:00:09\npriority=5\n'), title: 'urgent' },
        E: { ...q('queued, w1 runs 3 of 3', 'queued=2026-11-05 10:00:02\n'), title: 'early plain' },
        H: { status: 'queued, w1 runs 3 of 3, w2 runs 1 of 1\n', meta: 'workers=w1,w2\nsession=S1\npid=0\nqueued=2026-11-05 10:00:20\n', title: 'either worker' },
        F: { ...task('canceled: superseded by G'), title: 'old approach' },
      },
    }),
  )
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const titles = (await ui.findAll({ type: 'Text' })).map((r: any) => r.text as string).filter(t => /^\s*○ /.test(t)).map(t => t.trim())
  expect(titles).toEqual(['○ urgent', '○ early plain', '○ late plain', '○ either worker', '○ needs base'])
  expect((await ui.find({ type: 'Text', text: /H · / }))?.text).toMatch(/H · w1\|w2 · queued #1, w1 runs 3 of 3, w2 runs 1 of 1 · P0$/)
  expect((await ui.find({ type: 'Text', text: /B · / }))?.text).toMatch(/B · w1 · queued, waiting for A · after A · P9$/)
  expect((await ui.find({ type: 'Text', text: /D · / }))?.text).toMatch(/D · w1 · queued #1, w1 runs 3 of 3 · P5$/)
  expect((await ui.find({ type: 'Text', text: /^\s+A · w1/ }))?.text).not.toMatch(/P7|running/)
  expect((await ui.find({ type: 'Text', text: /C · / }))?.text).toMatch(/C · w1 · queued #3, /)
  expect((await ui.find({ type: 'Text', text: /old approach/ }))?.text).toMatch(/⊘ old approach/)
  expect((await ui.find({ type: 'Button', text: /Canceled/ }))?.text).toMatch(/Canceled · 1/)
  expect((await ui.find({ type: 'Button', text: /20261105-1000-q/ }))?.text).toMatch(/ 1 running · 5 queued · 1 canceled$/)
  await ui.unmount()
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /^○ queued/ }))?.text).toMatch(/^○ queued ×5/)
  expect(await band.find({ type: 'Text', text: /canceled/ })).toBeUndefined()
  await band.unmount()
})

test('the band stays out of the way when nothing runs', async ($, on) => {
  on('ui.render', ($: any, e: any) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await mountWith($, on, tree('/h/.muster/runs', { '20261105-0900-old': { A: task('done') } }))
  const ui = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await ui.find({ type: 'Text' }))?.text).toBe('engine')
  await ui.unmount()
})

test('the pane lists the session\'s Claude agents, running first and finished folded', async ($, on) => {
  await mountWith($, on, {}, {
    agents: [
      { id: 'a1', description: 'Running the full OpenUICore test suite', type: 'oh-my-claudecode:executor-high', status: 'running' },
      { id: 'a2', description: 'Searching OpenUI fixture and gallery references', type: 'oh-my-claudecode:explore', status: 'pending' },
      { id: 'a3', description: 'Older audit', type: 'Plan', status: 'completed' },
      { id: 'a4', description: 'Broken review', type: 'oh-my-claudecode:code-reviewer', status: 'failed' },
    ],
  })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: /Claude agents/ }))?.text).toMatch(/^▾ Claude agents 1 running · 1 done · 1 failed · 1 waiting$/)
  const rows = (await ui.findAll({ type: 'Text' })).map((r: any) => r.text as string).filter(t => /^\s*[✓…✗⊘○] /.test(t))
  expect(rows).toEqual(['  … Running the full OpenUICore test suite', '  ○ Searching OpenUI fixture and gallery references'])
  expect((await ui.find({ type: 'Text', text: /… Running the full/ }))?.props.color).toBe('suggestion')
  expect((await ui.find({ type: 'Text', text: /executor-high · running/ }))?.text).toMatch(/oh-my-claudecode:executor-high · running/)
  // A finished agent folds away with its kind, until the person opens it.
  expect(await ui.find({ type: 'Text', text: /Older audit/ })).toBeUndefined()
  expect((await ui.find({ type: 'Button', text: /Finished · 2/ }))?.text).toMatch(/▸ Finished · 2/)
  await ui.press({ key: 'agents/finished' })
  expect((await ui.find({ type: 'Text', text: /Older audit/ }))?.text).toMatch(/✓ Older audit/)
  expect((await ui.find({ type: 'Text', text: /Broken review/ }))?.text).toMatch(/✗ Broken review/)
  await ui.unmount()
})

test('a live Claude agent shows its latest tool call', async ($, on) => {
  await mountWith($, on, {}, {
    agents: [
      { id: 'a1', description: 'Running the suite', type: 'oh-my-claudecode:executor-high', status: 'running' },
      { id: 'a2', description: 'Waiting for the run', type: 'oh-my-claudecode:executor-high', status: 'pending' },
    ],
  })
  // A Bash call reads as its command; any other tool carries its name. No tool runs beneath the test's hooks.
  await $.tool.call({ tool: 'Bash', command: 'npm test -- retry', agentId: 'a1' } as any).catch(() => {})
  await $.tool.call({ tool: 'Read', file_path: '/x/README.md', agentId: 'a2' } as any).catch(() => {})
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /npm test -- retry/ }))?.text).toMatch(/^\s+\$ npm test -- retry$/)
  expect((await ui.find({ type: 'Text', text: /Read \/x\/README/ }))?.text).toMatch(/^\s+\$ Read \/x\/README\.md$/)
  await ui.unmount()
})

test('a Claude agents block with nothing running starts folded', async ($, on) => {
  await mountWith($, on, {}, {
    agents: [{ id: 'a1', description: 'Finished audit', type: 'Plan', status: 'completed' }],
  })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: /Claude agents/ }))?.text).toMatch(/^▸ Claude agents 0 running · 1 done · 0 failed$/)
  expect(await ui.find({ type: 'Text', text: /Finished audit/ })).toBeUndefined()
  // Opening the block still keeps finished agents behind their own fold.
  await ui.press({ key: 'agents' })
  expect((await ui.find({ type: 'Button', text: /Finished · 1/ }))?.text).toMatch(/▸ Finished · 1/)
  await ui.press({ key: 'agents/finished' })
  expect((await ui.find({ type: 'Text', text: /Finished audit/ }))?.text).toMatch(/✓ Finished audit/)
  await ui.unmount()
})

test('the band counts the Claude agents still running', async ($, on) => {
  on('ui.render', ($: any, e: any) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await mountWith($, on, {}, {
    agents: [
      { id: 'a1', description: 'live agent', type: 'Explore', status: 'running' },
      { id: 'a2', description: 'old agent', type: 'Plan', status: 'completed' },
    ],
  })
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /agents/ }))?.text).toMatch(/◐ agents ×1/)
  const agents = await band.findAll({ type: 'Text', text: /^◐ agents ×1$/ })
  expect(agents.map(row => row.props.color)).toContain('suggestion')
  await band.unmount()
})

test('another session cannot see this one\'s runs', async ($, on) => {
  await mountWith($, on, tree('/h/.muster/runs', { '20261105-0900-mine': { A: task('done') } }), { session: 'OTHER' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /No Muster runs yet/ }))?.text).toBe('No Muster runs yet.')
  await ui.unmount()
})

test('a run whose meta is not written yet shows once it is', async ($, on) => {
  const clock = mock.clock(on, { now: new Date('2026-11-05T11:32:00').getTime() })
  const t = tree('/h/.muster/runs', { '20261105-1000-new': { A: { ...task('running', 'pid=0\n'), title: 'fresh work' } } })
  const meta = t['/h/.muster/runs/20261105-1000-new/A/meta']!
  delete t['/h/.muster/runs/20261105-1000-new/A/meta'] // the runner makes the dir first, meta a moment later
  await mountWith($, on, t, { clock: true })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /No Muster runs yet/ })).toBeDefined()
  t['/h/.muster/runs/20261105-1000-new/A/meta'] = meta
  await clock.advance(5000)
  expect((await ui.find({ type: 'Button', text: /new/ }))?.text).toMatch(/20261105-1000-new/)
  await ui.unmount()
})

test('a long note wraps to at most three lines, a long command to two', async ($, on) => {
  const note = 'Shell and executor tests pass; fixing the path check that treats /var and /private/var as different places, then rerunning every runtime file and the full lint and typecheck pass before reporting.'
  const cmd = 'bash tests/run-runtime.sh tests/runtime/developer/developer-entry.test.mjs && git diff --check && git status --short && make lint'
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: { ...task('running', 'pid=0\n'), title: 'long one' } } })
  t['/h/.muster/runs/20261105-1000-x/A/log.txt'] = `exec\n/bin/zsh -lc '${cmd}' in /x\n\ncodex\n${note}\n\nhook: PreToolUse\n`
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 50 } })
  // Whole rows only: a row's colored marker is a nested Text of its own.
  const rows = (await ui.findAll({ type: 'Text' })).map((r: any) => r.text as string).filter(r => r.startsWith('    '))
  const start = rows.findIndex(r => r.includes('↻'))
  const cmdStart = rows.findIndex(r => /^\s*\$ /.test(r))
  expect(start).toBeGreaterThan(-1)
  expect(cmdStart - start).toBe(3) // three note rows, then the command
  expect(rows[start + 2]).toMatch(/…$/)
  expect(rows[cmdStart + 1]).toMatch(/…$/)
  expect(rows[cmdStart + 2] ?? '').not.toMatch(/^\s{6}\S/)
  for (const r of rows.slice(start, cmdStart + 2)) expect([...r].length).toBeLessThanOrEqual(50)
  await ui.unmount()
})

test('a done task with a recorded diff shows needs review until review.md approves that diff', async ($, on) => {
  const sha = 'a'.repeat(64)
  const meta = `changes=2 files +5 -1\nchanges_sha256=${sha}\n`
  const t = tree('/h/.muster/runs', {
    '20261117-1000-rev': {
      fresh: { ...task('done', meta), title: 'Fresh fix' },
      stale: { ...task('done', meta), title: 'Stale review' },
      good: { ...task('done', meta), title: 'Good review' },
      template: { ...task('done', meta), title: 'Template copied' },
      quoted: { ...task('done', meta), title: 'Quoted approval' },
      bold: { ...task('done', meta), title: 'Bold label' },
      legacy: { ...task('done'), title: 'Legacy task' }, // before muster recorded diffs: no review state
      live: { ...task('running', meta), title: 'Still going' },
    },
  })
  t['/h/.muster/runs/20261117-1000-rev/stale/review.md'] = `Verdict: Approved\nchanges-sha256: ${'c'.repeat(64)}\n`
  t['/h/.muster/runs/20261117-1000-rev/good/review.md'] = `Reviewer: subagent\nVerdict: Approved\nchanges-sha256: ${sha}\n`
  t['/h/.muster/runs/20261117-1000-rev/quoted/review.md'] = `> Verdict: Approved\nVerdict: Needs fixes\nchanges-sha256: ${sha}\n`
  t['/h/.muster/runs/20261117-1000-rev/bold/review.md'] = `**Verdict**: Approved\nchanges-sha256: ${sha}\n`
  t['/h/.muster/runs/20261117-1000-rev/template/review.md'] = `Verdict: <Approved, or Needs fixes>\nchanges-sha256: ${sha}\n`
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const line = async (title: RegExp) => (await ui.find({ type: 'Text', text: title }))?.text ?? ''
  expect(await line(/Fresh fix/)).toMatch(/needs review/)
  expect(await line(/Stale review/)).toMatch(/needs review/)
  expect(await line(/Good review/)).not.toMatch(/needs review/)
  expect(await line(/Template copied/)).toMatch(/needs review/)
  expect(await line(/Quoted approval/)).toMatch(/needs fixes/)
  expect(await line(/Bold label/)).not.toMatch(/needs review/)
  expect(await line(/Legacy task/)).not.toMatch(/needs review/)
  expect(await line(/Still going/)).not.toMatch(/needs review/)
  const color = async (text: RegExp) => (await ui.find({ type: 'Text', text }))?.props.color
  expect(await color(/▾ Running ·/)).toBe('suggestion')
  expect(await color(/… Still going/)).toBe('suggestion')
  expect(await color(/▾ Needs review ·/)).toBe('warning')
  expect(await color(/◇ Fresh fix/)).toBe('warning')
  await ui.unmount()
})

test('the band sums every run on one line and folds several running tasks into a count', async ($, on) => {
  await mountWith($, on, tree('/h/.muster/runs', {
    '20261117-1200-a': { one: { ...task('running'), title: 'First long task' }, two: task('running'), bad: task('failed') },
    '20261117-1300-b': { three: task('running'), worse: task('failed') },
  }))
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /running/ }))?.text).toMatch(/◐ running ×3/)
  expect((await band.find({ type: 'Text', text: /^◐ running$/ }))?.props.color).toBe('suggestion')
  expect(await band.find({ type: 'Text', text: /First long task/ })).toBeUndefined()
  expect((await band.find({ type: 'Text', text: /^✗ failed/ }))?.text).toMatch(/^✗ failed ×2/)
  expect((await band.find({ type: 'Text', text: /0\/5/ }))?.text).toMatch(/░{8} 0\/5/)
  await band.unmount()
})

test('the band bar fills only for accepted work and leaves canceled tasks out', async ($, on) => {
  const sha = 'a'.repeat(64)
  const t = tree('/h/.muster/runs', {
    '20261117-1400-bar': {
      ok: task('done'),
      wait: task('done', `changes=1 files +1 -0\nchanges_sha256=${sha}\n`),
      bad: task('failed'),
      live: task('running'),
      gone: task('canceled'),
    },
  })
  await mountWith($, on, t)
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /1\/4/ }))?.text).toMatch(/█{2}░{6} 1\/4/)
  expect((await band.find({ type: 'Text', text: /^◐ task live$/ }))?.props.color).toBe('suggestion')
  expect((await band.find({ type: 'Text', text: /^◇ review$/ }))?.props.color).toBe('warning')
  await band.unmount()
})

test('fix rounds count as one piece of work and the newest attempt decides', async ($, on) => {
  const run = '20261118-0900-rounds'
  await mountWith($, on, tree('/h/.muster/runs', {
    [run]: {
      fixed: task('failed: exit 1'),
      'fixed-r2': task('done'),
      broken: task('done'),
      'broken-r2': task('done'),
      'broken-r3': task('failed: done check failed'),
      dropped: task('canceled: not needed'),
      kept: task('done'),
      'kept-r2': task('canceled: fix round dropped'),
      gone: task('canceled: wrong worker'),
      'gone-r2': task('failed: exit 1'),
      'gone-r3': task('done'),
      live: task('running'),
    },
  }))
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /3\/5/ }))?.text).toMatch(/█{4}░{4} 3\/5/)
  expect((await band.find({ type: 'Text', text: /^✗ failed/ }))?.text).toMatch(/^✗ failed ×1/)
  await band.unmount()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: new RegExp(run) }))?.text).toMatch(/1 running · 3 done · 1 failed · 1 canceled · 6 retried$/)
  expect((await ui.find({ type: 'Button', text: /Retried/ }))?.text).toMatch(/▸ Retried · 6/)
  expect((await ui.find({ type: 'Button', text: /Failed/ }))?.text).toMatch(/Failed · 1/)
  expect(await ui.find({ type: 'Text', text: /^\s+fixed · / })).toBeUndefined()
  await ui.press({ key: `section:${run}/Retried` })
  expect((await ui.find({ type: 'Text', text: /^\s+fixed · / }))?.text).toMatch(/fixed · w1/)
  await ui.unmount()
})

test('a rerun under another name in another run replaces the attempt it names', async ($, on) => {
  const [first, second] = ['20261118-0800-first', '20261118-0900-second']
  await mountWith($, on, tree('/h/.muster/runs', {
    [first]: { login: task('failed: exit 1'), other: task('done') },
    [second]: {
      'login-again': task('done', `retry_of=${first}/login\n`),
      'same-name': task('failed: exit 1', 'retry_of=20261118-0000-gone/nothing\n'),
      loop: task('failed: exit 1', `retry_of=${second}/pool\n`),
      pool: task('failed: exit 1', `retry_of=${second}/loop\n`),
      live: task('running'),
    },
  }))
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /^✗ failed/ }))?.text).toMatch(/^✗ failed ×3/)
  expect((await band.find({ type: 'Text', text: /1\/5/ }))?.text).toMatch(/1\/5/)
  await band.unmount()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: new RegExp(first) }))?.text).toMatch(/-first 1 done · 1 retried$/)
  expect((await ui.find({ type: 'Button', text: new RegExp(second) }))?.text).toMatch(/1 running · 1 done · 3 failed$/)
  await ui.unmount()
})

test('the session line counts every run of the session, however many', async ($, on) => {
  const runs = Object.fromEntries(Array.from({ length: 35 }, (_, i) => [`20261118-${String(i).padStart(4, '0')}-r`, { a: task('done') }]))
  await mountWith($, on, tree('/h/.muster/runs', { ...runs, '20261118-9999-foreign': { a: task('done', 'session=OTHER\n') } }))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /runs · / }))?.text).toMatch(/^Σ 35 runs · 35 tasks$/)
  await ui.unmount()
})

test('a task launched into a run another session started shows, without that session\'s tasks', async ($, on) => {
  const other = { ...task('done'), meta: task('done').meta.replace('session=S1', 'session=S2'), title: 'Their task' }
  await mountWith($, on, tree('/h/.muster/runs', { '20261118-1000-shared': { a: other, b: { ...task('running', 'pid=0\n'), title: 'My task' } } }))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /My task/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /Their task/ })).toBeFalsy()
  await ui.unmount()
})

test('the session share rows show even when only one worker ran', async ($, on) => {
  const t = tree('/h/.muster/runs', { '20261105-1000-solo': { a: task('done', 'worker=ayd\n') } })
  t['/h/.muster/runs/20261105-1000-solo/a/usage'] = JSON.stringify({ model: 'gemini', input: 50000, cached: 36000, output: 8000, usd: null, billing: 'subscription', api_s: 100 })
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /ayd.*100%/ }))?.text).toContain('80 tok/s')
  await ui.unmount()
})

test('the session share rows compute tok/s from api_s and fall back to worker runtime before wall time', async ($, on) => {
  const t = tree('/h/.muster/runs', {
    '20261105-1000-speed': {
      // 8000 output tokens over 100s api_s => 80 tok/s (wall time is 20m = 1200s, which would be 7 tok/s).
      a: task('done', 'worker=ayd\nstarted=2026-11-05 10:00:00\nworker_exited=2026-11-05 10:10:00\nfinished=2026-11-05 10:20:00\n'),
      // Legacy task without api_s: uses worker_exited - started (100s => 50 tok/s), not finished - started (1000s => 5 tok/s).
      b: task('done', 'worker=codex-a\nstarted=2026-11-05 10:00:00\nworker_exited=2026-11-05 10:01:40\nfinished=2026-11-05 10:16:40\n'),
    },
  })
  t['/h/.muster/runs/20261105-1000-speed/a/usage'] = JSON.stringify({ model: 'gemini', input: 50000, cached: 45000, output: 8000, usd: null, billing: 'subscription', api_s: 100 })
  t['/h/.muster/runs/20261105-1000-speed/b/usage'] = JSON.stringify({ model: 'gpt', input: 40000, cached: 36000, output: 5000, usd: 1, billing: 'subscription' })
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /ayd.*tok\/s/ }))?.text).toContain('80 tok/s')
  expect((await ui.find({ type: 'Text', text: /codex-a.*tok\/s/ }))?.text).toContain('50 tok/s')
  await ui.unmount()
})

for (const [free, want, color] of [[50, / · 2\.8 GB · 50\.0 GB free · checked/, undefined], [15, / · 15\.0 GB free · checked/, 'warning'], [8.3, / · 8\.3 GB free, new tasks held · checked/, 'error']] as const) {
  test(`free disk always shows on the worktree line, colored once it runs short (${free} GB free, limit 10)`, async ($, on) => {
    const clock = mock.clock(on, { now: new Date('2026-11-05T11:32:00').getTime() })
    const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: task('done') } })
    // Under the limit the line shows even with no worktree left.
    const items = free === 8.3 ? [] : [{ path: '/w/a', state: 'unmerged', mb: 2900 }]
    await mountWith($, on, t, {
      clock: true,
      run: argv => (argv[2] === 'worktrees' ? { stdout: JSON.stringify({ version: 1, worktrees: items, disk: { free_gb: free, min_free_gb: 10 } }), stderr: '', exitCode: 0 } : undefined),
    })
    await clock.settle()
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
    const line = await ui.find({ type: 'Text', text: /⎇ \d+ worktrees/ })
    expect(line?.text).toMatch(want)
    expect((await ui.find({ type: 'Text', text: /^ · [0-9.]+ GB free/ }))?.props.color).toBe(color)
    await ui.unmount()
  })
}

test('the session line shows its worktrees from a background check, and a finished task checks again', async ($, on) => {
  const clock = mock.clock(on, { now: new Date('2026-11-05T11:32:00').getTime() })
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: task('done'), B: task('running', 'pid=0\n') } })
  const calls: string[][] = []
  const items = [
    { path: '/w/a', state: 'merged', mb: 600 }, { path: '/w/b', state: 'unmerged', mb: 1200, commits: 3 },
    { path: '/w/c', state: 'dirty', mb: 300 }, { path: '/w/d', state: 'removed' },
  ]
  await mountWith($, on, t, {
    clock: true,
    run: argv => (argv[2] === 'worktrees' ? (calls.push(argv), { stdout: JSON.stringify({ version: 1, worktrees: items }), stderr: '', exitCode: 0 }) : undefined),
  })
  await clock.settle()
  expect(calls).toEqual([['python3', '/plugin/skills/muster/muster.py', 'worktrees', 'S1']])
  await clock.advance(120_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /⎇ \d+ worktrees/ }))?.text).toMatch(/^ {2}⎇ 3 worktrees · 1 dirty · 1 unmerged · 1 merged · 1 cleaned · 2\.1 GB · checked 2m00s ago$/)
  // Nothing new finished: no second check until a task does.
  expect(calls).toHaveLength(1)
  t['/h/.muster/runs/20261105-1000-x/B/status'] = 'done\n'
  await clock.advance(5000)
  expect(calls).toHaveLength(2)
  await ui.unmount()
})

test('the pane shows worker remaining quota, refreshes every 5 minutes and on r with cooldown', async ($, on) => {
  const start = new Date('2026-11-05T11:32:00').getTime()
  const clock = mock.clock(on, { now: start })
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: task('done') } })
  const calls: string[][] = []
  const resetAt = Math.floor((start + 3 * 3600_000) / 1000)
  const outUntil = Math.floor((start + 2 * 3600_000) / 1000)
  const payload = (left: number) => ({
    version: 1,
    workers: [
      {
        name: 'ayd', type: 'agy', billing: 'subscription', left_percent: left, resets_at: resetAt,
        out_until: 0, plan: 'gemini', source: 'live', credits: false, observed: Math.floor(start / 1000),
        windows: [{ label: '7d', left_percent: left, resets_at: resetAt }, { label: '5h', left_percent: 94, resets_at: resetAt }],
        balance: null,
      },
      {
        name: 'cxd-a', type: 'codex', billing: 'subscription', left_percent: 0, resets_at: outUntil,
        out_until: outUntil, plan: 'prolite', source: 'live', credits: false, observed: Math.floor(start / 1000),
        windows: [{ label: '5h', left_percent: 0, resets_at: outUntil }, { label: '7d', left_percent: 49, resets_at: resetAt }],
        balance: null,
      },
      {
        name: 'dsd', type: 'claude', billing: 'metered', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance: null,
      },
      {
        name: 'cxd-b', type: 'codex', billing: 'subscription', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance: null, error: 'HTTP Error 401: Unauthorized',
      },
    ],
  })
  let pct = 77
  await mountWith($, on, t, {
    clock: true,
    run: argv => (argv[2] === 'workers'
      ? (calls.push(argv), { stdout: JSON.stringify(payload(pct)), stderr: '', exitCode: 0 })
      : undefined),
  })
  await clock.settle()
  expect(calls).toEqual([['python3', '/plugin/skills/muster/muster.py', 'workers', '--json']])
  await clock.advance(120_000)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Button', text: /▾ Quota/ }))?.text).toContain('next in 3m')
  expect(await ui.find({ type: 'Text', text: /5h 94% · 7d 77% · 7d resets 11-05 14:32/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /5h 0% · 7d 49% · OUT until 11-05 13:32/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /metered/ }))).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /UNKNOWN · HTTP Error 401: Unauthorized/ })).toBeDefined()
  // Manual refresh runs with --refresh; a rapid second press inside the 15s cooldown is ignored.
  pct = 75
  await ui.press({ key: 'refresh-quota' })
  await clock.settle()
  expect(calls).toHaveLength(2)
  expect(calls[1]).toEqual(['python3', '/plugin/skills/muster/muster.py', 'workers', '--json', '--refresh'])
  expect(await ui.find({ type: 'Text', text: /5h 94% · 7d 75%/ })).toBeDefined()
  await ui.press({ key: 'refresh-quota' })
  await clock.settle()
  expect(calls).toHaveLength(2)
  // After the 15s cooldown, manual refresh works again.
  await clock.advance(16_000)
  await ui.press({ key: 'refresh-quota' })
  await clock.settle()
  expect(calls).toHaveLength(3)
  // Folding the Quota header hides the worker rows.
  await ui.press({ key: 'workers' })
  expect((await ui.find({ type: 'Button', text: /▸ Quota/ }))).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /7d 75%/ })).toBeUndefined()
  // Automatic refresh fires on the 5-minute interval without --refresh.
  await clock.advance(5 * 60_000)
  await clock.settle()
  expect(calls.length).toBeGreaterThanOrEqual(4)
  expect(calls.at(-1)).toEqual(['python3', '/plugin/skills/muster/muster.py', 'workers', '--json'])
  await ui.unmount()
})

test('Quota aligns readings, shows month only when limiting, and colors metered balances by threshold', async ($, on) => {
  const start = new Date('2026-11-05T11:32:00').getTime()
  const clock = mock.clock(on, { now: start })
  const t = tree('/h/.muster/runs', { '20261105-1000-x': { A: task('done') } })
  const payload = {
    version: 1,
    checked_at: Math.floor(start / 1000),
    workers: [
      {
        name: 'dsd', type: 'claude', billing: 'metered', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance_provider: 'deepseek', balance: { available: true, currency: 'CNY', total: 103.2 },
      },
      {
        name: 'go', type: 'claude', billing: 'subscription', left_percent: 42, resets_at: start / 1000 + 7200,
        out_until: 0, plan: 'OpenCode Go', source: 'live', credits: false, observed: start / 1000,
        balance_provider: 'opencode-go', balance: null,
        windows: [
          { label: '5h', left_percent: 80, resets_at: start / 1000 + 3600 },
          { label: '7d', left_percent: 42, resets_at: start / 1000 + 7200 },
          { label: 'month', left_percent: 90, resets_at: start / 1000 + 10800 },
        ],
      },
      {
        name: 'go-month', type: 'claude', billing: 'subscription', balance_provider: 'opencode-go',
        out_until: 0, left_percent: 8, resets_at: start / 1000 + 10800,
        windows: [
          { label: 'month', left_percent: 8, resets_at: start / 1000 + 10800 },
          { label: '7d', left_percent: 42, resets_at: start / 1000 + 7200 },
          { label: '5h', left_percent: 80, resets_at: start / 1000 + 3600 },
        ],
      },
      {
        name: 'go-out', type: 'claude', billing: 'subscription', balance_provider: 'opencode-go',
        out_until: start / 1000 + 3600, left_percent: null, balance: null,
      },
      {
        name: 'ds-error', type: 'claude', billing: 'metered', balance_provider: 'deepseek',
        out_until: 0, left_percent: null, balance: null, error: 'HTTP Error 401: Unauthorized',
      },
      {
        name: 'dsd-low', type: 'claude', billing: 'metered', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance: { available: true, currency: 'USD', total: 4.5 },
      },
      {
        name: 'dsd-dry', type: 'claude', billing: 'metered', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance: { available: false, currency: 'CNY', total: -1.25 },
      },
      {
        name: 'dsd-zero', type: 'claude', billing: 'metered', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance: { available: true, currency: 'CNY', total: 0 },
      },
      {
        name: 'plain', type: 'claude', billing: 'metered', left_percent: null, resets_at: 0,
        out_until: 0, plan: null, source: null, credits: false, observed: 0, windows: [],
        balance: null,
      },
    ],
  }
  await mountWith($, on, t, {
    clock: true,
    run: argv => (argv[2] === 'workers' ? { stdout: JSON.stringify(payload), stderr: '', exitCode: 0 } : undefined),
  })
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const go = await ui.find({ type: 'Text', text: /go +[━╸─]{10}  5h 80% · 7d 42% · 7d resets 11-05 13:32$/ })
  const cash = await ui.find({ type: 'Text', text: /dsd +Balance ¥103\.20 · metered/ })
  const out = await ui.find({ type: 'Text', text: /go-out +─{10}  OUT until 11-05 12:32$/ })
  const error = await ui.find({ type: 'Text', text: /ds-error +UNKNOWN · HTTP Error 401: Unauthorized/ })
  expect(go).toBeDefined()
  const column = go?.text.indexOf('5h')
  expect(cash?.text.indexOf('Balance')).toBe(column)
  expect(out?.text.indexOf('OUT')).toBe(column)
  expect(error?.text.indexOf('UNKNOWN')).toBe(column)
  expect(await ui.find({ type: 'Text', text: /5h 80% · 7d 42% · month 8% · month resets 11-05 14:32$/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /^month 8%$/ }))?.props.color).toBe('warning')
  expect((await ui.find({ type: 'Text', text: /^¥103\.20$/ }))?.props.color).toBe('success')
  expect(await ui.find({ type: 'Text', text: /Balance \$4\.50 · metered/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /^\$4\.50$/ }))?.props.color).toBe('warning')
  expect(await ui.find({ type: 'Text', text: /Balance -¥1\.25 · metered/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /^-¥1\.25$/ }))?.props.color).toBe('error')
  expect(await ui.find({ type: 'Text', text: /Balance ¥0\.00 · metered/ })).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /^¥0\.00$/ }))?.props.color).toBe('error')
  const plainRow = (await ui.findAll({ type: 'Text', text: /plain/ })).find(n => n.text.includes('metered'))
  expect(plainRow?.text.indexOf('metered')).toBe(column)
  expect(plainRow?.text).not.toContain('left')
  await ui.unmount()
})

test('a read-only review is finished whatever it found, and a fixed task leaves the band', async ($, on) => {
  const sha = 'b'.repeat(64)
  const t = tree('/h/.muster/runs', {
    '20261118-1000-readonly': { audit: { ...task('done', `changes=0 files +0 -0\nchanges_sha256=${sha}\n`), title: 'Audit the PR' } },
    '20261118-1100-fixed': {
      work: task('done', `changes=2 files +3 -1\nchanges_sha256=${sha}\n`),
      'work-r2': task('done', `changes=1 files +1 -0\nchanges_sha256=${sha}\n`),
    },
  })
  t['/h/.muster/runs/20261118-1000-readonly/audit/review.md'] = `Verdict: Needs fixes\nchanges-sha256: ${sha}\n`
  t['/h/.muster/runs/20261118-1100-fixed/work/review.md'] = `Verdict: Needs fixes\nchanges-sha256: ${sha}\n`
  t['/h/.muster/runs/20261118-1100-fixed/work-r2/review.md'] = `Verdict: Approved\nchanges-sha256: ${sha}\n`
  on('ui.render', ($: any, e: any) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await mountWith($, on, t)
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text' }))?.text).toBe('engine')
  await band.unmount()
})

test('the band keeps a finished run that still has unreviewed tasks', async ($, on) => {
  await mountWith($, on, tree('/h/.muster/runs', {
    '20261117-1100-band': { done: task('done', `changes=1 files +1 -0\nchanges_sha256=${'a'.repeat(64)}\n`) },
  }))
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /review/ }))?.text).toMatch(/◇ review ×1/)
  await band.unmount()
})

test('a task needing review or fixes gets its own section and count, and is not done', async ($, on) => {
  const sha = 'a'.repeat(64)
  const meta = `changes=2 files +5 -1\nchanges_sha256=${sha}\n`
  const run = '20261118-1000-sections'
  const t = tree('/h/.muster/runs', {
    [run]: {
      ok: { ...task('done', meta), title: 'Approved work' },
      legacy: { ...task('done'), title: 'Legacy work' },
      open: { ...task('done', meta), title: 'Unread work' },
      bad: { ...task('done', meta), title: 'Rejected work' },
      old: { ...task('done', meta), title: 'Rejected older diff' },
    },
  })
  t[`/h/.muster/runs/${run}/ok/review.md`] = `Verdict: Approved\nchanges-sha256: ${sha}\n`
  t[`/h/.muster/runs/${run}/bad/review.md`] = `Verdict: Needs fixes\nchanges-sha256: ${sha}\n`
  t[`/h/.muster/runs/${run}/old/review.md`] = `Verdict: Needs fixes\nchanges-sha256: ${'c'.repeat(64)}\n`
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  // Nothing runs, yet the run stays open and does not read as all done.
  expect((await ui.find({ type: 'Button', text: new RegExp(run) }))?.text).toMatch(/^▾ \S+ 2 done · 1 needs fixes · 2 needs review$/)
  const heads = (await ui.findAll({ type: 'Button' })).map((r: any) => (r.text as string).trim()).filter(r => /· \d+$/.test(r))
  expect(heads).toEqual(['▾ Needs fixes · 1', '▾ Needs review · 2', '▾ Done · 2'])
  expect((await ui.find({ type: 'Text', text: /Rejected work/ }))?.text).toMatch(/! Rejected work · needs fixes$/)
  expect((await ui.find({ type: 'Text', text: /Rejected older diff/ }))?.text).toMatch(/◇ Rejected older diff · needs review$/)
  expect((await ui.find({ type: 'Text', text: /Unread work/ }))?.text).toMatch(/◇ Unread work · needs review$/)
  expect((await ui.find({ type: 'Text', text: /Approved work/ }))?.text).toMatch(/✓ Approved work$/)
  expect((await ui.find({ type: 'Text', text: /Legacy work/ }))?.text).toMatch(/✓ Legacy work$/)
  expect((await ui.find({ type: 'Text', text: /^\s+bad · / }))?.text).toMatch(/bad · w1 · needs fixes/)
  expect((await ui.find({ type: 'Text', text: /^\s+open · / }))?.text).toMatch(/open · w1 · needs review/)
  await ui.press({ key: `section:${run}/Needs fixes` })
  expect(await ui.find({ type: 'Text', text: /Rejected work/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /Unread work/ }))?.text).toMatch(/Unread work/)
  await ui.unmount()
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /2\/5/ }))?.text).toMatch(/2\/5/)
  expect((await band.find({ type: 'Text', text: /! fix/ }))?.text).toMatch(/! fix ×1/)
  expect((await band.find({ type: 'Text', text: /review/ }))?.text).toMatch(/◇ review ×2/)
  await band.unmount()
})

test('the toast names the review state of a task that finishes unreviewed', async ($, on) => {
  const toasts: string[] = []
  const clock = mock.clock(on, { now: new Date('2026-11-05T11:32:00').getTime() })
  const t = tree('/h/.muster/runs', { '20261118-1100-toast': { A: { ...task('running', 'pid=0\n'), title: 'Toasted' } } })
  await mountWith($, on, t, { clock: true, toasts })
  await clock.settle()
  t['/h/.muster/runs/20261118-1100-toast/A/status'] = 'done\n'
  t['/h/.muster/runs/20261118-1100-toast/A/meta'] += 'changes=1 files +1 -0\n'
  await clock.advance(5000)
  expect(toasts.join('\n')).toMatch(/Toasted \(w1\): needs review/)
})

test('a silent worker wakes its own session, again as the silence doubles, once per round', async ($, on) => {
  const start = new Date('2026-11-05T11:00:00').getTime()
  const clock = mock.clock(on, { now: start + 21 * 60_000 })
  const notices: string[] = []
  on('prompt.submit', (_: any, e: any) => {
    notices.push(e.text)
    return { text: e.text }
  })
  on('fs.stat', () => ({ value: { kind: 'file', size: 0, isLink: false, mtimeMs: start } }))
  const other = { ...task('running', 'pid=0\n'), title: 'Not mine' }
  other.meta = other.meta.replace('session=S1', 'session=S2')
  await mountWith($, on, tree('/h/.muster/runs', {
    '20261118-1250-other': { foreign: other },
    '20261118-1300-stall': { hung: { ...task('running', 'pid=0\n'), title: 'Hung build' } },
  }), { clock: true })
  await clock.settle()
  expect(notices).toHaveLength(1)
  expect(notices[0]).toContain('task 20261118-1300-stall/hung ("Hung build") on w1 has written nothing to its log for 21m')
  expect(notices[0]).not.toContain('third notice')
  await clock.advance(5000)
  expect(notices).toHaveLength(1)
  await clock.advance(20 * 60_000)
  expect(notices).toHaveLength(2)
  await clock.advance(40 * 60_000)
  expect(notices).toHaveLength(3)
  expect(notices[2]).toContain('third notice')
})

test('a finished task left unreviewed wakes its session once, after a grace period', async ($, on) => {
  const clock = mock.clock(on, { now: new Date('2026-11-05T11:02:00').getTime() })
  const notices: string[] = []
  on('prompt.submit', (_: any, e: any) => {
    notices.push(e.text)
    return { text: e.text }
  })
  const meta = `finished=2026-11-05 11:00:00\nchanges=1 files +1 -0\nchanges_sha256=${'d'.repeat(64)}\n`
  const t = tree('/h/.muster/runs', {
    '20261118-1400-left': { a: { ...task('done', meta), title: 'Left alone' }, b: { ...task('done', meta), title: 'Reviewed' }, c: task('running') },
  })
  t['/h/.muster/runs/20261118-1400-left/b/review.md'] = `Verdict: Approved\nchanges-sha256: ${'d'.repeat(64)}\n`
  await mountWith($, on, t, { clock: true })
  await clock.settle()
  expect(notices).toHaveLength(0)
  await clock.advance(60_000)
  expect(notices).toHaveLength(1)
  expect(notices[0]).toContain('task 20261118-1400-left/a ("Left alone") on w1 ended 3m00s ago (needs review)')
  expect(notices[0]).not.toContain('Reviewed')
  await clock.advance(10 * 60_000)
  expect(notices).toHaveLength(1)
})

test('a running task past its worker shows the done check instead of a silence warning', async ($, on) => {
  on('fs.stat', () => ({ value: { kind: 'file', size: 0, isLink: false, mtimeMs: new Date('2026-11-05T11:20:00').getTime() } }))
  await mountWith($, on, tree('/h/.muster/runs', {
    '20261118-1200-phase': {
      quiet: { ...task('running', 'pid=0\n'), title: 'Silent worker' },
      saving: { ...task('running', 'pid=0\nworker_exited=2026-11-05 11:31:50\n'), title: 'Saving' },
      waits: { ...task('running', 'pid=0\nworker_exited=2026-11-05 11:25:00\ncheck_waiting=2026-11-05 11:30:00\n'), title: 'Waiting' },
      checks: { ...task('running', 'pid=0\nworker_exited=2026-11-05 11:25:00\ncheck_waiting=2026-11-05 11:28:00\ncheck_started=2026-11-05 11:28:52\n'), title: 'Checking' },
    },
  }))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const rows = (await ui.findAll({ type: 'Text' })).map((r: any) => (r.text as string).trim())
  expect(rows.filter(r => r.startsWith('no output for'))).toEqual(['no output for 12m00s'])
  expect((await ui.find({ type: 'Text', text: /no output for 12m00s/ }))?.props.color).toBe('error')
  expect(rows).toContain('running done check · 3m08s')
  expect(rows).toContain('waiting for done check · 2m00s')
  expect(rows).toContain('saving results · 10s')
  await ui.unmount()
})

test('finished tasks show only the latest check wait and run time, including failures', async ($, on) => {
  await mountWith($, on, tree(R, {
    '20261118-1200-timing': {
      done: task('done', 'check_timing={"wait_ms":12000,"run_ms":3000}\n'),
      failed: task('failed: done check failed', 'last_error=Check exited 1\ncheck_timing={"wait_ms":4000,"run_ms":0}\n'),
      recheck: task('done', 'check_timing={"wait_ms":90000,"run_ms":60000}\ncheck_timing={"wait_ms":0,"run_ms":2500}\n'),
    },
  }))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'expand-all' })
  expect(await ui.find({ type: 'Text', text: /failed: done check failed/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /↳ Check exited 1/ })).toBeDefined()
  const timings = await ui.findAll({ type: 'Text', text: /check waited/ })
  expect(timings.map(row => row.text)).toEqual([
    '    check waited 4s · ran 0s',
    '    check waited 12s · ran 3s',
    '    check waited 0s · ran 2s',
  ])
  expect(timings[0]?.props.dimColor).toBe(true)
  await ui.unmount()
})

test('the pane omits missing, invalid, interrupted and still running check timings', async ($, on) => {
  const timing = 'check_timing={"wait_ms":12000,"run_ms":3000}\n'
  await mountWith($, on, tree(R, {
    '20261118-1200-untimed': {
      legacy: task('done'),
      running: task('running', `pid=0\n${timing}`),
      interrupted: task('canceled', `${timing}check_timing=\n`),
      invalid: task('done', 'check_timing=not-json\n'),
      negative: task('done', 'check_timing={"wait_ms":-1,"run_ms":3000}\n'),
      string: task('done', 'check_timing={"wait_ms":"0","run_ms":3000}\n'),
      missing: task('done', 'check_timing={"wait_ms":0}\n'),
      boolean: task('done', 'check_timing={"wait_ms":0,"run_ms":true}\n'),
      overflow: task('done', 'check_timing={"wait_ms":0,"run_ms":1e999}\n'),
      array: task('done', 'check_timing=[]\n'),
      null: task('done', 'check_timing=null\n'),
    },
  }))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /task legacy/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /check waited/ })).toBeUndefined()
  await ui.unmount()
})

test('a short silence is dim and a long one red', async ($, on) => {
  on('fs.stat', () => ({ value: { kind: 'file', size: 0, isLink: false, mtimeMs: new Date('2026-11-05T11:27:00').getTime() } }))
  await mountWith($, on, tree('/h/.muster/runs', {
    '20261118-1200-quiet': { quiet: { ...task('running', 'pid=0\n'), title: 'Building' } },
  }))
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const row = await ui.find({ type: 'Text', text: /no output for 5m00s/ })
  expect(row?.props.dimColor).toBe(true)
  expect(row?.props.color).toBeUndefined()
  await ui.unmount()
})

test('each task shows the model it ran on, from meta when done and from the log while running', async ($, on) => {
  const t = tree('/h/.muster/runs', {
    '20261117-1200-model': {
      fin: { ...task('done', 'model=gpt-6-astra\neffort=high\n'), title: 'Finished one' },
      live: { status: 'running\n', meta: 'worker=w1\ntype=codex\nsession=S1\nstarted=2026-11-05 11:00:00\n', title: 'Live one' },
      noisy: { status: 'running\n', meta: 'worker=w1\ntype=codex\nsession=S1\nstarted=2026-11-05 11:00:00\n', title: 'Noisy one' },
    },
  })
  t['/h/.muster/runs/20261117-1200-model/noisy/log.txt'] =
    'ERROR rmcp transport failed\n'.repeat(400) + 'OpenAI Codex\n--------\nmodel: gpt-6-nova\nreasoning effort: medium\n--------\n'
  t['/h/.muster/runs/20261117-1200-model/live/log.txt'] = 'OpenAI Codex\n--------\nmodel: gpt-6-mini\nreasoning effort: low\n--------\n'
  t['/h/.muster/runs/20261117-1200-model/fin/result.md'] = 'Status: DONE_WITH_CONCERNS\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^\s+fin · / }))?.text).toMatch(/fin · w1 · gpt-6-astra high · \d/)
  expect((await ui.find({ type: 'Text', text: /^\s+live · / }))?.text).toMatch(/live · w1 · gpt-6-mini low · \d/)
  expect((await ui.find({ type: 'Text', text: /^\s+noisy · / }))?.text).toMatch(/noisy · w1 · gpt-6-nova medium · \d/)
  expect((await ui.find({ type: 'Text', text: /DONE_WITH_CONCERNS/ }))?.text).toBeTruthy()
  await ui.unmount()
})

test('the Stop hook sends the session back once per waiting task, and only for its own settled runs', async ($, on) => {
  const sha = 'd'.repeat(64)
  const meta = `changes=1 files +1 -0\nchanges_sha256=${sha}\n`
  const other = { ...task('done', meta), meta: task('done', meta).meta.replace('session=S1', 'session=S2') }
  const t = tree('/h/.muster/runs', {
    '20261119-1000-wait': { rev: task('done', meta), fix: task('done', meta), ok: task('done', meta), foreign: other },
    '20261119-1100-busy': { idle: task('done', meta), live: task('running') },
    '20261119-1200-redo': { x: task('done', meta), 'x-r2': task('done', meta) },
  })
  const dir = '/h/.muster/runs/20261119-1000-wait'
  t[`${dir}/fix/review.md`] = `Verdict: Needs fixes\nchanges-sha256: ${sha}\n`
  t[`${dir}/ok/review.md`] = `Verdict: Approved\nchanges-sha256: ${sha}\n`
  t['/h/.muster/runs/20261119-1200-redo/x-r2/review.md'] = `Verdict: Approved\nchanges-sha256: ${sha}\n`
  on('classic.Stop', () => ({}))
  await mountWith($, on, t)
  const first: any = await $.classic.Stop({ stop_hook_active: true, session_id: 'S1' } as any)
  expect(first.block).toBeUndefined()
  const second: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1' } as any)
  expect(second.block).toContain('- 20261119-1000-wait/rev: needs review')
  expect(second.block).toContain('- 20261119-1000-wait/fix: needs fixes')
  expect(second.block).not.toMatch(/ok:|foreign|busy|redo/)
  const third: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1' } as any)
  expect(third.block).toBeUndefined()
})

test("after compaction the session is told the user's language, and that muster is still on unless turned off", async ($, on) => {
  on('classic.SessionStart', () => ({ additionalContext: ['lower hook context'] }))
  const t = tree('/h/.muster/runs', { '20261119-1000-sticky': { a: task('running') } })
  on('prompt.submit', (_: any, e: any) => e)
  await mountWith($, on, t)
  await $.prompt.submit({ text: 'also rework the retry logic', origin: { kind: 'composer' } } as any)
  await $.prompt.submit({ text: 'Muster decision for x/y, "Which?": option 1, A.', origin: { kind: 'plugin', name: 'muster', asUser: true } } as any)
  const compacted: any = await $.classic.SessionStart({ source: 'compact', session_id: 'S1' } as any)
  expect(compacted.additionalContext[0]).toBe('lower hook context')
  expect(compacted.additionalContext[1]).toContain('last own message began: "also rework the retry logic"')
  expect(compacted.additionalContext[2]).toMatch(/^Muster is active in this session/)
  const startup: any = await $.classic.SessionStart({ source: 'startup', session_id: 'S1' } as any)
  expect(startup.additionalContext).toEqual(['lower hook context'])
  const other: any = await $.classic.SessionStart({ source: 'compact', session_id: 'S2' } as any)
  expect(other.additionalContext).toEqual(['lower hook context'])
  t['/h/.muster/runs/.off-S1'] = ''
  const off: any = await $.classic.SessionStart({ source: 'compact', session_id: 'S1' } as any)
  expect(off.additionalContext).toHaveLength(2)
  expect(off.additionalContext.join()).not.toContain('Muster is active')
})

const waitingTree = (extra: Record<string, string> = {}) => {
  const meta = `changes=1 files +1 -0\nchanges_sha256=${'d'.repeat(64)}\n`
  return { ...tree('/h/.muster/runs', { '20261119-1000-wait': { rev: task('done', meta) } }), ...extra }
}

test('the Stop hook joins its reminder to a block from a lower hook', async ($, on) => {
  on('classic.Stop', () => ({ block: 'lower says stop', additionalContext: ['lower hook context'] }))
  await mountWith($, on, waitingTree())
  const r: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1' } as any)
  expect(r.block).toContain('lower says stop')
  expect(r.block).toContain('Muster: finished tasks')
  expect(r.additionalContext).toEqual(['lower hook context'])
})

test('the Stop hook waits while subagents or workflows run, without using the reminder up', async ($, on) => {
  on('classic.Stop', () => ({}))
  await mountWith($, on, waitingTree())
  const busy: any = await $.classic.Stop({
    stop_hook_active: false,
    session_id: 'S1',
    background_tasks: [{ id: 'x', type: 'subagent', status: 'running', description: 'r' }],
  } as any)
  expect(busy.block).toBeUndefined()
  const later: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1', background_tasks: [] } as any)
  expect(later.block).toContain('20261119-1000-wait/rev')
})

test('the Stop hook does not remind when a lower hook prevents continuing, and keeps the reminder', async ($, on) => {
  let prevent = true
  on('classic.Stop', () => (prevent ? { preventContinuation: true } : {}))
  await mountWith($, on, waitingTree())
  const first: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1' } as any)
  expect(first.block).toBeUndefined()
  prevent = false
  const second: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1' } as any)
  expect(second.block).toContain('20261119-1000-wait/rev')
})

test('the Stop hook still reminds when the run holds a pending task', async ($, on) => {
  on('classic.Stop', () => ({}))
  await mountWith($, on, waitingTree({ '/h/.muster/runs/20261119-1000-wait/queued/prompt.md': '# queued\n' }))
  const r: any = await $.classic.Stop({ stop_hook_active: false, session_id: 'S1' } as any)
  expect(r.block).toContain('20261119-1000-wait/rev')
})

const inboxTree = () => {
  const sha = 'a'.repeat(64)
  const run = '20261123-1100-inbox'
  const t = tree('/h/.muster/runs', {
    [run]: {
      ask: { ...task('failed: worker reported NEEDS_CONTEXT'), title: 'Rename the section' },
      ship: { ...task('done', `cwd=/x\nchanges=2 files +5 -1\nchanges_sha256=${sha}\n`), title: 'Fix two review comments' },
      plain: { ...task('done'), title: 'Plain report' },
    },
  })
  t['/x/.git'] = 'gitdir: /repo/.git/worktrees/x\n'
  t['/repo/.git/worktrees/x/HEAD'] = 'ref: refs/heads/muster/ship\n'
  t[`/h/.muster/runs/${run}/ask/decision.md`] =
    'Question: Which name should the section key use?\nContext: The doc says TweakSection, the code says GenerativeUI.\nThe split task waits on this.\nOptions:\n- Keep the doc name: three call sites change\n- Keep the code name: the doc changes\nRecommend: 1, the doc is not merged yet\n'
  t[`/h/.muster/runs/${run}/ship/review.md`] = `Verdict: Approved\nchanges-sha256: ${sha}\nSummary: Removed a force unwrap and asserted the main thread.\n`
  t[`/h/.muster/runs/${run}/plain/result.md`] = 'Status: DONE\nAdded the retry table.\n'
  return t
}

test('the inbox shows a decision with its options, reviewed work stays out of it, and the buttons reach Claude', async ($, on) => {
  const submitted: string[] = []
  const filled: string[] = []
  on('prompt.submit', (_: any, e: any) => {
    submitted.push(e.text)
    return { text: e.text }
  })
  on('prompt.fill', (_: any, e: any) => {
    filled.push(e.text)
    return { isFilled: true, text: e.text, cursor: e.text.length }
  })
  await mountWith($, on, inboxTree())
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 120 } })
  expect((await ui.find({ type: 'Text', text: /To decide/ }))?.text).toMatch(/⚖️ To decide · 1/)
  // The section header carries the scale; each question does not repeat it.
  expect((await ui.find({ type: 'Text', text: /Which name/ }))?.text).toMatch(/^ {2}Which name should the section key use\?/)
  expect(await ui.findAll({ type: 'Text', text: /⚖️/ })).toHaveLength(1)
  expect((await ui.find({ type: 'Text', text: /TweakSection/ }))?.text).toMatch(/The doc says TweakSection, the code says GenerativeUI\. The split task waits on this\./)
  expect((await ui.find({ type: 'Text', text: /2\. Keep the code name/ }))?.text).toMatch(/2\. Keep the code name: the doc changes/)
  expect((await ui.find({ type: 'Text', text: /→/ }))?.text).toMatch(/→ 1, the doc is not merged yet/)
  // Approved work is Claude's to merge: no merge item, no Merge button.
  expect(await ui.find({ type: 'Text', text: /ready to merge/ })).toBeUndefined()
  expect(await ui.find({ type: 'Button', text: /Merge/ })).toBeUndefined()
  await ui.press({ key: 'expand-all' })
  // review.md's Summary stands for the task, and a bare `Status: DONE` is not shown as one.
  expect((await ui.find({ type: 'Text', text: /↳ Removed a force/ }))?.text).toMatch(/↳ Removed a force unwrap/)
  expect((await ui.find({ type: 'Text', text: /↳ Added the retry/ }))?.text).toMatch(/↳ Added the retry table\./)

  // Buttons carry the choice's name; one without a short name before a colon falls back to its number.
  expect((await ui.find({ type: 'Button', text: /Keep the doc name/ }))?.text).toBe('Keep the doc name')
  await ui.press({ key: 'other:20261123-1100-inbox/ask' })
  expect(filled).toEqual(['Muster decision for 20261123-1100-inbox/ask, "Which name should the section key use?": '])
  expect(submitted).toEqual([])

  await ui.press({ key: 'decide:20261123-1100-inbox/ask:2' })
  expect(submitted).toEqual(['Muster decision for 20261123-1100-inbox/ask, "Which name should the section key use?": option 2, Keep the code name: the doc changes. (Append "Decided: option 2" to that task\'s decision.md in the muster runsDir, then carry it out as step 6 of the muster skill says. The pane wrote this message in English; reply in the language of my own earlier messages.)'])
  expect((await ui.find({ type: 'Text', text: /sent:/ }))?.text).toMatch(/✓ sent: Keep the code name · waiting for Claude/)
  expect(await ui.find({ type: 'Button', text: /Keep the doc name/ })).toBeUndefined()
  await ui.unmount()
})

test('a hidden item leaves the inbox', async ($, on) => {
  await mountWith($, on, inboxTree())
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 120 } })
  await ui.press({ key: 'hide:20261123-1100-inbox/ask' })
  expect(await ui.find({ type: 'Text', text: /⚖️/ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /To decide/ })).toBeUndefined()
  await ui.unmount()
})

test('the band counts what waits for the user even after the run finished', async ($, on) => {
  await mountWith($, on, inboxTree())
  const band = await $.ui.mount({ plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any })
  expect((await band.find({ type: 'Text', text: /to decide/ }))?.text).toMatch(/⚖️ 1 to decide/)
  await band.unmount()
})

test('a decided question leaves the inbox and stays in its Decided history', async ($, on) => {
  const t = inboxTree()
  t['/h/.muster/runs/20261123-1100-inbox/ask/decision.md'] += 'Decided: option 2\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ text: /To decide/ })).toBeUndefined()
  expect(await ui.find({ type: 'Button', text: /Keep the doc name|Option 1/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /Decided ·/ }))?.text).toMatch(/▸ Decided · 1/)
  expect(await ui.find({ type: 'Text', text: /Which name/ })).toBeUndefined()
  await ui.press({ key: 'inbox/decided' })
  expect((await ui.find({ type: 'Text', text: /Which name/ }))?.text).toMatch(/Which name should the section key use\?/)
  expect((await ui.find({ type: 'Text', text: /✓ option 2/ }))?.text).toMatch(/✓ option 2 · 20261123-1100-inbox\/ask/)
  await ui.unmount()
})

test('the inbox folds', async ($, on) => {
  await mountWith($, on, inboxTree())
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 120 } })
  await ui.press({ key: 'inbox' })
  expect((await ui.find({ type: 'Text', text: /To decide/ }))?.text).toMatch(/To decide · 1/)
  expect(await ui.find({ type: 'Text', text: /Which name/ })).toBeUndefined()
  expect(await ui.find({ type: 'Button', text: /Keep the doc name/ })).toBeUndefined()
  await ui.unmount()
})

test('CJK lines of a decision join without a space, and a wrapped line never starts with closing punctuation', async ($, on) => {
  const t = inboxTree()
  t['/h/.muster/runs/20261123-1100-inbox/ask/decision.md'] =
    'Question: \u7528\u54ea\u5957\u547d\u540d\uff1f\nContext: \u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\u516b\u3002\nOptions:\n- \u7532\nRecommend: \u4e24\u8fb9\u5bf9\u4e0d\u4e0a\u3002\nworker \u505c\u4e0b\u6765\u4e86\n'
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /\u4e24\u8fb9\u5bf9\u4e0d\u4e0a/ }))?.text).toMatch(/\u4e24\u8fb9\u5bf9\u4e0d\u4e0a\u3002worker \u505c\u4e0b\u6765\u4e86/)
  const lines = (await ui.findAll({ type: 'Text' })).map((r: any) => (r.text as string).trim())
  expect(lines.some(l => l.startsWith('\u3002'))).toBe(false)
  // 21 wide characters fill the 43-cell line, so the full stop falls at the break and takes the character before it down.
  expect(lines).toContain('\u516b\u3002')
  expect((await ui.find({ type: 'Button', text: /Option 1/ }))?.text).toBe('Option 1')
  await ui.unmount()
})

// The decision buttons' labels, for a decision with these options in a pane this wide.
const choiceButtons = async ($: any, on: any, options: string[], bodyColumns: number) => {
  const t = inboxTree()
  t['/h/.muster/runs/20261123-1100-inbox/ask/decision.md'] = `Question: Which?\nOptions:\n${options.map(o => `- ${o}\n`).join('')}`
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns } })
  // Every button but the pane's own controls and the run's fold row.
  const labels = (await ui.findAll({ type: 'Button' }))
    .map((b: any) => b.text as string)
    .filter((l: string) => !/^(Expand all|Collapse all|Refresh quota|Theme |Other…|Hide|[▸▾] )/.test(l))
  await ui.unmount()
  return labels
}

test('a button names its choice, and a colon inside the name (a time, a URL) does not end it', async ($, on) => {
  expect(await choiceButtons($, on, ['12:30 standup: move it', 'https://x.dev: use the mirror'], 120)).toEqual(['12:30 standup', 'https://x.dev'])
})

test('a full-width colon ends a choice name', async ($, on) => {
  expect(await choiceButtons($, on, ['\u63a5\u53d7 RUDP \u7f16\u5165\uff1a\u96f6\u4fee\u6539', '\u6253\u8865\u4e01\uff1a\u7b49\u4e0a\u6e38'], 80)).toEqual(['\u63a5\u53d7 RUDP \u7f16\u5165', '\u6253\u8865\u4e01'])
})

test('choice names that repeat number every button', async ($, on) => {
  expect(await choiceButtons($, on, ['Fix: in place', 'Fix: upstream'], 120)).toEqual(['Option 1', 'Option 2'])
})

const LONG = ['Keep the generated name', 'Rename every call site', 'Split into two sections']
test('choice names that do not fit one row wrap onto more rows and keep their names', async ($, on) => {
  expect(await choiceButtons($, on, LONG.map(n => `${n}: x`), 80)).toEqual(LONG)
})

test('a long CJK choice name shows whole', async ($, on) => {
  const cjk = '\u6682\u4e0d\u91c7\u7528\uff0c\u5148\u4eba\u5de5\u590d\u6838\u5bf9\u7167\u96c6\u4e0e\u62bd\u68c0'
  expect(await choiceButtons($, on, [`${cjk}\uff1ax`, '\u91c7\u7528\uff1ay'], 80)).toEqual([cjk, '\u91c7\u7528'])
})

test('long choice names show when the row fits them', async ($, on) => {
  expect(await choiceButtons($, on, LONG.map(n => `${n}: x`), 140)).toEqual(LONG)
})

const processReport = (stdout: string, exitCode = 0, stderr = '') => ({
  stdout, stderr, exitCode, isStdoutTruncated: false, isStderrTruncated: false,
})
const statsCommand = {
  command: 'muster-stats', args: '', origin: { kind: 'composer' },
  presentation: { isFullscreen: true, columns: 120 },
} as const
const statsPane = {
  ...PANE, surface: 'terminal', requestId: 'muster-stats',
  props: { ...PANE.props, title: 'Muster stats', bodyColumns: 116, isFocused: true },
} as const
const statsTable = (group: string[], groups: string[][], section: string | null = null) => ({
  columns: [...group, 'Settled', 'First pass', 'Sent back', 'Claude fixed', 'Blocked', 'Check failed', 'Cost/accepted'],
  short: [...group, 'Set', 'First pass', 'Back', 'Fix', 'Blk', 'Chk', '$/ok'],
  keys: group.length, has_small: true, note: section && 'Matchup note from Python',
  rows: groups.map(values => ({ cells: [...values, '4', ' 75%*', '1', '0', '0', '0', '≥$0.26'], bar: 8, small: true, section })),
})
const statsView = {
  version: 3, today: '2026-11-27', legacy_note: '2 pieces from before reviews were recorded are left out.',
  labels: {
    tabs: ['Overview', 'Repos', 'Workers', 'Models'], weekdays: ['Mon', '', 'Wed', '', 'Fri', '', ''],
    less: 'Less', more: 'More', shades: '·░▒▓█', pane_hint: 'Navigation hint from Python',
  },
  days: { '2026-11-23': 1, '2026-11-24': 2, '2026-11-25': 3, '2026-11-26': 4 },
  weeks: [{
    days: ['2026-11-23', '2026-11-24', '2026-11-25', '2026-11-26', '2026-11-27', '2026-11-28', '2026-11-29'],
    month: 'Nov', starts_month: false, first_label: false,
  }],
  ranges: ['All time', 'Last 7 days', 'Last 30 days'].map((name, i) => ({
    name, hotkey: 'awm'[i], metrics: [['Pieces of work', i === 1 ? '2 (2 settled/0 open)' : '4 (4 settled/0 open)']],
    usage: 'Input 1.7b · Output 4.6m · Cost ≥$1 · Lines +8 -2',
    types: 'codex 75% first pass (n=4)', fun: 'Workers added 8 of the ~9k lines in the original UNIX v6 kernel.',
    tables: {
      Repos: statsTable(['Repo', 'Type'], ['project-a', 'project-b', 'project-c', 'project-d', 'project-e', 'project-f'].map(repo => [repo, 'codex'])),
      Workers: statsTable(['Worker', 'Model'], [['worker-a', 'model-a']]),
      Models: statsTable(['Model'], [['model-a'], ['model-b']], 'Repo: project-a'),
    },
    sample_note: '* fewer than 30 settled: small sample',
  })),
}

test('muster-stats runs the Python report and returns its summary when the pane cannot be placed', async ($, on) => {
  const opened: string[] = []
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/my plugin' } }))
  on('env.get', (_, e) => ({ value: e.name === 'MUSTER_CONFIG' ? '/custom/config.json' : undefined }))
  on('process.run', (_, e) => {
    expect(e.argv).toEqual(['python3', '/my plugin/skills/muster/muster.py', 'stats', '--json'])
    expect(e.init?.env?.MUSTER_CONFIG).toBe('/custom/config.json')
    expect(e.init?.timeoutMs).toBe(30000)
    return { value: processReport(JSON.stringify(statsView)) }
  })
  on('ui.open', (_, e) => {
    expect(e.title).toBe('Muster stats')
    expect(e.focus).toBe(true)
    opened.push(e.id)
    return { value: { isPlaced: false, reason: 'no-surface' } }
  })
  const result = await $.command.run(statsCommand)
  expect(opened).toEqual(['muster-stats'])
  expect(result.text?.split('\n')).toEqual([
    'Pieces of work: 4 (4 settled/0 open)', statsView.ranges[0]!.usage, statsView.ranges[0]!.types, statsView.ranges[0]!.fun,
  ])
})

test('muster-stats opens with a loading line before Python returns, then fills the overview', async ($, on) => {
  const opened: string[] = []
  let finishPython!: (reply: { value: ReturnType<typeof processReport> }) => void
  let pythonStarted!: () => void
  const started = new Promise<void>(resolve => { pythonStarted = resolve })
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin' } }))
  on('env.get', () => ({ value: undefined }))
  on('process.run', () => {
    pythonStarted()
    return new Promise(resolve => { finishPython = resolve })
  })
  on('ui.open', (_, e) => {
    opened.push(e.id)
    return { value: { isPlaced: true } }
  })
  on('ui.focus', { plugin: 'muster' }, () => ({}))
  const running = $.command.run(statsCommand)
  await started
  expect(opened).toEqual(['muster-stats'])
  const ui = await $.ui.mount(statsPane)
  const loading = await ui.find({ type: 'Text', text: 'Loading stats…' })
  expect(loading).toBeDefined()
  expect(loading?.props.dimColor).toBe(true)
  for (const element of ['stats-tab-1', 'stats-range-1']) {
    await $.ui.focus({
      component: 'Pane', requestId: 'muster-stats', plugin: 'muster', element, origin: { kind: 'person' },
    })
  }
  expect(await ui.find({ type: 'Text', text: 'Loading stats…' })).toBeDefined()

  finishPython({ value: processReport(JSON.stringify(statsView)) })
  const result = await running
  expect(result.text).toContain('Pieces of work: 4 (4 settled/0 open)')
  expect(await ui.find({ type: 'Text', text: 'Loading stats…' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /4 \(4 settled\/0 open\)/ })).toBeDefined()
  expect(opened).toEqual(['muster-stats'])
  await ui.unmount()
})

for (const [problem, reply, reason] of [
  ['Python exits with an error', { value: processReport('', 1, 'cannot read runs\nsecond line') }, /^Muster stats failed: cannot read runs$/],
  ['Python times out', { deny: 'process timed out' }, /^Muster stats failed: .*timed out/],
  ['Python returns invalid JSON', { value: processReport('{') }, /^Muster stats failed: .+/],
] as const) {
  test(`muster-stats opens the pane with the error when ${problem}`, async ($, on) => {
    const opened: string[] = []
    on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin' } }))
    on('env.get', () => ({ value: undefined }))
    on('process.run', () => reply)
    on('ui.open', (_, e) => {
      opened.push(e.id)
      return { value: { isPlaced: true } }
    })
    on('ui.focus', { plugin: 'muster' }, () => ({}))
    expect((await $.command.run(statsCommand)).text).toMatch(reason)
    expect(opened).toEqual(['muster-stats'])
    const ui = await $.ui.mount(statsPane)
    const errorLine = await ui.find({ type: 'Text', text: reason })
    expect(errorLine).toBeDefined()
    expect(errorLine?.props.color).toBe('error')
    expect(await ui.find({ type: 'Text', text: 'Loading stats…' })).toBeUndefined()
    for (const element of ['stats-tab-1', 'stats-range-1']) {
      await $.ui.focus({
        component: 'Pane', requestId: 'muster-stats', plugin: 'muster', element, origin: { kind: 'person' },
      })
    }
    expect(await ui.find({ type: 'Text', text: reason })).toBeDefined()
    await ui.unmount()
  })
}

test('muster-stats replaces a previous report with the error when Python returns a malformed table', async ($, on) => {
  let stdout = JSON.stringify(statsView)
  const opened: string[] = []
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin' } }))
  on('env.get', () => ({ value: undefined }))
  on('process.run', () => ({ value: processReport(stdout) }))
  on('ui.open', (_, e) => {
    opened.push(e.id)
    return { value: { isPlaced: true } }
  })
  expect((await $.command.run(statsCommand)).text).toContain('Pieces of work: 4')
  stdout = JSON.stringify(statsView, (key, value) => key === 'bar' ? 15 : value)
  expect((await $.command.run(statsCommand)).text).toMatch(/^Muster stats failed: .+/)
  expect(opened).toEqual(['muster-stats', 'muster-stats'])
  const ui = await $.ui.mount(statsPane)
  expect(await ui.find({ type: 'Text', text: /^Muster stats failed: .+/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /Pieces of work/ })).toBeUndefined()
  await ui.unmount()
})

test('the stats pane puts two metrics on a line only when both fit', async ($, on) => {
  const metrics = [['Pieces of work', '190 (184 settled/6 open)'], ['First pass', '75%'], ['Accepted', '159'], ['Attempts per work', '1.3']]
  const view = { ...statsView, ranges: statsView.ranges.map(r => ({ ...r, metrics })) }
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin' } }))
  on('env.get', () => ({ value: undefined }))
  on('process.run', () => ({ value: processReport(JSON.stringify(view)) }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  await $.command.run(statsCommand)
  const ui = await $.ui.mount({ ...statsPane, props: { ...statsPane.props, bodyColumns: 120 } })
  // A two-column row holds its left pair in a Box of fixed width.
  const leftColumn = async () => (await ui.findAll({ type: 'Box' }))
    .filter(box => typeof box.props.width === 'number' && box.text.startsWith('Pieces of work')).map(box => box.props.width)
  expect(await leftColumn()).toEqual(['Pieces of work 190 (184 settled/6 open)'.length + 3])
  await ui.redraw({ ...statsPane.props, bodyColumns: 50 })
  expect(await leftColumn()).toEqual([])
  for (const [label, value] of metrics) expect(await ui.find({ type: 'Text', text: `${label} ${value}` })).toBeDefined()
  await ui.unmount()
})

test('the stats pane lays out Python values and follows focus and supplies every table row for native scrolling', async ($, on) => {
  let runs = 0
  const view = { ...statsView, labels: { ...statsView.labels, less: 'Less activity', more: 'More activity' } }
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/plugin' } }))
  on('env.get', () => ({ value: undefined }))
  on('process.run', () => {
    runs++
    return { value: processReport(JSON.stringify(view)) }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  const landed: string[] = []
  on('ui.focus', { plugin: 'muster' }, (_, e) => {
    if (e.element) landed.push(e.element)
    return {}
  })
  await $.command.run(statsCommand)
  const ui = await $.ui.mount({ ...statsPane, props: { ...statsPane.props, scroll: { offset: 0, bodyRows: 7 } } })
  const line = async (text: RegExp | string) => (await ui.find({ type: 'Text', text }))?.text
  for (const name of ['Overview', 'Repos', 'Workers', 'Models']) expect(await ui.find({ text: name })).toBeDefined()
  expect(await line(/Mon\s+░░/)).toBeDefined()
  expect(await line(/▒▒/)).toBeDefined()
  expect(await line(/Wed\s+▓▓/)).toBeDefined()
  expect(await line(/██/)).toBeDefined()
  expect(await line(/Fri\s+··/)).toBeDefined()
  expect(await line(/Less activity ░ ▒ ▓ █ More activity/)).toBeDefined()
  for (const text of [statsView.ranges[0]!.usage, statsView.ranges[0]!.types, statsView.ranges[0]!.fun, statsView.legacy_note]) {
    expect(await line(text)).toBeDefined()
  }
  expect((await ui.find({ type: 'Text', text: statsView.ranges[0]!.fun }))?.props.color).toBe('suggestion')
  expect(await line(view.labels.pane_hint)).toBeDefined()
  expect(await line(/4 \(4 settled\/0 open\)/)).toBeDefined()
  const autofocus = async () => (await ui.findAll({ type: 'Button' })).filter(button => button.props.autoFocus).map(button => button.text)
  expect(await autofocus()).toEqual(['Overview'])
  const focus = (element: string) => $.ui.focus({
    component: 'Pane', requestId: 'muster-stats', plugin: 'muster', element, origin: { kind: 'person' },
  })
  await focus('stats-range-1')
  expect(await line(/2 \(2 settled\/0 open\)/)).toBeDefined()
  await focus('stats-tab-1')
  expect(await autofocus()).toEqual(['Repos'])
  expect(await line(/Cost\/accepted/)).toBeDefined()
  expect(await line(/project-a.*75%\* ████████··.*≥\$0\.26/)).toBeDefined()
  expect((await ui.find({ type: 'Text', text: /^\s*████████··$/ }))?.props.color).toBe('claude')
  expect((await ui.find({ type: 'Text', text: /^\s*75%\*$/ }))?.props.dimColor).toBe(true)
  expect(await line(statsView.ranges[0]!.sample_note)).toBeDefined()
  expect(await line(/project-f/)).toBeDefined()
  await focus('stats-tab-2')
  expect(await line(/worker-a\s+model-a/)).toBeDefined()
  await focus('stats-tab-3')
  expect((await ui.findAll({ type: 'Text', text: 'Repo: project-a' })).length).toBe(1)
  expect(await line(/model-b.*75%\*/)).toBeDefined()
  expect(await line('Matchup note from Python')).toBeDefined()
  await focus('stats-tab-1')
  expect(await line(/project-a/)).toBeDefined()
  expect(landed).toEqual(['stats-range-1', 'stats-tab-1', 'stats-tab-2', 'stats-tab-3', 'stats-tab-1'])
  expect((await ui.findAll({ type: 'Button' })).map(b => b.props.hotkey)).toEqual(['1', '2', '3', '4', 'a', 'w', 'm'])
  await ui.redraw({ ...statsPane.props, bodyColumns: 70 })
  expect(await line(/Repo\s+Type\s+Set\s+First pass.*\$\/ok/)).toBeDefined()
  await ui.press({ key: 'stats-tab-0' })
  expect(await line(/2 \(2 settled\/0 open\)/)).toBeDefined()
  await ui.press({ key: 'stats-range-0' })
  expect(await line(/4 \(4 settled\/0 open\)/)).toBeDefined()
  expect(runs).toBe(1)
  await ui.unmount()
})

test('the first /muster of a session toasts once when a newer release tag is out', async ($, on) => {
  const toasts: string[] = []
  let runs = 0
  on('prompt.submit', (_: any, e: any) => e)
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: '/p' } }))
  on('fs.read', (_: any, e: any) => (e.path === '/p/.claude-plugin/plugin.json' ? { value: '{"version": "0.10.2"}' } : { deny: 'ENOENT' }))
  on('process.run', (_: any, e: any) => {
    expect(e.argv.slice(0, 2)).toEqual(['git', 'ls-remote'])
    runs++
    return { value: processReport('a\trefs/tags/v0.9.0\nb\trefs/tags/v0.10.2\nc\trefs/tags/v0.10.10\nd\trefs/tags/v1.0.0-rc\n') }
  })
  on('ui.toast', (_: any, e: any) => {
    toasts.push(JSON.stringify(e))
    return { value: undefined }
  })
  const clock = mock.clock(on)
  await $.prompt.submit({ text: 'fix the retry logic', wait: false, origin: { kind: 'composer' } })
  await clock.settle()
  expect(runs).toBe(0)
  await $.prompt.submit({ text: '/muster fix it', wait: false, origin: { kind: 'composer' } })
  await clock.settle()
  expect(toasts).toHaveLength(1)
  expect(toasts[0]).toContain('muster 0.10.10 is out (you have 0.10.2)')
  await $.prompt.submit({ text: 'muster: and the docs', wait: false, origin: { kind: 'composer' } })
  await clock.settle()
  expect(runs).toBe(1)
  expect(toasts).toHaveLength(1)
})

test('running tasks show live context usage with threshold colors and finished tasks append peak ctx', async ($, on) => {
  const run = '20261120-1000-ctx'
  const t = tree('/h/.muster/runs', {
    [run]: {
      low: { ...task('running', 'pid=0\n'), title: 'normal ctx' },
      warn: { ...task('running', 'pid=0\n'), title: 'warning ctx' },
      hot: { ...task('running', 'pid=0\n'), title: 'danger ctx' },
      nowin: { ...task('running', 'pid=0\n'), title: 'unknown window' },
      done: { ...task('done'), title: 'finished with window' },
      doneplain: { ...task('done'), title: 'finished no window' },
    },
  })
  t[`/h/.muster/runs/${run}/low/ctx`] = JSON.stringify({ now: 290_000, peak: 290_000, window: 828_000 })
  t[`/h/.muster/runs/${run}/warn/ctx`] = JSON.stringify({ now: 500_000, peak: 500_000, window: 828_000 })
  t[`/h/.muster/runs/${run}/hot/ctx`] = JSON.stringify({ now: 663_000, peak: 663_000, window: 828_000 })
  t[`/h/.muster/runs/${run}/nowin/ctx`] = JSON.stringify({ now: 290_000, peak: 290_000, window: null })
  t[`/h/.muster/runs/${run}/done/usage`] = JSON.stringify({
    model: 'gpt-6-astra', input: 1_500_000, cached: 1_200_000, output: 14_000, usd: 2.5, billing: 'subscription',
    ctx_peak: 290_000, ctx_window: 828_000,
  })
  t[`/h/.muster/runs/${run}/doneplain/usage`] = JSON.stringify({
    model: 'gemini-x', input: 600_000, cached: 500_000, output: 8_000, usd: null, billing: 'subscription',
    ctx_peak: 290_000,
  })
  await mountWith($, on, t)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /ctx 290k \/ 828k \(35%\)/ }))?.text).toMatch(/^\s+ctx 290k \/ 828k \(35%\)$/)
  expect((await ui.find({ type: 'Text', text: /^\(35%\)$/ }))?.props.color).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /ctx 500k \/ 828k \(60%\)/ }))?.text).toMatch(/^\s+ctx 500k \/ 828k \(60%\)$/)
  expect((await ui.find({ type: 'Text', text: /^\(60%\)$/ }))?.props.color).toBe('warning')
  expect((await ui.find({ type: 'Text', text: /ctx 663k \/ 828k \(80%\)/ }))?.text).toMatch(/^\s+ctx 663k \/ 828k \(80%\)$/)
  expect((await ui.find({ type: 'Text', text: /^\(80%\)$/ }))?.props.color).toBe('error')
  expect((await ui.find({ type: 'Text', text: /^\s+ctx 290k$/ }))?.text).toMatch(/^\s+ctx 290k$/)
  expect((await ui.find({ type: 'Text', text: /in 1\.50M/ }))?.text).toMatch(/in 1\.50M \(80% cached\) · out 14k · ≈\$2\.50 · peak ctx 290k \(35%\)$/)
  expect((await ui.find({ type: 'Text', text: /in 600k/ }))?.text).toMatch(/in 600k \(83% cached\) · out 8k · no price · peak ctx 290k$/)
  await ui.unmount()
})

const autoDir = `${R}/.auto-S1`
const autoStart = new Date('2026-11-05T11:00:00').getTime() / 1000
const autoId = '20261105-110000-a3f1'
const autoFiles = (overrides: Record<string, unknown> = {}): Record<string, string> => ({
  [`${autoDir}/goal.md`]: '# Verify the release\n',
  [`${autoDir}/state.json`]: JSON.stringify({
    version: 1, id: autoId, session_id: 'S1', status: 'active',
    started: '2026-11-05 11:00:00', started_at: autoStart,
    deadline: '2026-11-05 19:00:00', deadline_at: autoStart + 8 * 3600,
    max_tasks: 60, budget_tokens: null, tasks_started: 0, attempts_started: 0,
    last_cycle_kind: '', cycle_at: 0, acceptance_done: 0, acceptance_total: 0,
    blocker_key: '', blocker_streak: 0, no_progress: 0, ended: '', ended_at: 0, end_reason: '',
    ...overrides,
  }),
})

const mountAuto = async ($: any, on: any, files: Record<string, string>, opts: Parameters<typeof mountWith>[3] = {}) => {
  const clock = mock.clock(on, { now: (autoStart + 32 * 60) * 1000 })
  await mountWith($, on, files, { ...opts, clock: true })
  await clock.settle()
  return clock
}

const autoCommand = { ...statsCommand, command: 'muster-auto' } as const
const nonUserOrigins = [{ kind: 'plugin', name: 'other', asUser: true }, { kind: 'sdk' }, { kind: 'scheduled-trigger' }] as const

const capturePrompts = (on: import('claude-code').On) => {
  const prompts: string[] = []
  on('prompt.submit', (_, e) => {
    prompts.push(e.text)
    return e
  })
  return prompts
}

test('muster-auto registers as immediate and starts a model turn only for a user goal', async ($, on) => {
  const registered: { name: string; immediate?: boolean; argumentHint?: string }[] = []
  const opened: string[] = []
  const prompts = capturePrompts(on)
  const clock = await mountAuto($, on, {}, { registered, opened })
  const spec = registered.find(c => c.name === 'muster-auto')
  expect(spec?.immediate).toBe(true)
  expect(spec?.argumentHint).toMatch(/goal/i)
  const args = 'Verify the release'
  for (const origin of nonUserOrigins) await $.command.run({ ...autoCommand, args, origin })
  await clock.settle()
  expect(prompts).toEqual([])
  expect(opened).toEqual([])
  expect((await $.command.run({ ...autoCommand, args })).text).toContain('queued')
  await clock.settle()
  expect(opened).toContain('muster')
  expect(prompts).toHaveLength(1)
  expect(prompts[0]).toContain(args)
  expect(prompts[0]).toMatch(/auto/i)
})

test('off cancels the queued first turn before the command releases it', async ($, on) => {
  const prompts = capturePrompts(on)
  const clock = await mountAuto($, on, {})
  await $.command.run({ ...autoCommand, args: 'Verify the release' })
  await $.command.run({ ...autoCommand, args: 'stop' })
  await clock.settle()
  expect(prompts).toEqual([])
})

test('muster-auto status opens the pane and an active goal cannot be replaced', async ($, on) => {
  const opened: string[] = []
  const prompts = capturePrompts(on)
  await mountAuto($, on, autoFiles(), { opened, run: () => processReport('active: Verify the release') })
  for (const args of ['', 'status']) {
    const status = await $.command.run({ ...autoCommand, args })
    expect(status.text).toMatch(/active|Verify the release|Idle/)
  }
  expect(opened).toEqual(['muster', 'muster'])
  const refused = await $.command.run({ ...autoCommand, args: 'Replace the goal', origin: { kind: 'bridge' } })
  expect(refused.text).toContain('/muster-auto off')
  const prefix = await $.prompt.submit({ text: 'muster auto: Replace the goal', wait: false, origin: { kind: 'composer' } })
  expect(prefix.drop).toContain('/muster-auto off')
  expect(prompts).toEqual([])
})

test('an unsafe session id cannot authorize an auto goal', async ($, on) => {
  const prompts = capturePrompts(on)
  await mountAuto($, on, {}, { session: '../other' })
  const result = await $.command.run({ ...autoCommand, args: 'Verify the release' })
  expect(result.text).toMatch(/session/i)
  expect(prompts).toEqual([])
})

test('only a user can revoke auto with the immediate off command', async ($, on) => {
  const calls: string[][] = []
  await mountAuto($, on, autoFiles(), { run: argv => {
    if (argv[2] === 'auto') calls.push(argv)
    return processReport('stopped')
  } })
  const stop = { ...autoCommand, args: 'off' }
  for (const origin of nonUserOrigins) await $.command.run({ ...stop, origin })
  expect(calls).toEqual([])
  const result = await $.command.run(stop)
  expect(calls).toEqual([['python3', '/plugin/skills/muster/muster.py', 'auto', 'end', 'S1', 'stopped', '--reason', 'user ran /muster-auto off', '--goal-id', autoId]])
  expect(result.text).toMatch(/stop|off/i)
  expect(result.context?.join()).toMatch(/no longer|revok|not active/i)
})

test('the auto prefix appends context to unchanged composer and bridge prompts only', async ($, on) => {
  const opened: string[] = []
  on('prompt.submit', (_, e) => e)
  await mountAuto($, on, {}, { opened })
  const prompt = { text: '  MusTer  AUTO :  verify the release  ', context: ['prior context'], wait: false }
  for (const origin of nonUserOrigins) {
    const result = await $.prompt.submit({ ...prompt, origin })
    expect(result.context).toEqual(prompt.context)
  }
  expect(opened).toEqual([])
  for (const kind of ['composer', 'bridge'] as const) {
    const result = await $.prompt.submit({ ...prompt, origin: { kind } })
    expect(result.text).toBe(prompt.text)
    expect(result.context).toHaveLength(2)
    expect(result.context?.[0]).toBe('prior context')
    expect(result.context?.[1]).toMatch(/auto/i)
  }
  expect(opened).toEqual(['muster', 'muster'])
})

test('resume and compaction restore only the current active goal and reconcile missing outcomes', async ($, on) => {
  const files = autoFiles()
  on('classic.SessionStart', () => ({ additionalContext: ['prior context'] }))
  on('prompt.submit', (_, e) => e)
  await mountAuto($, on, files)
  await $.prompt.submit({ text: 'continue verifying', wait: false, origin: { kind: 'composer' } })
  const context = async (source: 'compact' | 'resume', session = 'S1') =>
    (await $.classic.SessionStart({ source, session_id: session })).additionalContext?.join('\n')
  const active = await context('compact')
  expect(active).toContain('prior context')
  expect(active).toContain('continue verifying')
  expect(active).toContain(autoId)
  expect(active).toContain(`${autoDir}/goal.md`)
  expect(active).toContain('muster.py auto status S1 --json')
  expect(active).toContain('auto decide')
  expect(active).toContain('auto outcome')
  const resumed = await context('resume')
  expect(resumed).toContain(`${autoDir}/goal.md`)
  expect(resumed).toContain('pending_decisions')
  expect(resumed).toContain(`--goal-id ${autoId}`)
  expect(resumed).not.toContain('continue verifying')
  expect(await context('resume', 'S2')).toBe('prior context')
  files[`${R}/.off-S1`] = ''
  expect(await context('resume')).not.toContain('auto status')
  delete files[`${R}/.off-S1`]
  Object.assign(files, autoFiles({ status: 'blocked', ended_at: autoStart + 900 }))
  expect(await context('compact')).toMatch(/no longer|revok|not active/i)
  expect(await context('resume')).not.toContain('auto status')
})

const stopping = { session_id: 'S1', stop_hook_active: false }
const autoWaits = [
  ...['shell', 'subagent', 'workflow', 'monitor'].map(type => ({ background_tasks: [{ id: 'job', type, status: 'running', description: 'check' }] })),
  { session_crons: [{ id: 'wake', schedule: '0 9 * * *', recurring: true, prompt: 'check' }] },
]

test('Stop scopes Auto reviews to this goal and defers interactive reviews until it ends', async ($, on) => {
  const files = {
    ...autoFiles(), ...waitingTree(),
    ...tree(R, { mix: {
      review: task('done', `changes=1 file\ngoal_id=${autoId}\n`),
      'review-r2': task('running'),
      previous: task('done', 'changes=1 file\ngoal_id=older\n'),
    } }),
  }
  let prevent = true
  on('classic.Stop', () => prevent ? { preventContinuation: true } : { block: 'lower block' })
  await mountAuto($, on, files)
  expect((await $.classic.Stop(stopping)).block).toBeUndefined()
  prevent = false
  const joined = (await $.classic.Stop(stopping)).block
  expect(joined).toContain('lower block')
  expect(joined).toContain('mix/review')
  expect(joined).not.toMatch(/20261119-1000-wait|previous|review-r2/)
  expect(joined).toContain('only for authorization')
  expect(joined).not.toContain("If one needs the user's decision")
  expect((await $.classic.Stop({ ...stopping, stop_hook_active: true })).block).toBe('lower block')
  Object.assign(files, autoFiles({ status: 'stopped' }))
  expect((await $.classic.Stop(stopping)).block).toContain('20261119-1000-wait/rev')
  expect((await $.classic.Stop(stopping)).block).toBe('lower block')
})

test('a stalled Auto task prompts an in-scope decision, not a request for user input', async ($, on) => {
  const notices = capturePrompts(on)
  on('fs.stat', () => ({ value: { kind: 'file', size: 0, isLink: false, mtimeMs: autoStart * 1000 } }))
  await mountAuto($, on, {
    ...autoFiles(),
    ...tree(R, { run: { job: task('running', `goal_id=${autoId}\npid=0\n`), manual: task('running') } }),
  })
  expect(notices).toHaveLength(1)
  expect(notices[0]).toContain('auto decide')
  expect(notices[0]).toContain('auto outcome')
  expect(notices[0]).toContain(`--goal-id ${autoId}`)
  expect(notices[0]).not.toContain('run/manual')
  expect(notices[0]).not.toContain('ask the user')
})

test('answering an unrelated inbox item during Auto cannot direct work under the active goal', async ($, on) => {
  const submitted = capturePrompts(on)
  const filled: string[] = []
  on('prompt.fill', (_, e) => {
    filled.push(e.text)
    return { isFilled: true, text: e.text, cursor: e.text.length }
  })
  const files = { ...autoFiles(), ...inboxTree(), ...tree(R, { earlier: { job: task('failed', 'goal_id=old-goal\n') } }) }
  files[`${R}/earlier/job/decision.md`] = 'Question: Publish?\nOptions:\n- Publish\n- Skip'
  await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ text: /To decide · 2/ })).toBeDefined()
  await ui.press({ key: 'other:earlier/job' })
  await ui.press({ key: 'decide:earlier/job:1' })
  await ui.press({ key: 'decide:20261123-1100-inbox/ask:1' })
  expect(filled[0]).toContain('old-goal')
  expect(submitted[0]).toContain('old-goal')
  expect(submitted).toHaveLength(2)
  for (const reply of [...submitted, ...filled]) {
    expect(reply).toContain('Record only')
    expect(reply).not.toContain('carry it out')
  }
  await ui.unmount()
})

test('an ended goal and a limit refusal cannot trigger stall, rerun or review reminders', async ($, on) => {
  const notices = capturePrompts(on)
  on('classic.Stop', () => ({}))
  on('fs.stat', () => ({ value: { kind: 'file', size: 0, isLink: false, mtimeMs: autoStart * 1000 } }))
  const meta = `goal_id=${autoId}\nfinished=2026-11-05 11:00:00\n`
  const files = {
    ...autoFiles({ status: 'task_limited' }),
    ...tree(R, {
      ended: { review: task('done', meta + 'changes=1 file\n'), failed: task('failed', meta) },
      late: { stale: task('running', meta) },
      refused: { denied: task('failed: refused, auto task_limited', 'failure=auto_limit\nfinished=2026-11-05 11:00:00\n') },
    }),
  }
  await mountAuto($, on, files)
  expect((await $.classic.Stop(stopping)).block).toBeUndefined()
  expect(notices).toEqual([])
})

const mountAutoTurns = async ($: any, on: import('claude-code').On, files = autoFiles()) => {
  const prompts = capturePrompts(on)
  const commands: string[][] = []
  const agents: { id: string; description: string; type: string; status: string }[] = []
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('classic.Stop', () => ({}))
  on('session.stop', (_, e) => e)
  const clock = await mountAuto($, on, files, { agents, run: argv => {
    if (argv[2] === 'auto') commands.push(argv.slice(2))
    return processReport('stopped')
  } })
  let turn = 0
  const start = async (agentId?: string) => {
    const turnId = String(++turn)
    await $.turn.start({ turnId, text: '', agentId })
    return async (reason = 'answer') => {
      await $.turn.complete({ turnId, agentId, reason, isAborted: reason === 'aborted', answer: '', durationMs: 100,
        ...(reason === 'refusal' ? { refusal: { category: null, explanation: null } } : {}) })
      await clock.settle()
    }
  }
  return { start, prompts, commands, agents, clock }
}

test('each background or scheduled wake source suppresses both the Stop block and the answer wake-up', async ($, on) => {
  const { start, prompts } = await mountAutoTurns($, on)
  for (const source of autoWaits) {
    const complete = await start()
    expect((await $.classic.Stop({ ...stopping, ...source })).block).toBeUndefined()
    await complete()
  }
  expect(prompts).toEqual([])
  const complete = await start()
  expect((await $.classic.Stop(stopping)).block).toMatch(/auto/i)
  expect((await $.classic.Stop(stopping)).block).toBeUndefined()
  expect((await $.classic.Stop({ ...stopping, stop_hook_active: true })).block).toBeUndefined()
  await complete()
  expect(prompts).toHaveLength(1)
  expect(prompts[0]).toContain(autoId)
  expect(prompts[0]).toContain('auto status')
})

test('a queued user prompt takes precedence and a late wake cannot outlive a stopped goal', async ($, on) => {
  const { start, prompts, commands } = await mountAutoTurns($, on)
  const queued = await start()
  await $.prompt.submit({ text: 'How is it going?', turnId: '1', wait: true, origin: { kind: 'composer' } })
  await queued()
  expect(prompts).toEqual(['How is it going?'])
  const answer = await start()
  await answer()
  expect(prompts).toHaveLength(2)
  const interrupted = await start()
  await $.session.stop({ isTurnRunning: true })
  await interrupted('aborted')
  expect(commands).toHaveLength(1)
  const late = await $.prompt.submit({ text: prompts[1]!, wait: false, origin: { kind: 'plugin', name: 'muster' } })
  expect(late.drop).toBeDefined()
  const user = await $.prompt.submit({ text: 'What happened?', wait: false, origin: { kind: 'composer' } })
  expect(user.context?.join()).toContain('no longer apply')
})

test('only tasks of the active goal suppress its wake-up, as does a live agent on answer', async ($, on) => {
  const files = { ...autoFiles(), ...tree(R, { run: {
    job: task('queued', `goal_id=${autoId}\n`), manual: task('running'), stale: task('queued', 'goal_id=older\n'),
  } }) }
  const { start, prompts, agents } = await mountAutoTurns($, on, files)
  for (const status of ['queued', 'running']) {
    files[`${R}/run/job/status`] = status
    const complete = await start()
    expect((await $.classic.Stop(stopping)).block).toBeUndefined()
    await complete()
  }
  files[`${R}/run/job/status`] = 'done'
  agents.push({ id: 'agent', description: 'review', type: 'reviewer', status: 'running' })
  const complete = await start()
  await complete()
  expect(prompts).toEqual([])
  agents.pop()
  const idle = await start()
  await idle()
  expect(prompts).toHaveLength(1)
})

test('an answer never wakes a replacement or limited goal, nor can an agent, refusal or error wake it', async ($, on) => {
  const files = autoFiles()
  const { start, prompts, commands } = await mountAutoTurns($, on, files)
  for (const reason of ['refusal', 'error']) {
    const complete = await start()
    await complete(reason)
  }
  const main = await start()
  const agent = await start('agent')
  await agent()
  const aborted = await start('other-agent')
  await aborted('aborted')
  expect(commands).toEqual([])
  Object.assign(files, autoFiles({ id: '20261105-113000-b4a2' }))
  expect((await $.classic.Stop(stopping)).block).toBeUndefined()
  await main()
  const complete = await start()
  Object.assign(files, autoFiles({ id: '20261105-113000-b4a2', status: 'budget_limited' }))
  await complete()
  expect(prompts).toEqual([])
  Object.assign(files, autoFiles({ id: '20261105-113100-c5a3' }))
  const current = await start()
  await current()
  expect(prompts).toHaveLength(1)
  expect(prompts[0]).toContain('20261105-113100-c5a3')
})

test('a pending wake excludes a second submission and a drop releases it for the next cycle', async ($, on) => {
  const files = autoFiles()
  const toasts: string[] = []
  let submitted!: () => void
  const started = new Promise<void>(resolve => { submitted = resolve })
  let drop!: (result: { drop: string }) => void
  const pending = new Promise<{ drop: string }>(resolve => { drop = resolve })
  let calls = 0
  on('prompt.submit', (_, e) => {
    calls++
    submitted()
    return calls === 1 ? pending : e
  })
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  const clock = await mountAuto($, on, files, { toasts })
  const answer = async (turnId: string) => {
    await $.turn.start({ text: '', turnId })
    await $.turn.complete({ turnId, reason: 'answer', isAborted: false, answer: '', durationMs: 100 })
  }
  await answer('first')
  await started
  Object.assign(files, autoFiles({ tasks_started: 1, attempts_started: 1 }))
  await answer('second')
  expect(calls).toBe(1)
  drop({ drop: 'session busy' })
  await clock.settle()
  expect(toasts.join()).toContain('session busy')
  await answer('third')
  await clock.settle()
  expect(calls).toBe(2)
})

test('wake-ups deduplicate each cycle and stop at two until new acceptance or a new task', async ($, on) => {
  const files = autoFiles({ acceptance_total: 2 })
  const { start, prompts, clock } = await mountAutoTurns($, on, files)
  await clock.advance(10_000)
  expect(prompts).toEqual([])
  const answer = async (cycle: number, accepted = 0, tasks = 0) => {
    Object.assign(files, autoFiles({
      last_cycle_kind: 'no_progress', cycle_at: autoStart + cycle,
      acceptance_total: 2, acceptance_done: accepted, tasks_started: tasks, attempts_started: tasks,
    }))
    const complete = await start()
    await complete()
  }
  await answer(1)
  await answer(1)
  expect(prompts).toHaveLength(1)
  await answer(2)
  await answer(3)
  expect(prompts).toHaveLength(2)
  await answer(4, 1)
  await answer(5, 1)
  expect(prompts).toHaveLength(4)
  await answer(6, 1, 1)
  expect(prompts).toHaveLength(5)
})

for (const action of ['session.stop', 'aborted']) {
  test(`${action} revokes immediately, even before the next poll sees stopped`, async ($, on) => {
    const { start, prompts, commands, clock } = await mountAutoTurns($, on)
    const complete = await start()
    if (action === 'session.stop') {
      await $.session.stop({ isTurnRunning: true })
      await clock.settle()
    } else {
      await complete('aborted')
    }
    expect(commands).toEqual([['auto', 'end', 'S1', 'stopped', '--reason', 'interrupted by user', '--goal-id', autoId]])
    expect((await $.classic.Stop(stopping)).block).toBeUndefined()
    if (action === 'session.stop') await complete()
    expect(prompts).toEqual([])
  })
}

const autoBand = { plugin: 'muster', surface: 'terminal', component: 'AbovePrompt', props: { hasSurvey: false } as any } as const

test('the Auto header and band start before any run, yield to surveys and clear with the session', async ($, on) => {
  const opts = { session: 'S1', clock: true }
  const clock = mock.clock(on, { now: (autoStart + 120) * 1000 })
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await mountWith($, on, autoFiles(), opts)
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const band = await $.ui.mount(autoBand)
  expect((await band.find({ text: /^∞ auto$/ }))?.props.color).toBe('claude')
  expect(await band.find({ text: /0\/60 · 7h58m left/ })).toBeDefined()
  expect(await band.find({ text: /0\/0/ })).toBeUndefined()
  expect(await ui.find({ text: /∞ Auto mode · Idle · ⏱ 2m/ })).toBeDefined()
  expect(await ui.find({ text: /Verify the release/ })).toBeDefined()
  expect(await ui.find({ text: /Acceptance|no-progress|blocker|No Muster runs/ })).toBeUndefined()
  expect(await ui.find({ text: /7h 58m left \(until 19:00\) · 0\/60 tasks · attempts 0\/180 · 0 worker tokens · -/ })).toBeDefined()
  const panel = await $.command.run({ ...autoCommand, command: 'muster-panel' })
  expect(panel.text).toContain('∞ Auto mode · Idle')
  expect(panel.text).toContain('Verify the release')
  await clock.advance(5000)
  expect(await ui.find({ text: /⏱ 2m05s/ })).toBeDefined()
  opts.session = 'S2'
  await clock.advance(5000)
  expect(await band.find({ text: /∞ auto/ })).toBeUndefined()
  expect(await ui.find({ text: /Auto mode|Verify the release/ })).toBeUndefined()
  await band.unmount()
  await ui.unmount()
  opts.session = 'S1'
  await clock.advance(5000)
  const survey = await $.ui.mount({ ...autoBand, props: { hasSurvey: true } as any })
  expect(await survey.find({ text: /engine/ })).toBeDefined()
  await survey.unmount()
})

test('the shaped runs and auto atoms skip hidden runs and keep goal ids only on bound tasks', async ($, on) => {
  const shapes: Record<string, string> = {}
  on('state.set', (_, e, next) => {
    if (e.plugin === 'muster' && e.value) shapes[e.key] = e.value.shape
    return next(e)
  })
  const files = {
    ...autoFiles(),
    ...tree(R, { '.hidden': { hidden: task('running') }, normal: { manual: task('done'), job: task('running', `goal_id=${autoId}\n`) } }),
  }
  await mountAuto($, on, files)
  expect(shapes.runs).toBe('runs-21')
  expect(shapes.auto).toBe('auto-3')
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ text: /hidden/ })).toBeUndefined()
  expect(await ui.find({ text: /1 runs · 2 tasks/ })).toBeDefined()
  expect((await ui.find({ text: /^Pursuing$/ }))?.props.color).toBe('claude')
  await ui.unmount()
})

test('Auto sums only recorded attempts of its goal, with quota colors, partial and corrupt usage', async ($, on) => {
  const meta = `goal_id=${autoId}\n`
  const state = {
    tasks_started: 48, attempts_started: 144, budget_tokens: 50000000, acceptance_done: 3, acceptance_total: 3,
    no_progress: 2, blocker_key: 'build', blocker_streak: 2, last_cycle_kind: 'progress', cycle_at: autoStart + 1800,
  }
  const files: Record<string, string> = {
    ...autoFiles(state),
    ...tree(R, { run: {
      job: task('failed', meta), 'job-r2': task('running', meta), manual: task('done'), old: task('done', 'goal_id=previous\n'),
      foreign: { status: 'done', meta: `session=S2\n${meta}` },
    } }),
    ...inboxTree(),
  }
  const usage = (usd: number | null, input: number) => JSON.stringify({ input, output: 100000, cached: 90000, usd, billing: 'subscription' })
  for (const name of ['manual', 'foreign', 'old']) files[`${R}/run/${name}/usage`] = usage(10, 10000000)
  files[`${R}/run/job/usage`] = usage(8.4, 12300000)
  const clock = await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const band = await $.ui.mount(autoBand)
  const color = async (text: RegExp) => (await ui.find({ type: 'Text', text }))?.props.color
  expect((await band.find({ text: /^∞ auto$/ }))?.props.color).toBe('warning')
  expect(await band.find({ text: /⇉ muster/ })).toBeDefined()
  expect(await band.find({ text: /⚖️ 1 to decide/ })).toBeDefined()
  expect(await color(/^Acceptance 3\/3/)).toBe('success')
  expect(await color(/^48\/60 tasks$/)).toBe('warning')
  expect(await color(/^attempts 144\/180$/)).toBe('warning')
  expect(await color(/^≥12\.4M\/50M worker tokens$/)).toBe('warning')
  expect(await color(/^≥≈\$8\.40$/)).toBe('warning')
  expect(await color(/^ · no-progress 2\/3$/)).toBe('warning')
  expect(await color(/^ · blocker build ×2\/3$/)).toBe('warning')
  expect(await ui.find({ text: /cycle: progress 2m ago/ })).toBeDefined()
  files[`${R}/run/job-r2/usage`] = usage(null, 27500000)
  Object.assign(files, autoFiles({ ...state, tasks_started: 60 }))
  await clock.advance(5000)
  expect(await color(/^40M\/50M worker tokens$/)).toBe('warning')
  expect(await color(/^≥≈\$8\.40$/)).toBe('warning')
  expect(await color(/^60\/60 tasks$/)).toBe('error')
  files[`${R}/run/job-r2/usage`] = usage(0.6, 37500000)
  await clock.advance(5000)
  expect(await color(/^50M\/50M worker tokens$/)).toBe('error')
  expect(await color(/^≈\$9\.00$/)).toBe('permission')
  files[`${R}/run/job-r2/usage`] = '{'
  await clock.advance(5000)
  expect(await color(/^unknown\/50M worker tokens$/)).toBe('warning')
  await band.unmount()
  await ui.unmount()
})

test('a verified wait and a live agent change the Auto state, with time warnings below 20 percent', async ($, on) => {
  const files = autoFiles({ deadline_at: autoStart + 2400, deadline: '2026-11-05 11:40:00' })
  const clock = await mountAuto($, on, files, { agents: [{ id: 'a', status: 'running', type: 'review', description: 'check' }] })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const band = await $.ui.mount(autoBand)
  expect((await ui.find({ text: /^Pursuing$/ }))?.props.bold).toBe(true)
  expect((await ui.find({ text: /^⏱ 32m$/ }))?.props.color).toBe('text')
  expect((await band.find({ text: /^∞ auto$/ }))?.props.color).toBe('warning')
  const state = { last_cycle_kind: 'verified_wait', cycle_at: autoStart + 1920, deadline: '2026-11-05 11:40:00' }
  Object.assign(files, autoFiles({ ...state, deadline_at: autoStart + 2400 }))
  await clock.advance(5000)
  expect((await ui.find({ text: /^Waiting$/ }))?.props.color).toBe('suggestion')
  expect((await ui.find({ text: /^7m55s left/ }))?.props.color).toBe('warning')
  Object.assign(files, autoFiles({ ...state, deadline_at: autoStart + 1929 }))
  await clock.advance(5000)
  expect((await ui.find({ text: /^⏱ 32m10s$/ }))?.props.color).toBe('error')
  await ui.unmount()
  await band.unmount()
})

test('the decision history follows the inbox, folds and keeps corrupt lines separate from incomplete writes', async ($, on) => {
  const entry = { kind: 'decision', goal_id: autoId, at: '2026-11-05T11:24:00+08:00', task: 'run/job', question: 'How?', choice: 'Split work', why: 'Isolate\nfailures' }
  const files = {
    ...autoFiles(), ...inboxTree(),
    [`${autoDir}/decisions.jsonl`]: [JSON.stringify(entry), '{', JSON.stringify({ ...entry, choice: 'Verify again' }), '{"kind":'].join('\n'),
  }
  await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const buttons = (await ui.findAll({ type: 'Button' })).map(b => b.text).join('\n')
  expect(buttons).toMatch(/To decide · 1[\s\S]*▾ ∞ Auto decisions · 2/)
  expect(await ui.find({ text: /11:24.*Split work/ })).toBeDefined()
  expect(await ui.find({ text: /Why: Isolate failures/ })).toBeUndefined()
  await ui.press({ key: `auto/decision/${autoId}/row-0` })
  expect(await ui.find({ text: /Why: Isolate failures/ })).toBeDefined()
  expect(await ui.find({ text: /corrupt decision/ })).toBeDefined()
  expect(await ui.find({ text: /Verify again/ })).toBeDefined()
  for (const [key, open] of [['auto/decisions', false], ['expand-all', true], ['collapse-all', false], ['auto/decisions', true]] as const) {
    await ui.press({ key })
    expect(!!await ui.find({ text: /Verify again/ })).toBe(open)
  }
  await ui.unmount()
})

test('Auto keeps decisions to one line and unfolds the matching rationale and action outside the inbox', async ($, on) => {
  const entry = {
    kind: 'decision', goal_id: autoId, at: '2026-11-05T11:24:00+08:00', task: 'run/check', decision_id: 'first',
    by: 'agent', question: 'How to recover?', choice: 'Switch workers', why: 'Repeated timeouts',
    alternatives: 'Retry unchanged', risk: 'Extra setup time',
  }
  const second = { ...entry, decision_id: 'second', by: 'user', choice: 'Keep the scope' }
  const outcome = {
    kind: 'outcome', goal_id: autoId, at: '2026-11-05T11:28:00+08:00', decision_id: 'first',
    action: 'Reran the failed check', result: 'All 12 checks passed',
  }
  const files = autoFiles()
  const log = `${autoDir}/decisions.jsonl`
  files[log] = [entry, second].map(row => JSON.stringify(row) + '\n').join('')
  const clock = await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ text: /To decide/ })).toBeUndefined()
  expect(await ui.find({ text: /Agent.*Switch workers/ })).toBeDefined()
  expect(await ui.find({ text: /User.*Keep the scope/ })).toBeDefined()
  expect(await ui.find({ text: /Why:|Extra setup time/ })).toBeUndefined()
  expect(await ui.find({ text: /How to recover/ })).toBeUndefined()
  await ui.press({ key: `auto/decision/${autoId}/first` })
  expect(await ui.find({ text: /Why: Repeated timeouts/ })).toBeDefined()
  expect(await ui.find({ text: /Choice: Switch workers/ })).toBeUndefined()
  expect(await ui.find({ text: /Outcome: Not recorded/ })).toBeDefined()
  files[log] += JSON.stringify(outcome) + '\n'
  Object.assign(files, autoFiles({ status: 'complete', ended_at: autoStart + 1800 }))
  files[`${autoDir}/summary.md`] = '## Result\nRelease verified\n## Decisions\n- Duplicate note'
  await clock.advance(5000)
  expect(await ui.find({ text: /Auto decisions · 2/ })).toBeDefined()
  for (const text of [/How to recover/, /run\/check/, /Retry unchanged/, /Extra setup time/, /Action: Reran/, /Outcome: All 12/, /11:28/])
    expect(await ui.find({ text })).toBeDefined()
  expect(await ui.find({ text: /Duplicate note|Not recorded|corrupt decision/ })).toBeUndefined()
  await ui.press({ key: `auto/notes/${autoId}` })
  expect(await ui.find({ text: /Duplicate note/ })).toBeDefined()
  await ui.press({ key: `auto/decision/${autoId}/first` })
  await ui.press({ key: `auto/decision/${autoId}/second` })
  expect(await ui.find({ text: /Outcome: Not recorded/ })).toBeDefined()
  expect(await ui.find({ text: /2 unverified/ })).toBeDefined()
  expect(await ui.find({ text: /Action: Reran/ })).toBeUndefined()
  await ui.press({ key: 'collapse-all' })
  expect(await ui.find({ text: /Keep the scope|Release verified/ })).toBeUndefined()
  await ui.press({ key: 'expand-all' })
  expect(await ui.find({ text: /All 12 checks/ })).toBeDefined()
  files[log] += JSON.stringify({ ...outcome, decision_id: 'second', goal_id: 'other', result: 'Wrong goal' }) + '\n'
  await clock.advance(5000)
  expect(await ui.find({ text: /Wrong goal/ })).toBeUndefined()
  expect(await ui.find({ text: /corrupt decision/ })).toBeDefined()
  expect(await ui.find({ text: /Auto decisions · 2/ })).toBeDefined()
  await ui.unmount()
})

test('ended goals show decision notes from the report without guessing a count or an actor', async ($, on) => {
  const files = autoFiles({ status: 'complete', ended_at: autoStart + 188 })
  files[`${autoDir}/summary.md`] = [
    '# Goal', '## Result', 'Checks passed', '## Evidence', 'Detailed evidence',
    '## Decisions', '- Changed workers after a loop', '- Verified the retry', '## Usage', 'Private usage',
  ].join('\n')
  await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ text: /Auto decisions · from summary/ })).toBeDefined()
  expect(await ui.find({ text: /Changed workers after a loop/ })).toBeDefined()
  expect(await ui.find({ text: /Verified the retry/ })).toBeDefined()
  expect(await ui.find({ text: /Result: Checks passed/ })).toBeDefined()
  expect(await ui.find({ text: /Private usage|Detailed evidence|0 decisions|To decide|Agent ·/ })).toBeUndefined()
  await ui.press({ key: 'auto/decisions' })
  expect(await ui.find({ text: /Changed workers|Checks passed/ })).toBeUndefined()
  await ui.unmount()
})

test('Auto prioritizes exceptions, preserves evidence and matches task files to the same goal', async ($, on) => {
  const base = { goal_id: autoId, at: '2026-11-05T11:24:00+08:00' }
  const decision = { ...base, kind: 'decision', by: 'agent', question: 'How?', why: 'Time limit' }
  const outcome = { ...base, kind: 'outcome', action: 'Run checks', result: '12 passed', status: 'succeeded', evidence: 'npm test' }
  const records = [
    { ...decision, decision_id: 'a', choice: 'Use cache', task: 'run/old' },
    { ...outcome, decision_id: 'a' },
    { ...decision, decision_id: 'b', choice: 'Retry once', task: 'run/check', by: 'user' },
    { ...outcome, decision_id: 'b', status: 'failed', result: 'Timeout', evidence: 'run/check/check.txt' },
    { ...decision, decision_id: 'c', choice: 'Split work' },
    { ...outcome, decision_id: 'c', evidence: '' },
    { ...decision, decision_id: 'd', choice: 'Change tier', risk: 'Cost', task: 'run/build' },
    { ...outcome, decision_id: 'd' },
    { ...decision, decision_id: 'e', choice: 'Switch worker' },
    { ...outcome, decision_id: 'e', status: 'unverified', result: 'Canceled before verification' },
  ]
  const files = {
    ...autoFiles(), ...tree(R, { run: {
      check: task('failed: done check failed', `goal_id=${autoId}\nlog_path=/h/errors/check.txt\n`),
      build: task('done', `goal_id=${autoId}\nchanges=1 file\ncheck_timing={"wait_ms":0,"run_ms":1000}\n`),
      old: task('failed', 'goal_id=old\nlog_path=/h/other/old.log\n'),
    } }),
    [`${R}/run/build/review.md`]: 'Verdict: Approved\n',
    [`${autoDir}/decisions.jsonl`]: records.map(row => JSON.stringify(row) + '\n').join(''),
  }
  const clock = await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const buttons = async () => (await ui.findAll({ type: 'Button' })).map(b => b.text).join('\n')
  expect(await buttons()).toMatch(/Retry once[\s\S]*Split work[\s\S]*Switch worker[\s\S]*Change tier[\s\S]*Use cache/)
  expect(await ui.find({ text: /4 Agent · 1 User/ })).toBeDefined()
  expect(await ui.find({ text: /2 succeeded.*1 failed.*1 pending.*1 unverified/ })).toBeDefined()
  expect(await ui.find({ text: /corrupt decision/ })).toBeDefined()
  expect(await ui.find({ text: /Outcome: Timeout/ })).toBeDefined()
  expect(await ui.find({ text: /Risk: Cost/ })).toBeUndefined()
  await ui.press({ key: `auto/decision/${autoId}/b` })
  expect(await ui.find({ text: /Evidence: run\/check\/check.txt/ })).toBeDefined()
  expect(await ui.find({ text: /Log: \/h\/errors\/check.txt/ })).toBeDefined()
  await ui.press({ key: `auto/decision/${autoId}/a` })
  expect(await ui.find({ text: /Log: \/h\/other/ })).toBeUndefined()
  await ui.press({ key: `auto/decision/${autoId}/d` })
  expect(await ui.find({ text: /Risk: Cost/ })).toBeDefined()
  expect(await ui.find({ text: /Review: run\/build\/review.md · reviewed/ })).toBeDefined()
  expect(await ui.find({ text: /Check: run\/build\/check.txt/ })).toBeDefined()
  files[`${autoDir}/decisions.jsonl`] += JSON.stringify({ ...outcome, decision_id: 'c' }) + '\n'
  await clock.advance(5000)
  expect(await ui.find({ text: /3 succeeded.*1 failed.*1 unverified/ })).toBeDefined()
  expect(await ui.find({ text: /Evidence: run\/check\/check.txt/ })).toBeDefined()
  files[`${autoDir}/decisions.jsonl`] += JSON.stringify({ ...decision, decision_id: 'f', choice: 'Await confirmation' }) + '\n'
  await clock.advance(5000)
  expect(await buttons()).toMatch(/Await confirmation[\s\S]*More decisions · 1/)
  expect(await buttons()).not.toContain('Split work')
  await ui.press({ key: `auto/more/${autoId}` })
  expect(await buttons()).toContain('Split work')
  await ui.unmount()
})

test('Auto leads with the result and hangs long notes under their text in a narrow pane', async ($, on) => {
  const files = autoFiles({ status: 'complete', ended_at: autoStart + 100 })
  const choice = 'Share the stylesheet across the four pages'
  const entry = { kind: 'decision', goal_id: autoId, at: '2026-11-05T11:24:00+08:00', by: 'user', decision_id: 'a', question: 'How?', choice, why: 'Consistency' }
  files[`${autoDir}/decisions.jsonl`] = JSON.stringify(entry) + '\n'
  files[`${autoDir}/summary.md`] = '## Result\nPages ready\n## Decisions\n- ' + '\u9875'.repeat(15) + 'end\n- Second note'
  await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 36 } })
  const rows = (await ui.findAll({ type: 'Text', text: /Pages ready|Share the/ })).map(row => row.text)
  expect(rows[0]).toBe('Result: Pages ready')
  expect(rows[1]).toMatch(/User +Share the.*…$/)
  await ui.press({ key: `auto/decision/${autoId}/a` })
  expect(await ui.find({ text: new RegExp(`Choice: ${choice}`) })).toBeDefined()
  await ui.press({ key: `auto/notes/${autoId}` })
  expect(await ui.find({ text: /^    • \u9875{15}$/ })).toBeDefined()
  expect(await ui.find({ text: /^      end$/ })).toBeDefined()
  expect(await ui.find({ text: /^    • Second note$/ })).toBeDefined()
  await ui.unmount()
})

test('Auto keeps paths intact and limits the initial report notes', async ($, on) => {
  const files = autoFiles({ status: 'complete', ended_at: autoStart + 100 })
  const result = 'See src/core/parser.ts on feature/fix/parser at https://example.com/a/b'
  const notes = Array.from({ length: 25 }, (_, i) => `- Note ${i + 1}`)
  files[`${autoDir}/summary.md`] = ['## Result', result, '## Decisions', ...notes].join('\n')
  await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 100 } })
  expect((await ui.find({ text: /^Result:/ }))?.text).toBe(`Result: ${result}`)
  expect(await ui.find({ text: /Note 25/ })).toBeUndefined()
  await ui.press({ key: `auto/notes/${autoId}` })
  expect(await ui.find({ text: /Note 25/ })).toBeDefined()
  await ui.press({ key: 'collapse-all' })
  expect(await ui.find({ text: /Note 25|Result:/ })).toBeUndefined()
  await ui.unmount()
})

test('Auto previews the result in two rows and folds it even with no decisions', async ($, on) => {
  const files = autoFiles({ status: 'complete', ended_at: autoStart + 188, end_reason: 'Verified' })
  files[`${autoDir}/summary.md`] = [
    '# Auto goal summary', '', '## Result', '**Release verified.** ' + 'All checks passed. '.repeat(10),
    '## Evidence', 'Full report',
  ].join('\n')
  await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const preview = async () => (await ui.findAll({ type: 'Text', text: /Result: Release|checks passed/ })).map(row => row.text)
  const rows = await preview()
  expect(rows).toHaveLength(2)
  expect(rows[0]).toMatch(/^Result: Release verified\./)
  expect(rows[1]).toMatch(/^ {8}\S.*…$/)
  for (const row of rows) expect(row.length).toBeLessThanOrEqual(PANE.props.bodyColumns)
  expect(await ui.find({ text: /Auto goal summary|Full report|##/ })).toBeUndefined()
  await ui.press({ key: 'auto/decisions' })
  expect(await ui.find({ type: 'Button', text: /^▸ ∞ Auto decisions · 0$/ })).toBeDefined()
  expect(await preview()).toEqual([])
  await ui.press({ key: 'expand-all' })
  expect(await preview()).toEqual(rows)
  await ui.press({ key: 'collapse-all' })
  expect(await preview()).toEqual([])
  await ui.unmount()
})

test('ending hides the band prefix and freezes elapsed time and outcome colors even without runs', async ($, on) => {
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  const files = autoFiles()
  const clock = await mountAuto($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  const band = await $.ui.mount(autoBand)
  expect(await band.find({ text: /^∞ auto$/ })).toBeDefined()
  for (const [status, word, color] of [
    ['complete', 'Goal met', 'success'], ['blocked', 'Needs you', 'error'], ['time_limited', 'Time reached', 'warning'],
    ['task_limited', 'Task limit reached', 'warning'], ['budget_limited', 'Budget reached', 'error'], ['stopped', 'Stopped', 'subtle'],
  ] as const) {
    Object.assign(files, autoFiles({ status, ended_at: autoStart + 188, end_reason: 'Final outcome' }))
    files[`${autoDir}/summary.md`] = 'All work accounted for'
    await clock.advance(5000)
    expect(await band.find({ text: /∞ auto/ })).toBeUndefined()
    expect((await ui.find({ text: new RegExp(`^${word}$`) }))?.props.color).toBe(color)
    expect((await ui.find({ text: /^⏱ 3m08s$/ }))?.props.color).toBe('subtle')
    expect(await ui.find({ text: /left \(until/ })).toBeUndefined()
    expect(await ui.find({ text: /^Result: All work accounted for$/ })).toBeDefined()
    expect((await ui.find({ text: /^Result: $/ }))?.props.color).toBe(color)
  }
  await band.unmount()
  await ui.unmount()
})

test('a missing, corrupt or unknown goal never shows Auto and reports each broken file once', async ($, on) => {
  const files = autoFiles({ version: 2 })
  const toasts: string[] = []
  const clock = await mountAuto($, on, files, { toasts })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ text: /Auto mode/ })).toBeUndefined()
  delete files[`${autoDir}/state.json`]
  await clock.advance(5000)
  expect(await ui.find({ text: /Auto mode/ })).toBeUndefined()
  for (const raw of ['{', autoFiles({ deadline: null })[`${autoDir}/state.json`]!, autoFiles({ session_id: 'S2' })[`${autoDir}/state.json`]!]) {
    files[`${autoDir}/state.json`] = raw
    await clock.advance(5000)
    expect(await ui.find({ text: /Auto mode/ })).toBeUndefined()
  }
  Object.assign(files, autoFiles())
  delete files[`${autoDir}/goal.md`]
  await clock.advance(10000)
  expect(await ui.find({ text: /Auto mode/ })).toBeUndefined()
  expect(toasts.filter(t => t.includes('state.json'))).toHaveLength(1)
  expect(toasts.filter(t => t.includes('goal.md'))).toHaveLength(1)
  await ui.unmount()
})

test('folders named like `.pagecache` or `_ghidra` inside a run are not tasks', async ($, on) => {
  const files = tree('/h/.muster/runs', { '20261105-1000-live': { A: task('running', 'pid=0\n') } })
  files['/h/.muster/runs/20261105-1000-live/_ghidra/notes.md'] = 'x'
  files['/h/.muster/runs/20261105-1000-live/.pagecache/meta'] = 'session=S1\n'
  await mountWith($, on, files)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /task A/ }))?.text).toMatch(/… task A/)
  expect(await ui.find({ type: 'Text', text: /pagecache|_ghidra/ })).toBeUndefined()
  await ui.unmount()
})

const themeCommand = { ...statsCommand, command: 'muster-theme' } as const

test('every preset covers the same roles and distinguishes work, review and decisions', () => {
  for (const palette of Object.values(themes)) {
    expect(Object.keys(palette).sort()).toEqual(Object.keys(themes.default).sort())
    expect(palette.workers).toHaveLength(8)
    expect(new Set(palette.workers).size).toBe(8)
    const states = [palette.running, palette.queued, palette.needsReview, palette.toDecide]
    expect(new Set(states.map(s => s.color).filter(Boolean)).size).toBe(states.length)
  }
})

test('a session theme recolors the pane, inbox, band and stats together without changing work', async ($, on) => {
  const files = {
    ...inboxTree(), ...autoFiles({ acceptance_done: 1, acceptance_total: 1 }),
    ...tree(R, { live: {
      build: { ...task('running', `pid=0\ngoal_id=${autoId}\n`), title: 'Building' },
      review: { ...task('done', 'changes=1 file\n'), title: 'Check me' },
      fix: task('done', 'changes=1 file\n'),
      next: task('queued'),
      broken: task('failed', 'last_error=Build broke\n'),
    } }),
    [`${R}/live/fix/review.md`]: 'Verdict: Needs fixes\n',
    [`${R}/live/fix/decision.md`]: 'Question: Which suite?\nOptions:\n- All\nDecided: All\n',
    [`${R}/live/fix/usage`]: '{"input":20,"output":5,"cached":18,"usd":1,"billing":"metered"}',
    [`${R}/live/review/usage`]: '{"input":20,"output":5,"cached":18,"usd":2,"billing":"subscription"}',
  }
  const prompts = capturePrompts(on)
  await mountAuto($, on, files, {
    config: '{ // session default\n "theme": "light" }',
    run: argv => processReport(argv.includes('stats') ? JSON.stringify(statsView) : ''),
  })
  await $.command.run(statsCommand)
  const pane = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await pane.press({ key: 'expand-all' })
  const band = await $.ui.mount(autoBand)
  const stats = await $.ui.mount(statsPane)
  const picker = async () => (await pane.find({ type: 'Button', key: 'theme' }))?.text
  const check = async (theme: keyof typeof themes) => {
    const palette = themes[theme]
    const { running, toDecide, auto, statsAccent } = palette
    expect(await picker()).toBe(`Theme ${themeLabel(theme)} ▾`)
    const color = async (text: RegExp) => (await pane.find({ type: 'Text', text }))?.props.color
    expect(await color(/▾ Running ·/)).toBe(running.color)
    expect(await color(/… Building/)).toBe(running.color)
    expect(await color(/▾ Queued ·/)).toBe(palette.queued.color)
    expect(await color(/▾ Failed ·/)).toBe(palette.failed.color)
    expect(await color(/▾ Needs fixes ·/)).toBe(palette.needsFixes.color)
    expect(await color(/◇ Check me/)).toBe(palette.needsReview.color)
    expect(await color(/⚖️ To decide/)).toBe(toDecide.color)
    expect(await color(/Which name should/)).toBe(toDecide.color)
    expect(await color(/^✓ All$/)).toBe(palette.decided.color)
    expect(await color(/^\$1\.00$/)).toBe(palette.metered.color)
    expect(await color(/^≈\$2\.00$/)).toBe(palette.subscription.color)
    expect(await color(/^Acceptance 1\/1/)).toBe(palette.positive.color)
    const pursuing = await pane.find({ type: 'Text', text: /^Pursuing$/ })
    expect(pursuing?.props.color).toBe(auto.color)
    expect(pursuing?.props.bold).toBe(true)
    expect((await band.find({ type: 'Text', text: /^◐ Building$/ }))?.props.color).toBe(running.color)
    expect((await band.find({ type: 'Text', text: /^⚖️ 1 to decide$/ }))?.props.color).toBe(toDecide.color)
    expect((await band.find({ type: 'Text', text: /^∞ auto$/ }))?.props.color).toBe(auto.color)
    expect((await stats.find({ type: 'Text', text: /^All time$/ }))?.props.color).toBe(statsAccent.color)
    const worker = await color(/^w1$/)
    expect(worker).toBeDefined()
    expect((await band.find({ type: 'Text', text: /^w1$/ }))?.props.color).toBe(worker)
  }
  await check('light')
  await pane.press({ key: 'theme' })
  await pane.press({ key: 'theme:dark' })
  expect((await pane.find({ text: /^Pursuing$/ }))?.props.color).toBe(themes.dark.auto.color)
  expect((await band.find({ text: /^∞ auto$/ }))?.props.color).toBe(themes.dark.auto.color)
  expect((await stats.find({ type: 'Text', text: /^All time$/ }))?.props.color).toBe(themes.dark.statsAccent.color)
  await pane.press({ key: 'cancel-theme' })
  await check('light')
  await pane.press({ key: 'theme' })
  await pane.press({ key: 'theme:dark' })
  await pane.press({ key: 'apply-theme' })
  await check('dark')
  expect((await $.command.run({ ...themeCommand, args: 'constructor' })).text).toMatch(/Usage/)
  expect(await picker()).toBe('Theme Dark ▾')
  await $.command.run({ ...themeCommand, args: 'default' })
  await check('default')
  expect(prompts).toEqual([])
  await stats.unmount()
  await band.unmount()
  await pane.unmount()
})

test('Auto waits and frozen end states keep their meaning in every preset', async ($, on) => {
  const files = autoFiles({ last_cycle_kind: 'verified_wait' })
  const clock = await mountAuto($, on, files)
  const pane = await $.ui.mount({ ...PANE, surface: 'terminal' })
  for (const theme of ['light', 'dark', 'default'] as const) {
    await $.command.run({ ...themeCommand, args: theme })
    expect((await pane.find({ text: /^Waiting$/ }))?.props.color).toBe(themes[theme].waiting.color)
  }
  Object.assign(files, autoFiles({ status: 'blocked', ended_at: autoStart + 188 }))
  await clock.advance(5000)
  for (const theme of ['light', 'dark', 'default'] as const) {
    await $.command.run({ ...themeCommand, args: theme })
    expect((await pane.find({ text: /^Needs you$/ }))?.props.color).toBe(themes[theme].critical.color)
    expect((await pane.find({ text: /^⏱ 3m08s$/ }))?.props.color).toBe(themes[theme].inactive.color)
  }
  await pane.unmount()
})

test('an invalid configured theme falls back and the empty pane still offers a picker', async ($, on) => {
  const opened: string[] = []
  await mountWith($, on, {}, { config: '{"theme":"__proto__"}', opened })
  expect((await $.command.run(themeCommand)).text).toContain('Muster theme: default')
  expect(opened).toContain('muster')
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ text: /Choose a theme/ })).toBeDefined()
  await pane.press({ key: 'theme:light' })
  expect((await pane.find({ type: 'Text', text: /^… Running$/ }))?.props.color).toBe('permission')
  await pane.press({ key: 'apply-theme' })
  expect(await pane.find({ text: /Theme Light/ })).toBeDefined()
  await pane.unmount()
})

test('chooser arrows wrap through custom entries and only Enter commits the preview', () => {
  const names = ['default', 'light', 'dark', 'ocean']
  const initial = { applied: 'default', preview: 'default' }
  const last = themeKey(initial, { key: 'up' }, names)!
  expect(last).toEqual({ applied: 'default', preview: 'ocean' })
  expect(themeKey(last, { key: 'down' }, names)).toEqual(initial)
  expect(themeKey(last, { key: 'escape' }, names)).toEqual({ applied: 'default', preview: null })
  expect(themeKey(last, { key: 'return' }, names, 'theme:ocean')).toEqual({ applied: 'ocean', preview: null })
  for (const focus of [undefined, 'cancel-theme', 'apply-theme', 'inbox']) {
    expect(themeKey(last, { key: 'return' }, names, focus)).toBeUndefined()
  }
  expect(themeKey(last, { key: 'down', ctrl: true }, names)).toBeUndefined()
  expect(themeKey({ applied: 'default', preview: null }, { key: 'return' }, names)).toBeUndefined()
})

test('custom definitions inherit independently and cannot replace presets or inject raw styles', () => {
  const valid = { extends: 'dark', tokens: { running: 'ide', muted: 'text' } }
  const catalog = themeCatalog({
    ocean: valid, dark: valid, constructor: valid, 'bad id': valid, stale: { extends: 'ocean', tokens: { running: 'ide' } },
    alias: { tokens: { running: 'warning' } }, malformed: { tokens: { done: '#ff0000' } },
    typo: { tokens: { unknownRole: 'success' } }, empty: {}, broken: { workers: ['ide'] },
    partial: { tokens: { running: 'ide' }, bad: true }, forged: { tokens: { done: 'blue\x1b[0m' } },
    custom: { workers: [...themes.default.workers].reverse() },
  })
  expect([...catalog.keys()]).toEqual(['default', 'light', 'dark', 'ocean', 'custom'])
  expect(catalog.get('ocean')).toEqual({ ...themes.dark, running: { color: 'ide' }, muted: { color: 'text' } })
  expect(catalog.get('dark')?.running.color).toBe('suggestion')
  expect(catalog.get('custom')?.workers).toEqual([...themes.default.workers].reverse())
})

test('bare muster-theme opens the radio menu and previews a configured theme even before any work', async ($, on) => {
  const config = JSON.stringify({
    theme: 'ocean',
    themes: { ocean: { extends: 'dark', tokens: { running: 'ide', toDecide: 'permission' } }, bad: { tokens: null } },
  })
  await mountWith($, on, {}, { config })
  const pane = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await $.command.run(themeCommand)).text).toContain('Muster theme: ocean')
  const choices = async () => (await pane.findAll({ type: 'Button' })).map(b => b.text.trim()).filter(t => /[●○]/.test(t))
  expect(await choices()).toEqual(['○ Default', '○ Light', '○ Dark', '› ● ocean'])
  const running = async () => (await pane.find({ type: 'Text', text: /^… Running$/ }))?.props.color
  expect(await running()).toBe('ide')
  await pane.press({ key: 'theme:default' })
  expect(await choices()).toEqual(['› ○ Default', '○ Light', '○ Dark', '● ocean'])
  expect(await running()).toBe('suggestion')
  await pane.press({ key: 'cancel-theme' })
  expect(await pane.find({ text: /Theme ocean/ })).toBeDefined()
  await $.command.run({ ...themeCommand, args: 'light' })
  expect((await $.command.run({ ...themeCommand, args: 'bad' })).text).toMatch(/Usage: .*ocean$/)
  await $.command.run(themeCommand)
  await pane.press({ key: 'theme:ocean' })
  await pane.press({ key: 'apply-theme' })
  expect(await pane.find({ text: /Theme ocean/ })).toBeDefined()
  expect(await pane.find({ text: /Choose a theme/ })).toBeUndefined()
  await $.command.run({ ...themeCommand, args: 'default' })
  await $.command.run({ ...themeCommand, args: 'ocean' })
  expect(await pane.find({ text: /Theme ocean/ })).toBeDefined()
  await pane.unmount()
})
