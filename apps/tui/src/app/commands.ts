/**
 * Slash commands. The list comes from the backend (`commands.list`, the shared registry); the few
 * that draw something only a terminal can (help panel, pickers, theme, quit) are handled here, by
 * name, in one table. Every other line goes to `commands.run` and its output is shown as a note.
 */

import { newRequestId, RpcError, type ProviderEntry, type SessionId } from '@hermes/wire'
import { resolveResume } from '../wire/session-stream'
import { busy } from '../model/turn'
import { helpSections } from '../view/help'
import type { SwitcherRow } from '../view/overlays'
import { skinned } from '../view/skin'
import { DARK, LIGHT } from '../view/theme'
import type { App } from './app'
import { errorMessage } from '../errors'

type Handler = (app: App, args: string) => Promise<void> | void

function say(app: App, text: string): void {
  app.transcript.note('system', text)
}

async function setConfig(app: App, key: string, value: string): Promise<boolean> {
  try {
    await app.backend.client.call('config.set', { changes: { [key]: value } })
    return true
  } catch (error) {
    say(app, `error: ${errorMessage(error)}`)
    return false
  }
}

/** main's reasoning ladder for step 3, then its two non-levels. */
const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra']

/**
 * The model picker (main's three steps): a provider, one of its models, a reasoning effort; then
 * `/model <id> --provider <p> [--reasoning <level>] --session|--global`. ^g toggles the scope, Esc
 * steps back, q closes.
 */
async function modelPicker(app: App, scope: 'session' | 'global' = 'session', at?: string): Promise<void> {
  const currentChat = app.owner()
  const catalog = await app.backend.client.call('models.list')
  if (!currentChat()) return
  const current = catalog.current
  const providers = catalog.providers
  const rows = providers.map(
    p =>
      `${current?.provider === p.id ? '*' : p.configured ? '●' : '○'} ${p.name} · ${p.configured ? `${p.models.length} model${p.models.length === 1 ? '' : 's'}` : '(no key)'}`,
  )
  const selected = Math.max(
    0,
    providers.findIndex(p => p.id === (at ?? current?.provider)),
  )
  app.picker = {
    kind: 'model',
    title: 'Select provider (step 1/3)',
    subtitle: [
      'Full model IDs on the next step · Enter to continue',
      `Current: ${current?.model ?? '(none)'}`,
      'type to filter · ↑/↓ select',
      '',
    ],
    rows,
    values: [],
    actions: providers.map(p => () => modelStep(app, p, app.picker?.scope ?? scope)),
    hint: '↑/↓ select · Enter choose · ^d disconnect · Esc clear/back · q close',
    selected,
    slots: true,
    scope,
  }
}

function modelStep(app: App, provider: ProviderEntry, scope: 'session' | 'global'): void {
  const models = provider.models
  app.picker = {
    kind: 'model',
    title: 'Select model (step 2/3)',
    subtitle: [`${provider.name} · Esc back`, 'type to filter · ↑/↓ select', ''],
    rows: models.map(m => m.id),
    values: [],
    actions: models.map(m => () => effortStep(app, provider, m.id, app.picker?.scope ?? scope)),
    back: () => modelPicker(app, app.picker?.scope ?? scope, provider.id),
    hint: '↑/↓ select · Enter next · Esc clear/back · q close',
    selected: 0,
    slots: true,
    scope,
  }
}

function effortStep(app: App, provider: ProviderEntry, model: string, scope: 'session' | 'global'): void {
  const choices = [...EFFORTS, 'none (disable reasoning)', 'Keep current effort']
  const run = (effort: string | null) => async (): Promise<void> => {
    const chosen = app.picker?.scope ?? scope
    app.picker = null
    const reasoning = effort === null ? '' : ` --reasoning ${effort}`
    await switchModel(app, `${model} --provider ${provider.id}${reasoning} --${chosen}`)
  }
  app.picker = {
    kind: 'model',
    title: 'Reasoning effort (step 3/3)',
    subtitle: [`${model} · applies with the switch (same scope) · Esc back`],
    rows: choices,
    values: [],
    actions: [...EFFORTS.map(effort => run(effort)), run('none'), run(null)],
    back: () => modelStep(app, provider, app.picker?.scope ?? scope),
    hint: '↑/↓ select · Enter switch · Esc back · q close',
    selected: 0,
    scope,
  }
}

