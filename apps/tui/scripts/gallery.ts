// The views of the product's values in every state, as screens: background processes, the
// delegation tree, the session switcher, tool-call states and failed turns. Synthetic values shaped
// as product.md §Catalogue declares them; the composer and status line are the live UI's own.
// bun --no-install apps/tui/scripts/gallery.ts OUT_DIR
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseId, type ConversationHit, type Session, type Usage } from '@hermes/wire'
import { parseRecording, render, toAnsi, toText } from '../src/headless/frames'
import type { Line, Span, Style } from '../src/text/styled'
import { DAY, NIGHT } from '../src/views/palette'
import { treeRows } from '../src/views/delegation'
import { processPanelRow, processRows } from '../src/views/process'
import type { Look, Screen } from '../src/views/screen'
import { toolLine, turnErrorRows } from '../src/views/states'
import { switcher } from '../src/views/switcher'
import type { Theme } from '../src/view/theme'
import type { Delegation, Process, ProcessState } from '@hermes/wire'

const out = process.argv[2] ?? 'gallery'
mkdirSync(out, { recursive: true })
const rec = parseRecording(readFileSync(join(import.meta.dir, '../tests/fixtures/demo-session.json'), 'utf8'))
const settled = { ...rec, events: [] }
const NOW = rec.now
const sp = (text: string, style: Style = {}): Span => ({ text, style })

/** The live UI's bottom rows (composer and status line) under `body`, padded to fill the screen. */
function compose(body: readonly Line[], cols: number, rows: number, look: Look, panel = false): Screen {
  const base = render(settled, { cols, rows, look })
  const bottom = base.rows.slice(rows - 2)
  const room = rows - bottom.length
  const fill: Line[] = Array.from({ length: Math.max(0, room - body.length) }, () => [])
  const top =
    body.length >= room
      ? panel
        ? body.slice(0, room)
        : body.slice(body.length - room)
      : panel
        ? [...body, ...fill]
        : [...fill, ...body]
  return { rows: [...top, ...bottom], cursor: null, body: { top: 0, height: room } }
}

function write(name: string, s: Screen, cols: number, rows: number): void {
  writeFileSync(join(out, `${name}.txt`), toText(s, cols, rows))
  writeFileSync(join(out, `${name}.ans`), toAnsi(s, cols, rows))
}

function user(text: string, t: Theme): Line {
  return [sp('❯ ', { fg: t.prompt, bold: true }), sp(text, { fg: t.label })]
}
function said(text: string, t: Theme): Line {
  return [sp('  '), sp(text, { fg: t.text })]
}

function sid(value: string) {
  const id = parseId('SessionId', value)
  if (!id) throw new Error(value)
  return id
}

const output = (tail: string, seen = tail.length, truncated = false): Process['output'] => ({
  receipt: null,
  seen,
  kept: tail.length,
  read: false,
  tail,
  tail_cut: 0,
  truncated,
})

function proc(
  id: string,
  command: string,
  state: ProcessState,
  started: number,
  tail: string,
  backend: Process['backend'] = 'local',
): Process {
  const key = parseId('ProcId', id)
  if (!key) throw new Error(id)
  return {
    id: key,
    command,
    cwd: '~/src/hermes-agent',
    backend,
    started_by: { via: 'terminal', session: 'local-parent', turn: 1 },
    watch: { patterns: [], hits: 0, off: null },
    heartbeat_s: 0,
    notify: false,
    persist: false,
    pty: false,
    state,
    started_at: started,
    output: output(tail, tail.length * 40, tail.length > 200),
  }
}

