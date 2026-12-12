import { mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import {
  decode,
  field,
  isJsonArray,
  isJsonObject,
  parseJson,
  type JsonObject,
  type NewSession,
  type SessionId,
} from '@hermes/wire'

export interface Launch {
  readonly hermes: readonly [string, ...string[]]
  readonly home: string
  readonly paneCwd: string
  readonly sessionFile: string
  readonly create: NewSession
  readonly resume: string
  readonly restored: boolean
  readonly worktree: boolean
  readonly query: string
  readonly image: string
  readonly toolProgress: string
  readonly charts: 'auto' | 'manual' | 'off'
  readonly tern: JsonObject
}

function chartPreference(home: string): Launch['charts'] {
  try {
    const settings = parseJson(readFileSync(join(home, 'hermes-tern', 'settings.json'), 'utf8'))
    const charts = field(settings, 'jobCharts')
    if (typeof charts === 'boolean') return charts ? 'auto' : 'off'
  } catch {
    // Without an explicit preference, ask before sending a sample to the chart model.
  }
  return 'manual'
}

export function launch(env: NodeJS.ProcessEnv): Launch {
  const data = parseJson(env['HERMES_TERN_LAUNCH'] ?? '')
  const home = env['HERMES_HOME']
  const command = field(data, 'hermes')
  if (!isJsonObject(data) || !home || !isJsonArray(command) || typeof command[0] !== 'string') {
    throw new Error('Start Hermes from a Tern pane with hermes tern.')
  }
  const option = (name: string) => {
    const value = data[name]
    if (typeof value !== 'string') throw new Error('Invalid launch option ' + name)
    return value
  }
  const args = command.slice(1).map(arg => {
    if (typeof arg !== 'string') throw new Error('Invalid Hermes command')
    return arg
  })
  const tern: Record<string, string> = {}
  for (const name of [
    'TERN_PANE',
    'TERN_PANE_SOCKET',
    'TERN_WINDOW_KEY',
    'TERN_WINDOW_SOCKET',
    'TERN_DAEMON_SOCKET',
  ]) {
    const value = env[name]
    if (value) tern[name] = value
  }
  return {
    hermes: [command[0], ...args],
    home,
    paneCwd: option('pane_cwd'),
    sessionFile: option('session_file'),
    create: decode('NewSession', data['create']),
    resume: option('resume'),
    restored: data['restored'] === true,
    worktree: data['worktree'] === true,
    query: option('query'),
    image: option('image'),
    toolProgress: option('tool_progress'),
    charts: chartPreference(home),
    tern,
  }
}

function paneFile(spec: Launch) {
  const id = spec.tern['TERN_PANE']
  return typeof id === 'string' && /^\d+$/.test(id)
    ? join(spec.home, 'plugin-data/hermes-tern/panes', id + '.json')
    : null
}

export function remember(spec: Launch, session: SessionId) {
  const record = JSON.stringify({
    session_id: session,
    cwd: spec.paneCwd,
    pid: process.pid,
    updated_at: Date.now() / 1000,
  })
  writeFileSync(spec.sessionFile, record, { mode: 0o600 })
  const file = paneFile(spec)
  if (!file) return
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 })
  const tmp = file + '.' + process.pid + '.tmp'
  writeFileSync(tmp, record, { mode: 0o600 })
  renameSync(tmp, file)
}

export function forget(spec: Launch) {
  const file = paneFile(spec)
  if (!file) return
  try {
    if (field(parseJson(readFileSync(file, 'utf8')), 'pid') === process.pid) unlinkSync(file)
  } catch {
    // A pane already cleared or pruned is fine.
  }
}