async function switchModel(app: App, args: string): Promise<void> {
  const owner = app.modelOwner()
  const plan = await app.route.command(owner, args)
  if (!owner.current()) return
  if (plan) await modelPicker(app, plan.persist ? 'global' : 'session', plan.step.provider ?? undefined)
  else app.facts.model = app.route.active?.model ?? null
}

async function sessionPicker(app: App, selected = 1): Promise<void> {
  const currentChat = app.owner()
  const page = await app.backend.client.call('sessions.list', { limit: 50 })
  if (!currentChat()) return
  const now = Date.now() / 1000
  const age = (at: number): string => {
    if (at <= 0) return ''
    const days = Math.floor((now - at) / 86400)
    return days <= 0 ? 'today' : days === 1 ? 'yesterday' : `${days}d ago`
  }
  // Live: the session this UI shows (main also counts its daemon's other sessions; there is none).
  const live: SwitcherRow = {
    kind: 'live',
    number: ' 1.',
    id: 'current',
    status: busy(app.turn) ? '▶ working' : '✓ idle',
    model: app.facts.model ?? '',
    title: app.facts.title ?? '(untitled)',
  }
  const stored = page.sessions.filter(s => s.id !== app.session)
  const rows: SwitcherRow[] = [
    {
      kind: 'new',
      number: ' +',
      id: 'new',
      status: '✎ draft',
      model: 'current/default',
      title: 'Start a new live session',
    },
    live,
    // A stored row's columns are its start, its message count and its title (main's history rows).
    ...stored.map((s, i) => ({
      kind: 'stored' as const,
      number: ` ${i + 2}.`,
      id: s.id,
      status: age(s.started_at),
      model: `${s.message_count} msgs`,
      title: s.title || s.preview || '(untitled)',
    })),
  ]
  app.picker = {
    kind: 'sessions',
    title: 'Sessions',
    subtitle: [],
    rows: rows.map(r => r.title),
    values: [],
    actions: [
      () => {
        app.picker = null
        return runSlash(app, '/new', { echo: false })
      },
      () => {
        app.picker = null
      },
      ...stored.map(s => () => {
        app.picker = null
        return app.switchTo(s.id)
      }),
    ],
    hint: '',
    selected: Math.min(selected, rows.length - 1),
    switcher: { counts: `1 live · ${stored.length} resumable`, rows, armed: null },
  }
}

/**
 * The switcher's second `d` on a stored row: the session is deleted and the list read again, the
 * cursor kept where it was or on the last row (main's two-press history delete).
 */
export async function deleteStored(app: App, id: SessionId): Promise<void> {
  const at = app.picker?.selected ?? 1
  try {
    await app.backend.client.call('sessions.delete', { session: id })
  } catch (error) {
    say(app, `error: ${error instanceof RpcError ? error.message : String(error)}`)
  }
  if (app.picker?.kind === 'sessions') await sessionPicker(app, at)
}

async function skillsHub(app: App): Promise<void> {
  const { skills } = await app.backend.client.call('skills.list')
  const categories = new Map<string, number>()
  for (const skill of skills) {
    if (skill.available) categories.set(skill.category, (categories.get(skill.category) ?? 0) + 1)
  }
  const names = [...categories.keys()].toSorted()
  app.picker = {
    kind: 'skills',
    title: 'Skills Hub',
    subtitle: ['select a category'],
    rows: names.map(name => `${name} · ${categories.get(name)} skills`),
    values: names.map(name => `/skills category ${name}`),
    hint: '↑/↓ select · Enter open · 1-9,0 quick · Esc/q cancel',
    selected: 0,
  }
}

/** A category's skills; Enter inspects one, Esc goes back to the hub. */
async function skillList(app: App, category: string, selected: number): Promise<void> {
  const { skills } = await app.backend.client.call('skills.list')
  const names = skills.filter(s => s.category === category && s.available).map(s => s.name)
  app.picker = {
    kind: 'skill-list',
    title: category,
    subtitle: [`${names.length} skill(s)`],
    rows: names,
    values: [],
    actions: names.map((name, i) => () => inspectSkill(app, category, name, i)),
    back: () => skillsHub(app),
    hint: '↑/↓ select · Enter open · 1-9,0 quick · Esc back · q close',
    selected,
  }
}

/**
 * main's inspect view: the skill's name and category, then what the skills hub knows about it
 * (main asks the remote hub; this build has none to ask, as main offline shows nothing more).
 */