const PROCS: Process[] = [
  proc(
    'proc_3fa9c2e1b7d0',
    'npm run dev -- --port 5173',
    { kind: 'running', since: NOW - 754 },
    NOW - 754,
    '  VITE v7.2.1  ready in 412 ms\n  ➜  Local:   http://localhost:5173/\n  ➜  Network: use --host to expose\n12:41:07 [vite] hmr update /src/App.tsx\n12:44:52 [vite] hmr update /src/views/Sessions.tsx',
  ),
  proc(
    'proc_8e21d04c9a55',
    'pytest tests/integration -x -q -k "store or catalog"',
    { kind: 'running', since: NOW - 38 },
    NOW - 38,
    '........................................................ [ 61%]\n.................................',
    'docker',
  ),
  proc('proc_51b7e3aa0c12', 'uv sync --all-extras', { kind: 'running', since: NOW - 1 }, NOW - 1, ''),
  proc(
    'proc_0d9e44f1a7b3',
    'ruff check src && ty check src',
    { kind: 'exited', code: 0, at: NOW - 300 },
    NOW - 312,
    'All checks passed!\nAll checks passed!',
  ),
  proc(
    'proc_c4a1f9e2d8b6',
    'cargo build --release',
    { kind: 'exited', code: 101, at: NOW - 610 },
    NOW - 702,
    'error[E0425]: cannot find value `frame` in this scope\n  --> src/render.rs:88:17\n   |\n88 |         paint(&frame, cols);\n   |                ^^^^^ not found in this scope\nerror: could not compile `termdraw` (bin "termdraw") due to 1 previous error',
  ),
  proc(
    'proc_7b3c0e5f1d24',
    'python -m http.server 8000',
    { kind: 'signalled', signal: 15, code: -15, at: NOW - 900, stopped_by: 'user' },
    NOW - 3600,
    'Serving HTTP on :: port 8000 (http://[::]:8000/) ...',
  ),
  proc(
    'proc_e6f2a8d13c90',
    'tail -f /var/log/syslog',
    { kind: 'signalled', signal: 9, code: -9, at: NOW - 1200, stopped_by: null },
    NOW - 5400,
    'Dec 11 12:20:01 host CRON[2211]: (root) CMD (run-parts /etc/cron.hourly)',
  ),
  proc(
    'proc_2c8d7f0b4e61',
    'npx playwright test --project=chromium',
    { kind: 'exited', code: 124, at: NOW - 1500 },
    NOW - 2100,
    '  ✓ 14 [chromium] › sessions.spec.ts:41 › switcher opens (1.2s)\n  ✘ 15 [chromium] › sessions.spec.ts:58 › search finds a word (30.0s)\n    Test timeout of 30000ms exceeded.',
  ),
  proc(
    'proc_9a0b1c2d3e4f',
    'modal run train.py --epochs 3',
    { kind: 'lost', cause: 'backend_gone', at: NOW - 2400 },
    NOW - 4000,
    'epoch 2/3  loss 0.412',
    'modal',
  ),
  proc('proc_4d5e6f708192', 'make docs', { kind: 'exited', code: 127, at: NOW - 3000 }, NOW - 3000, ''),
]

function at(i: number): Process {
  const p = PROCS[i]
  if (p === undefined) throw new Error(`no process ${i}`)
  return p
}

function processScreens(look: Look, suffix: string): void {
  const t = look.theme
  const cols = 100
  const body: Line[] = [
    user(
      'start the dev server and the integration tests in the background, then build the release binary',
      t,
    ),
    [],
    said('Started both in the background; the release build failed on a missing binding.', t),
    toolLine(
      'terminal',
      '$ npm run dev -- --port 5173',
      { kind: 'succeeded', duration_s: 0.4 },
      NOW,
      t,
      cols - 1,
    ),
    ...processRows(at(0), NOW, t, cols - 1, true),
    toolLine(
      'terminal',
      '$ pytest tests/integration -x -q -k "store or catalog"',
      { kind: 'succeeded', duration_s: 0.3 },
      NOW,
      t,
      cols - 1,
    ),
    ...processRows(at(1), NOW, t, cols - 1, true),
    toolLine('terminal', '$ cargo build --release', { kind: 'succeeded', duration_s: 0.2 }, NOW, t, cols - 1),
    ...processRows(at(4), NOW, t, cols - 1, true),
    [],
    [sp('  every state, as each row reads:', { fg: t.muted, italic: true })],
    ...PROCS.slice(2).flatMap(p => processRows(p, NOW, t, cols - 1).slice(0, 1)),
    [],
  ]
  write(`09-processes-inline${suffix}`, compose(body, cols, 34, look), cols, 34)
  // The panel itself is a Solid view now (ui/work-panel.tsx, captured live with termctrl); its rows are these.
  const panel = PROCS.map((p, i) => processPanelRow(p, i === 4, NOW, t, cols - 1, false))
  write(`10a-processes-panel${suffix}`, compose(panel, cols, 34, look, true), cols, 34)
}

const u = (input: number, written: number): Usage => ({
  input_tokens: input,
  output_tokens: written,
  cache_read_tokens: 0,
  reasoning_tokens: 0,
  api_calls: 1,
  cost_usd: null,
  context_tokens: 0,
  model_seconds: 0,
})

