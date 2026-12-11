/**
 * Slash commands. The list comes from the backend (`commands.list`, the shared registry); the few
 * that draw something only a terminal can (help panel, pickers, theme, quit) are handled here, by
 * name, in one table. Every other line goes to `commands.run` and its output is shown as a note.
 */

import { newRequestId, RpcError, type SessionId } from '@hermes/wire'
import { busy } from '../model/turn'
import { helpSections } from '../view/help'
import type { SwitcherRow } from '../view/overlays'
import { skinned } from '../view/skin'
import { DARK, LIGHT } from '../view/theme'
import type { App } from './app'

type Handler = (app: App, args: string) => Promise<void> | void

function say(app: App, text: string): void {
  app.transcript.note('system', text)
}

async function setConfig(app: App, key: string, value: string): Promise<boolean> {
  try {
    await app.backend.client.call('config.set', { changes: { [key]: value } })
    return true
  } catch (error) {
    say(app, `error: ${(error as Error).message}`)
    return false
  }
}

async function modelPicker(app: App): Promise<void> {
  const catalog = await app.backend.client.call('models.list')
  const current = catalog.current
  const rows = catalog.providers.map(
    p =>
      `${current?.provider === p.id ? '*' : p.configured ? '●' : '○'} ${p.name} · ${p.configured ? `${p.models.length} model${p.models.length === 1 ? '' : 's'}` : '(no key)'}`,
  )
  const selected = Math.max(
    0,
    catalog.providers.findIndex(p => p.id === current?.provider),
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
    values: catalog.providers.map(p => `/model ${p.models[0]?.id ?? ''} --provider ${p.id}`),
    hint: '↑/↓ select · Enter choose · ^d disconnect · Esc clear/back · q close',
    selected,
  }
}

async function sessionPicker(app: App): Promise<void> {
  const page = await app.backend.client.call('sessions.list', { limit: 50 })
  const now = Date.now() / 1000
  const age = (at: number): string => {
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
    ...stored.map((s, i) => ({
      kind: 'stored' as const,
      number: ` ${i + 2}.`,
      id: s.id,
      status: age(s.last_active_at),
      model: s.model ?? '',
      title: s.title ?? (s.preview || '(untitled)'),
    })),
  ]
  app.picker = {
    kind: 'sessions',
    title: 'Sessions',
    subtitle: [],
    rows: rows.map(r => r.title),
    values: ['/new', '', ...stored.map(s => `/resume ${s.id}`)],
    hint: '',
    selected: 1,
    switcher: { counts: `1 live · ${stored.length} resumable`, rows },
  }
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

const LOCAL: Readonly<Record<string, Handler>> = {
  help: app => {
    app.transcript.note('panel', app.theme.helpHeader, helpSections(app.commands))
  },
  quit: app => app.quit(),
  exit: app => app.quit(),
  new: app => app.newConversation(),
  clear: app => app.newConversation(),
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
    await serverCommand(app, `/model ${args}`)
  },
  resume: async (app, args) => {
    const target = args.trim()
    if (target === '') {
      await sessionPicker(app)
      return
    }
    await app.switchTo(target)
  },
  skills: async (app, args) => {
    const rest = args.trim()
    if (rest === '') {
      await skillsHub(app)
      return
    }
    const category = /^category (.+)$/.exec(rest)?.[1]
    if (category !== undefined) {
      const { skills } = await app.backend.client.call('skills.list')
      const names = skills.filter(s => s.category === category && s.available).map(s => s.name)
      app.picker = {
        kind: 'skill-list',
        title: category,
        subtitle: [`${names.length} skill(s)`],
        rows: names,
        values: names.map(name => `/skills view ${name}`),
        hint: '↑/↓ select · Enter open · 1-9,0 quick · Esc back · q close',
        selected: 0,
      }
      return
    }
    await serverCommand(app, `/skills ${rest}`)
  },
}

async function serverCommand(app: App, line: string): Promise<void> {
  try {
    const result = await app.backend.client.call('commands.run', {
      request: newRequestId(),
      line,
      session: app.session,
    })
    if (result.output.trim() !== '') say(app, result.output.trimEnd())
    if (result.session !== null && result.session !== app.session)
      await app.switchTo(result.session as SessionId)
  } catch (error) {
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
    say(app, `error: ${(error as Error).message}`)
  }
  app.render()
}