function inspectSkill(app: App, category: string, name: string, at: number): void {
  const back = (): Promise<void> => skillList(app, category, at)
  app.picker = {
    kind: 'skill-list',
    title: name,
    subtitle: [category],
    rows: [],
    values: [],
    actions: [],
    back,
    hint: 'i reinspect · x reinstall · Enter/Esc back · q close',
    selected: 0,
  }
}

const LOCAL: Readonly<Record<string, Handler>> = {
  help: app => {
    app.transcript.note('panel', app.theme.helpHeader, helpSections(app.commands))
  },
  quit: app => app.quit(),
  exit: app => app.quit(),
  new: app => app.startOver(true),
  clear: app => app.startOver(false),
  redraw: () => undefined,
  theme: async (app, args) => {
    const value = args.trim().toLowerCase()
    if (value === '') {
      const config = await app.backend.client.call('config.get', { keys: ['display.tui_theme'] })
      const current = config.values['display.tui_theme']
      say(app, `theme: ${typeof current === 'string' && current !== '' ? current : 'auto'}`)
      return
    }
    if (!['auto', 'light', 'dark'].includes(value)) {
      say(app, 'usage: /theme [auto|light|dark]')
      return
    }
    if (!(await setConfig(app, 'display.tui_theme', value))) return
    app.theme = skinned(value === 'light' ? LIGHT : DARK, app.theme.skin)
    say(app, `theme → ${value}`)
  },
  skin: async (app, args) => {
    const value = args.trim()
    if (value === '') {
      const config = await app.backend.client.call('config.get', { keys: ['display.skin'] })
      const current = config.values['display.skin']
      say(app, `skin: ${typeof current === 'string' && current !== '' ? current : 'default'}`)
      return
    }
    if (!(await setConfig(app, 'display.skin', value))) return
    // Every surface repaints in the new skin; an unknown name paints the default look, as main's.
    app.theme = skinned(app.theme.name === 'light' ? LIGHT : DARK, value)
    say(app, `skin → ${value}`)
  },
  model: async (app, args) => {
    if (args.trim() === '') {
      await modelPicker(app)
      return
    }
    await switchModel(app, args)
  },
  resume: async (app, args) => {
    const target = args.trim()
    if (target === '') {
      await sessionPicker(app)
      return
    }
    await app.switchTo(resolveResume(app.backend.client, target))
  },
  skills: async (app, args) => {
    const rest = args.trim()
    if (rest === '') {
      await skillsHub(app)
      return
    }
    const category = /^category (.+)$/.exec(rest)?.[1]
    if (category !== undefined) {
      await skillList(app, category, 0)
      return
    }
    await serverCommand(app, `/skills ${rest}`)
  },
}

async function serverCommand(app: App, line: string): Promise<void> {
  const currentChat = app.owner()
  try {
    const result = await app.backend.client.call('commands.run', {
      request: newRequestId(),
      line,
      session: app.session,
    })
    if (!currentChat()) return
    if (/^\/autoprune(?:\s|$)/i.test(line)) app.checkDisk()
    if (result.output.trim() !== '') say(app, result.output.trimEnd())
    if (result.session !== null && result.session !== app.session) await app.switchTo(result.session)
  } catch (error) {
    if (!currentChat()) return
    say(app, `error: ${error instanceof RpcError ? error.message : String(error)}`)
  }
}

/** Run a slash line: echo it, then the local handler or the backend's. */
/** A command this UI runs itself, by name (Enter runs a fully typed one as typed). */
export function isLocalCommand(name: string): boolean {
  return Object.hasOwn(LOCAL, name.toLowerCase().replaceAll('_', '-'))
}

export async function runSlash(app: App, line: string, options: { echo?: boolean } = {}): Promise<void> {
  if (options.echo !== false) app.transcript.note('slash', line)
  const [word = '', ...rest] = line.slice(1).split(' ')
  const name = word.toLowerCase().replaceAll('_', '-')
  const command = app.commands.find(c => c.name === name || c.aliases.includes(name))
  const handler = LOCAL[name] ?? (command === undefined ? undefined : LOCAL[command.name])
  try {
    if (handler !== undefined) await handler(app, rest.join(' '))
    else await serverCommand(app, line)
  } catch (error) {
    say(app, `error: ${errorMessage(error)}`)
  }
  app.render()
}