const TOP: Delegation = {
  id: 'dlg_1',
  parent: sid('local-parent'),
  started_at: NOW - 102,
  mode: 'sync',
  call: null,
  children: [
    {
      index: 0,
      subagent: 'sa-0',
      goal: 'Survey every place that lists or searches sessions',
      session: sid('s-a'),
      model: 'sonnet-4.5',
      state: {
        kind: 'succeeded',
        at: NOW - 25,
        duration_s: 77,
        summary: 'nine implementations; the four that disagree on lineage are listed',
      },
    },
    {
      index: 1,
      subagent: 'sa-1',
      goal: 'Benchmark the query on the largest home (1,955 sessions)',
      session: sid('s-b'),
      model: 'haiku-4.5',
      state: {
        kind: 'running',
        activity: 'terminal',
        tools: 3,
        since: NOW - 83,
      },
    },
    {
      index: 2,
      subagent: 'sa-2',
      goal: 'Port the REST endpoint to the new query',
      session: sid('s-c'),
      model: 'sonnet-4.5',
      state: {
        kind: 'failed',
        at: NOW - 25,
        duration_s: 77,
        error: "ImportError: cannot import name 'lineage_root_id' from hermes.store.session_rows",
      },
    },
    {
      index: 3,
      subagent: 'sa-3',
      goal: 'Write the property tests for cursor stability',
      session: null,
      model: 'sonnet-4.5',
      state: { kind: 'queued' },
    },
  ],
}
const SUB: Delegation = {
  id: 'dlg_2',
  parent: sid('s-b'),
  started_at: NOW - 102,
  mode: 'sync',
  call: null,
  children: [
    {
      index: 0,
      subagent: 'sa-0',
      goal: 'Generate a synthetic home of the same shape',
      session: sid('s-b0'),
      model: 'haiku-4.5',
      state: {
        kind: 'succeeded',
        at: NOW - 25,
        duration_s: 77,
        summary: '1,955 sessions, 41,880 messages written through the store',
      },
    },
    {
      index: 1,
      subagent: 'sa-1',
      goal: 'Time first page, keystroke search, deep page',
      session: sid('s-b1'),
      model: 'haiku-4.5',
      state: { kind: 'running', activity: null, tools: 0, since: NOW - 12 },
    },
  ],
}
const SUBSUB: Delegation = {
  id: 'dlg_3',
  parent: sid('s-b1'),
  started_at: NOW - 102,
  mode: 'background',
  call: null,
  children: [
    {
      index: 0,
      subagent: 'sa-0',
      goal: 'Run the same timings against main',
      session: sid('s-b1a'),
      model: 'haiku-4.5',
      state: { kind: 'interrupted', at: NOW - 20, duration_s: 5, summary: null },
    },
  ],
}
const subOf = (s: string): Delegation[] => (s === 's-b' ? [SUB] : s === 's-b1' ? [SUBSUB] : [])

function delegationScreens(look: Look, suffix: string): void {
  const t = look.theme
  const cols = 110
  const head: Line[] = [
    user('find every place that lists sessions, benchmark the new query, and port the REST endpoint', t),
    [],
    said('I split this into four agents; one is still benchmarking.', t),
    toolLine(
      'delegate_task',
      '4 goals',
      { kind: 'running', progress: null, since: NOW - 95 },
      NOW,
      t,
      cols - 1,
    ),
  ]
  const tree = treeRows(TOP, { now: NOW, theme: t, width: cols - 1, sub: subOf, perLevel: 6, depth: 3 })
  write(`11a-delegation-tree${suffix}`, compose([...head, ...tree, []], cols, 30, look), cols, 30)
  const folded = treeRows(TOP, {
    now: NOW,
    theme: t,
    width: cols - 1,
    sub: subOf,
    perLevel: 2,
    depth: 1,
  })
  write(`11b-delegation-folded${suffix}`, compose([...head, ...folded, []], cols, 30, look), cols, 30)
}

const DAYS = 86400
function row(
  i: number,
  title: string | null,
  preview: string,
  ago: number,
  msgs: number,
  options: Partial<Session & Pick<ConversationHit, 'live' | 'match'>> = {},
): ConversationHit {
  const id = parseId('SessionId', `r${i}`)
  if (!id) throw new Error('bad gallery session')
  const { live = false, match = null, ...fields } = options
  return {
    live,
    match,
    session: {
      id,
      title,
      source: 'cli',
      model: 'claude-opus-4.5',
      provider: null,
      started_at: NOW - ago - 3600,
      last_active_at: NOW - ago,
      message_count: msgs,
      usage: { ...u(0, 0), cost_usd: msgs * 0.004 },
      pinned: false,
      unread: false,
      project: null,
      parent: null,
      cwd: '/home/me/src/hermes-agent',
      preview,
      archived: false,
      ended: false,
      system_prompt_chars: null,
      title_source: null,
      first_branch_message: null,
      reasoning: null,
      ...fields,
    },
  }
}

const BROWSE: ConversationHit[] = [
  row(1, 'Session list is slow with thousands of sessions', 'the switcher takes 4 s', 120, 13, {
    live: true,
  }),
  row(2, 'Redact connector output before it reaches the log', 'gmail connector logs', 3 * 3600, 212, {
    cwd: '/home/me/src/hermes-portal',
    pinned: true,
  }),
  row(3, null, 'check storage space on the build VM', 5 * 3600, 41, { source: 'telegram', cwd: null }),
  row(4, 'Audit deleted optional skills', 'which skills were removed', DAYS + 7200, 96, {
    cwd: '/home/me/src/hermes-portal',
  }),
  row(5, 'Gmail connector 403 forbidden', '403 from gmail', DAYS + 20000, 388, {
    cwd: '/home/me/src/hermes-portal',
    parent: parseId('SessionId', 'r2'),
  }),
  row(6, 'Nightly digest of open PRs', 'summarize open PRs', 2 * DAYS, 57, { source: 'cron', cwd: null }),
  row(7, '日本語のドキュメントを翻訳 🚀', 'translate the docs', 4 * DAYS, 23, {
    cwd: '/home/me/src/docs',
    source: 'desktop',
  }),
  row(8, 'Why does resume lose the last tool result?', 'resume drops a tool result', 13 * DAYS, 3595, {
    usage: { ...u(0, 0), cost_usd: 41.07 },
  }),
  row(9, 'Move the gateway to the new wire', 'gateway rpc', 40 * DAYS, 1210, {
    source: 'discord',
    cwd: null,
  }),
]

const m = (
  snippet: string,
  word: string,
  role: 'user' | 'assistant' | 'tool' = 'assistant',
): ConversationHit['match'] => {
  const ranges: { start: number; end: number }[] = []
  let from = snippet.toLowerCase().indexOf(word)
  while (from >= 0) {
    ranges.push({ start: from, end: from + word.length })
    from = snippet.toLowerCase().indexOf(word, from + word.length)
  }
  return { kind: 'message', message: null, role, at: NOW, snippet, ranges, hits: 1 }
}
const FOUND: ConversationHit[] = [
  row(2, 'Redact connector output before it reaches the log', 'gmail connector logs', 3 * 3600, 212, {
    cwd: '/home/me/src/hermes-portal',
    match: m(
      'The connector wrote the OAuth token to gateway.log before the redactor ran; the connector now passes through redact() first.',
      'connector',
    ),
  }),
  row(5, 'Gmail connector 403 forbidden', '403 from gmail', DAYS + 20000, 388, {
    cwd: '/home/me/src/hermes-portal',
    match: m(
      '403 Forbidden: the gmail connector asked for a scope the token does not carry (gmail.modify).',
      'connector',
      'tool',
    ),
  }),
  row(10, 'Notion sync drops pages', 'notion sync', 6 * DAYS, 77, {
    match: m(
      'so the notion connector pages by cursor, and the cursor expired after 10 minutes',
      'connector',
      'user',
    ),
  }),
  row(11, 'Plan the MCP connectors', 'mcp', 50 * DAYS, 140, {
    match: m(
      'Each connector is one MCP server; the connectors share nothing but the credential pool.',
      'connector',
    ),
  }),
]

function switcherScreens(look: Look, suffix: string): void {
  const t = look.theme
  const none: readonly string[] = []
  const took: number | null = 2.1
  const base = { now: NOW, theme: t, filters: none, tookMs: took, keys: 'enter open · ctrl+d delete · esc' }
  const s1 = switcher({
    ...base,
    rows: BROWSE,
    more: true,
    query: '',
    selected: 1,
    width: 99,
    height: 32,
    layout: 'list',
    preview: null,
  })
  write(`12a-switcher-browse${suffix}`, compose(s1, 100, 34, look, true), 100, 34)
  const s2 = switcher({
    ...base,
    rows: FOUND,
    more: true,
    query: 'connector',
    selected: 0,
    width: 99,
    height: 32,
    layout: 'list',
    preview: null,
    filters: ['this profile'],
    tookMs: 6.4,
  })
  write(`12b-switcher-search${suffix}`, compose(s2, 100, 34, look, true), 100, 34)
  const preview: readonly (readonly ['user' | 'assistant', string])[] = [
    ['user', 'the gmail connector logs the oauth token at debug level, find where and stop it'],
    [
      'assistant',
      'Found it: `connectors/gmail.py` logged the whole request, headers included, before `redact()` ran.\n\nThe connector now passes every outgoing request through `redact()` first, and a test fails if any log line carries a bearer token.\n\n• 38 connector tests pass\n• gateway.log from a full sync has no token',
    ],
  ]
  const s3 = switcher({
    ...base,
    rows: FOUND,
    more: true,
    query: 'connector',
    selected: 0,
    width: 139,
    height: 36,
    layout: 'split',
    preview,
    filters: ['this profile'],
    tookMs: 6.4,
  })
  write(`12c-switcher-split${suffix}`, compose(s3, 140, 38, look, true), 140, 38)
}

function stateScreens(look: Look, suffix: string): void {
  const t = look.theme
  const cols = 100
  const w = cols - 1
  const body: Line[] = [
    [sp('  a tool call in each of its states', { fg: t.muted, italic: true })],
    toolLine('read_file', 'src/hermes/store/catalog.py:120', { kind: 'pending' }, NOW, t, w),
    toolLine('terminal', '$ rm -rf build/ dist/', { kind: 'awaiting_approval' }, NOW, t, w),
    toolLine(
      'web_search',
      'sqlite keyset pagination with ties',
      { kind: 'running', progress: null, since: NOW - 3 },
      NOW,
      t,
      w,
    ),
    toolLine('search_files', 'lineage_root_id  in src/', { kind: 'succeeded', duration_s: 0.4 }, NOW, t, w),
    toolLine('terminal', '$ pytest tests/store -q', { kind: 'succeeded', duration_s: 14.2 }, NOW, t, w),
    toolLine(
      'patch',
      'src/hermes/store/session_rows.py',
      { kind: 'failed', error: 'the old text was not found in the file', duration_s: 0.1 },
      NOW,
      t,
      w,
    ),
    toolLine('terminal', '$ git push --force origin main', { kind: 'denied', by: 'user' }, NOW, t, w),
    toolLine(
      'browser_navigate',
      'https://docs.python.org/3/library/sqlite3.html',
      { kind: 'interrupted' },
      NOW,
      t,
      w,
    ),
    [],
    [sp('  a turn that failed, by kind', { fg: t.muted, italic: true })],
    ...turnErrorRows(
      {
        kind: 'auth',
        message: '401 Unauthorized: OAuth token has expired',
        provider: 'anthropic',
        retry_after: null,
      },
      t,
      w,
    ),
    [],
    ...turnErrorRows(
      { kind: 'rate_limit', message: '429 Too Many Requests', provider: 'openrouter', retry_after: 12 },
      t,
      w,
    ),
    [],
    ...turnErrorRows(
      {
        kind: 'context_overflow',
        message: 'prompt is too long: 214,019 tokens > 200,000 maximum',
        provider: 'anthropic',
        retry_after: null,
      },
      t,
      w,
    ),
    [],
    ...turnErrorRows(
      {
        kind: 'billing',
        message: 'Insufficient credits. Add more at https://openrouter.ai/credits',
        provider: 'openrouter',
        retry_after: null,
      },
      t,
      w,
    ),
    [],
    ...turnErrorRows(
      { kind: 'other', message: 'connection reset by peer', provider: 'nous', retry_after: null },
      t,
      w,
    ),
    [],
  ]
  write(`13-tool-and-turn-states${suffix}`, compose(body, cols, 30, look), cols, 30)
}

const night: Look = { theme: NIGHT, density: 'comfortable', toolLines: 3, status: 'line' }
const day: Look = { ...night, theme: DAY }
processScreens(night, '')
delegationScreens(night, '')
switcherScreens(night, '')
stateScreens(night, '')
switcherScreens(day, '-day')
