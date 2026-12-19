/**
 * The commands this terminal draws itself, as one table: what each is called, what the palette says about it,
 * and what it does through the app's narrow `ClientHost`. Every other slash line goes to `commands.run`, so the
 * registry decides what it means (`/q` is `/queue`, `/compact` is `/compress`, as on `main`).
 */

import { homedir } from 'node:os'
import type { Command, CommandScope, Json, WireClient } from '@hermes/wire'
import { dailyNumber, fortune, type StringKey, type Strings } from '../strings'
import { formatBytes, heapDump, memoryReport } from './diagnostics'
import type { BatteryWatch } from './battery'
import { configure, configureDetected, IDES, setupHint, type Where } from './terminal-setup'
import type { Voice } from './voice'
import type { Wake } from './wake'
import { INDICATOR_STYLES } from './settings'
import type { Theme } from '../view/theme'

export interface ClientHost {
  quit(code: number): void
  openWork(tab: 'processes' | 'agents'): void
  openSessions(): void
  /** `/resume TARGET`: an id, a title or `latest`. */
  resume(target: string): Promise<void>
  openModels(args: string): Promise<void>
  /** A new conversation on this screen, named *title* when its first message stores it. */
  fresh(title: string): Promise<void>
  /** `hermes ARGS` in this terminal, the UI suspended meanwhile (main's setupHandoff): its exit code, or why it
   * could not start. */
  hermes(args: readonly string[]): Promise<{ readonly code: number | null; readonly error?: string }>
  /** The profile read again (after something outside the UI changed it). */
  reread(): Promise<void>
  /** A turn runs in the conversation on screen. */
  busy(): boolean
  /** `approvals.destructive_slash_confirm` (default on) and no `HERMES_TUI_NO_CONFIRM`. */
  confirmsDestructive(): boolean
  /** Ask first (main's confirm card): *then* runs on yes. */
  confirm(ask: { title: string; detail: string; yes: string; no: string; onYes: () => Promise<void> }): void
  strings(): Strings
  /** One config value (`config.get`); undefined when it cannot be read. */
  setting(key: string): Promise<Json | undefined>
  /** Save one config value (`config.set`) and repaint from the saved config; false (said why) when refused. */
  save(key: string, value: string | boolean): Promise<boolean>
  /** The n-th newest reply as text, or null. */
  reply(n: number): string | null
  copy(text: string): boolean
  cycleDetails(level?: 'some' | 'all' | 'none'): void
  attach(path: string): Promise<void>
  /** The backend's last lines on stderr. */
  logs(): readonly string[]
  /** Compact display on, off, or (undefined) flipped; whether it is now on. */
  compact(on?: boolean): boolean
  /** Focus view on, off, or (undefined) as it is; whether it is now on. */
  focus(on?: boolean): boolean
  /** The status line's battery read-out (`display.battery`) and whether it is on. */
  battery(): { readonly watch: BatteryWatch; readonly on: boolean }
  /** Run *line* through the registry (`commands.run`), as if this terminal did not draw it. */
  forward(line: string): Promise<void>
  find(text: string): void
  note(level: 'info' | 'warning' | 'error', text: string): void
  /** The conversation on screen (the daily fortune's seed). */
  sessionId(): string
  /** Voice mode (the record key starts and ends a take while it is on) and the key. */
  voice(): { readonly state: Voice; readonly key: string; readonly stopHint: string; readonly wake: Wake }
  /** `/theme-info`: the palette in use and how its light or dark side was chosen. */
  themeInfo(): {
    readonly mode: 'light' | 'dark'
    readonly env: readonly (readonly [string, string | null])[]
    readonly theme: Theme
  }
  /** Mouse tracking on, off, or (undefined) as it is; whether it is now on. */
  mouse(on?: boolean): boolean
  /** Where `/heapdump` writes and how much it keeps. */
  heapdumps(): { readonly dir: string; readonly maxBytes: number }
  /** The user's home directory (a leading `~/` in a path means it). */
  userHome(): string
}

interface ClientCommand {
  readonly description: string
  readonly args: string
  readonly aliases: readonly string[]
  readonly run: (host: ClientHost, args: string) => void | Promise<void>
  /** In the palette and completion; a retired or not-built name answers when typed but is never offered (main). */
  readonly offered: boolean
  /** A not-built name: the server's command of that name (a skill or plugin called so) runs instead. */
  readonly yields?: boolean
}

const command = (
  description: string,
  run: ClientCommand['run'],
  args = '',
  aliases: readonly string[] = [],
  offered = true,
): ClientCommand => ({ description, run, args, aliases, offered })

/** main's detail words (`hidden|collapsed|expanded`) and this terminal's (`none|some|all`), to a level. */
const DETAILS = new Map<string, 'some' | 'all' | 'none'>([
  ['hidden', 'none'],
  ['none', 'none'],
  ['collapsed', 'some'],
  ['some', 'some'],
  ['expanded', 'all'],
  ['all', 'all'],
])

/** A name main's Ink TUI folded into `/verbose`: it says the new form (ui-tui/src/app/slashOffer.ts TUI_RETIRED). */
function retired(old: string, next: string, aliases: readonly string[] = []): ClientCommand {
  return command(
    `now /${next}`,
    host => host.note('info', host.strings().t('slash.retired', old, next)),
    '',
    aliases,
    false,
  )
}

/** A command main's Ink TUI draws that this version of the terminal does not: one plain sentence, what to use
 * instead, and nothing runs (SPEC-v1 section 6's rule for what is left out; contracts/intended/REASONS.md). */
function notBuilt(name: string, instead: StringKey): ClientCommand {
  const say = (host: ClientHost) =>
    host.note('info', host.strings().t('own.notBuilt', name, host.strings().t(instead)))
  return { ...command('not in this version', say, '', [], false), yields: true }
}

/** `/verbose density [on|off|toggle]` (main's densityCommand). */
function density(host: ClientHost, word: string): void {
  const s = host.strings()
  const on =
    word === 'on' ? true : word === 'off' ? false : word === '' || word === 'toggle' ? undefined : null
  if (on === null) return host.note('info', s.t('slashCmd.core.density.usage'))
  const now = host.compact(on)
  host.note('info', s.t('slashCmd.core.density.state', now ? 'on' : 'off'))
  void host.save('display.tui_compact', now) // main's `/density` keeps it (config.set density)
}

/** The terminal this runs in, as `/terminal-setup` reads it (main reads `process.env` and the platform too). */
const here = (host: ClientHost): Where => ({
  env: process.env,
  platform: process.platform,
  home: host.userHome() || homedir(), // main's os.homedir(): $HOME, else the account's
})

/** main's start-up `ide-setup` hint (lib/terminalParity.ts): an IDE terminal here whose bindings are not written. */
export async function startHints(host: ClientHost): Promise<void> {
  const ide = await setupHint(here(host)).catch(() => null)
  if (ide !== null) host.note('info', host.strings().t('libText.terminalParity.ideSetup', ide))
}

/** `/statusbar indicator [kaomoji|emoji|unicode|ascii]`: the busy indicator, said or saved. */
async function indicator(host: ClientHost, word: string): Promise<void> {
  const s = host.strings()
  const style = word.toLowerCase()
  if (style === '') {
    const current = await host.setting('display.tui_status_indicator')
    return host.note(
      'info',
      s.t('slashCmd.session.indicator.current', typeof current === 'string' ? current : 'kaomoji'),
    )
  }
  if (!INDICATOR_STYLES.some(known => known === style))
    return host.note('info', s.t('slashCmd.session.indicator.usage', INDICATOR_STYLES.join('|')))
  if (await host.save('display.tui_status_indicator', style))
    host.note('info', s.t('slashCmd.session.indicator.switched', style))
}

/** `/statusbar battery [on|off|toggle|status]` (main's display.ts batteryCommand): the read-out first on the
 * status line. (`/battery` and `/indicator` are main's retired names: the registry answers them.) */
async function battery(host: ClientHost, word: string): Promise<void> {
  const s = host.strings()
  const mode = word.toLowerCase()
  const { watch, on } = host.battery()
  const state = on ? 'on' : 'off'
  if (mode === 'status' || mode === 'show') {
    const now = await watch.read()
    if (now === null) return host.note('info', s.t('slashCmd.core.battery.state', state))
    return host.note(
      'info',
      now.available && now.percent !== null
        ? s.t('slashCmd.core.battery.statusLive', state, now.plugged === true ? '⚡' : '🔋', now.percent)
        : s.t('slashCmd.core.battery.statusNoBattery', state),
    )
  }
  const next = mode === '' || mode === 'toggle' ? !on : mode === 'on' ? true : mode === 'off' ? false : null
  if (next === null) return host.note('info', s.t('slashCmd.core.battery.usage'))
  if (await host.save('display.battery', next))
    host.note('info', s.t('slashCmd.core.battery.state', next ? 'on' : 'off'))
}

/** `/verbose focus [on|off|status]` (main's focusCommand): only your prompts and the final answers. */
function focus(host: ClientHost, word: string): void {
  const s = host.strings()
  if (['status', 'show', '?'].includes(word))
    return host.note(
      'info',
      s.t(host.focus() ? 'slashCmd.core.focus.statusOn' : 'slashCmd.core.focus.statusOff'),
    )
  const on =
    word === 'on' ? true : word === 'off' ? false : word === '' || word === 'toggle' ? !host.focus() : null
  if (on === null) return host.note('info', s.t('slashCmd.core.focus.usage'))
  const now = host.focus(on)
  host.note('info', s.t(now ? 'slashCmd.core.focus.enabled' : 'slashCmd.core.focus.disabled'))
  void host.save('display.focus_view', now) // main's `/verbose focus` keeps it (config.set focus)
}

/** `/verbose details [hidden|collapsed|expanded|cycle]` (main's detailsCommand, one level for every section). */
function details(host: ClientHost, word: string): void {
  const level = DETAILS.get(word)
  if (word !== '' && word !== 'cycle' && level === undefined)
    return host.note('info', host.strings().t('slashCmd.core.details.usage'))
  host.cycleDetails(level)
}

/** The exit code that asks the launcher to run `hermes update` (main's main_tui_launch). */
const UPDATE_EXIT = 42

export const CLIENT: Readonly<Record<string, ClientCommand>> = {
  quit: command('Exit Hermes', host => host.quit(0), '', ['exit']),
  new: command('Start a new conversation', (host, title) => startNew(host, 'new', title), '[title]', [
    'reset',
  ]),
  clear: command('Clear the screen and start a new conversation', host => startNew(host, 'clear', '')),
  setup: command('run full setup wizard (launches `hermes setup`)', (host, args) => setup(host, args)),
  // main's Ink /update: say so, then exit 42; the launcher becomes `hermes update` (the server never sees it)
  update: command('update Hermes Agent to the latest version (exits TUI)', host => {
    host.note('info', host.strings().t('slashCmd.core.update.exiting'))
    setTimeout(() => host.quit(UPDATE_EXIT), 100) // the line is drawn before the screen goes, as main
  }),
  ps: command('Background processes and delegated agents', host => host.openWork('processes')),
  agents: command('Delegated agents, every level', host => host.openWork('agents')),
  sessions: command('Browse and search conversations', host => host.openSessions()),
  resume: command(
    'Resume a conversation (no name: the switcher)',
    (host, target) => (target ? host.resume(target) : host.openSessions()),
    '[name]',
  ),
  model: command('Switch model', (host, args) => host.openModels(args), '[name] [--session|--global]'),
  find: command('Find messages in this conversation', (host, text) => host.find(text), '[text]'),
  copy: command(
    'Copy the last reply (or the n-th newest) to the clipboard',
    (host, args) => {
      const n = Number(args.split(/\s+/)[0] || '1')
      const text = host.reply(Number.isInteger(n) && n > 0 ? n : 1)
      const ok = text !== null && host.copy(text)
      host.note(ok ? 'info' : 'warning', ok ? `copied ${text.length} characters` : 'nothing to copy')
    },
    '[n]',
  ),
  image: command(
    'Attach an image file to the next message',
    async (host, path) => {
      if (path === '') return host.note('info', 'usage: /image PATH (or paste or drop an image file)')
      await host.attach(path.replace(/^~(?=\/)/, host.userHome()))
    },
    'PATH',
  ),
  logs: command("What Hermes's backend last said", host => {
    const lines = host.logs()
    host.note('info', lines.length === 0 ? 'the backend has said nothing' : lines.slice(-12).join('\n'))
  }),
  verbose: command(
    'Tool output detail; also density, details and focus [args]',
    (host, args) => {
      const [word = '', ...rest] = args.split(/\s+/)
      const more = rest.join(' ').toLowerCase()
      if (word.toLowerCase() === 'density') return density(host, more)
      if (['details', 'detail'].includes(word.toLowerCase())) return details(host, more)
      if (word.toLowerCase() === 'focus') return focus(host, more)
      return host.forward(`/verbose ${args}`.trimEnd())
    },
    '[off|new|all|verbose] | density|details [args]',
  ),
  density: retired('density', 'verbose density'),
  connectors: notBuilt('connectors', 'own.insteadConnectors'),
  replay: notBuilt('replay', 'own.insteadReplay'),
  'replay-diff': notBuilt('replay-diff', 'own.insteadReplay'),
  'widgets-reload': notBuilt('widgets-reload', 'own.insteadWidgets'),
  details: retired('details', 'verbose details', ['detail']),
  fortune: command(
    'local fortune',
    (host, word) => {
      const s = host.strings()
      const key = word.toLowerCase()
      if (key === '' || key === 'random')
        return host.note('info', fortune(s, Math.floor(Math.random() * 0x7fffffff)))
      if (['daily', 'stable', 'today'].includes(key))
        return host.note('info', fortune(s, dailyNumber(host.sessionId(), new Date().toDateString())))
      host.note('info', s.t('slashCmd.core.fortune.usage'))
    },
    '[random|daily]',
  ),
  'theme-info': command('print live theme diagnostics (background probe, light mode, palette)', host => {
    const s = host.strings()
    const { mode, env, theme: colours } = host.themeInfo()
    const unset = s.t('slashCmd.debug.themeInfo.unset')
    const rows: [string, string][] = [
      ...env.map(([name, value]): [string, string] => [name, value ?? unset]),
      [
        s.t('slashCmd.debug.themeInfo.detectedMode'),
        s.t(mode === 'light' ? 'slashCmd.debug.themeInfo.light' : 'slashCmd.debug.themeInfo.dark'),
      ],
      ['skin', colours.skin],
      ['text', colours.text],
      ['completionBg', colours.completionBg],
      ['selectionBg', colours.selectionBg],
    ]
    const width = Math.max(...rows.map(([label]) => label.length)) + 2
    host.note(
      'info',
      [s.t('slashCmd.debug.themeInfo.panelTitle'), ...rows.map(([l, v]) => `  ${l.padEnd(width)}${v}`)].join(
        '\n',
      ),
    )
  }),
  'terminal-setup': command(
    'configure IDE terminal keybindings for multiline + undo/redo',
    async (host, word) => {
      const s = host.strings()
      const target = word.toLowerCase()
      const ide = IDES.find(known => known === target)
      if (target !== '' && target !== 'auto' && ide === undefined)
        return host.note('info', s.t('slashCmd.core.terminalSetup.usage'))
      const done = await (ide === undefined
        ? configureDetected(here(host), s)
        : configure(ide, here(host), s))
      host.note(done.ok ? 'info' : 'warning', done.message) // a refusal wraps in full: its file and keys matter
      if (done.restart) host.note('info', s.t('slashCmd.core.terminalSetup.restartIde'))
    },
    '[auto|vscode|cursor|windsurf]',
  ),
  statusbar: command(
    'Toggle the context/model status bar; battery [on|off|status], indicator [kaomoji|emoji|unicode|ascii]',
    (host, args) => {
      const [word = '', ...rest] = args.split(/\s+/)
      const sub = word.toLowerCase()
      if (sub === 'battery') return battery(host, rest.join(' '))
      if (sub === 'indicator') return indicator(host, rest.join(' '))
      return host.forward(`/statusbar ${args}`.trimEnd())
    },
    '[battery [on|off|status] | indicator [kaomoji|emoji|unicode|ascii]]',
    ['sb'],
  ),
  mouse: command(
    'set mouse tracking preset [on|off|toggle|wheel|buttons|all]',
    (host, word) => {
      const s = host.strings()
      const mode = word.toLowerCase()
      const on = ['on', 'wheel', 'buttons', 'all'].includes(mode)
        ? true
        : mode === 'off'
          ? false
          : mode === '' || mode === 'toggle'
            ? !host.mouse()
            : null
      if (on === null) return host.note('info', s.t('slashCmd.core.mouse.usage'))
      const now = host.mouse(on)
      host.note(
        'info',
        s.t(
          'slashCmd.core.mouse.tracking',
          now ? (on && mode !== 'toggle' && mode !== '' ? mode : 'on') : 'off',
        ),
      )
      // Kept for the next launch, as main's `/mouse` does (saveDisplayPref -> display.mouse_tracking).
      void host.save(
        'display.mouse_tracking',
        now ? (['wheel', 'buttons'].includes(mode) ? mode : 'all') : 'off',
      )
    },
    '[on|off|toggle]',
    ['scroll'],
  ),
  mem: command('print live V8 heap + rss numbers', host => host.note('info', memoryReport(host.strings()))),
  heapdump: command('write a V8 heap snapshot + memory diagnostics (see HERMES_HEAPDUMP_DIR)', async host => {
    const s = host.strings()
    const { heapUsed, rss } = process.memoryUsage()
    host.note('info', s.t('slashCmd.debug.heapdump.writing', formatBytes(heapUsed), formatBytes(rss)))
    const { dir, maxBytes } = host.heapdumps()
    const done = await heapDump(dir, maxBytes)
    if (!done.ok) return host.note('error', s.t('slashCmd.debug.heapdump.failed', done.error))
    host.note(
      'info',
      `${s.t('slashCmd.debug.heapdump.heapPath', done.heapPath)}\n${s.t('slashCmd.debug.heapdump.diagPath', done.diagPath)}`,
    )
  }),
  voice: command(
    'Voice mode: the record key talks to Hermes, replies read aloud with tts',
    (host, word) => {
      const s = host.strings()
      const { state: voice, key, stopHint } = host.voice()
      // main's TUI: on, off and tts act; anything else (bare included) shows the status
      const action = ['on', 'off', 'tts'].find(a => a === word.trim().toLowerCase()) ?? 'status'
      if (action === 'on') {
        voice.enable()
        return host.note(
          'info',
          [
            s.t(voice.tts ? 'slashCmd.session.voice.enabledWithTts' : 'slashCmd.session.voice.enabled'),
            s.t('slashCmd.session.voice.recordHint', key),
            ...(stopHint ? [`  Say "${stopHint}" to end the voice chat.`] : []),
            s.t('slashCmd.session.voice.ttsHint'),
            s.t('slashCmd.session.voice.offHint'),
          ].join('\n'),
        )
      }
      if (action === 'off') {
        voice.disable()
        return host.note('info', s.t('slashCmd.session.voice.disabled'))
      }
      if (action === 'tts') {
        if (!voice.on) return host.note('info', s.t('own.voiceFirst'))
        voice.toggleTts()
        return host.note(
          'info',
          s.t(voice.tts ? 'slashCmd.session.voice.ttsEnabled' : 'slashCmd.session.voice.ttsDisabled'),
        )
      }
      const on = (yes: boolean): string =>
        s.t(yes ? 'slashCmd.session.voice.on' : 'slashCmd.session.voice.off')
      host.note(
        'info',
        [
          s.t('slashCmd.session.voice.statusTitle'),
          s.t('slashCmd.session.voice.statusMode', on(voice.on)),
          s.t('slashCmd.session.voice.statusTts', on(voice.tts)),
          s.t('slashCmd.session.voice.statusRecordKey', key),
        ].join('\n'),
      )
    },
    '[on|off|tts|status]',
  ),
  wake: command(
    "Toggle the 'Hey Hermes' wake word listener",
    (host, word) => host.voice().wake.command(word),
    '[on|off|status]',
  ),
  skin: command('Show or switch the skin', (host, name) => skin(host, name), '[name]'),
  theme: command(
    'Show or set light or dark',
    (host, word) => theme(host, word.toLowerCase()),
    '[auto|light|dark]',
  ),
}

/** main's Ink `/skin`: bare says the skin; a name is saved as `display.skin` and every screen repaints in it (a
 * name no skin has paints the default look, as main's does). */
async function skin(host: ClientHost, name: string): Promise<void> {
  const s = host.strings()
  if (name === '') {
    const current = await host.setting('display.skin')
    const shown =
      typeof current === 'string' && current !== '' ? current : s.t('slashCmd.session.skin.defaultValue')
    return host.note('info', s.t('slashCmd.session.skin.current', shown))
  }
  if (await host.save('display.skin', name)) host.note('info', s.t('slashCmd.session.skin.switched', name))
}

/** main's Ink `/theme [auto|light|dark]` (`display.tui_theme`): auto follows the terminal's background. */
async function theme(host: ClientHost, word: string): Promise<void> {
  const s = host.strings()
  if (word === '') {
    const current = await host.setting('display.tui_theme')
    return host.note(
      'info',
      s.t('slashCmd.session.theme.current', typeof current === 'string' ? current : 'auto'),
    )
  }
  if (word !== 'auto' && word !== 'light' && word !== 'dark')
    return host.note('info', s.t('slashCmd.session.theme.usage'))
  if (await host.save('display.tui_theme', word))
    host.note('info', s.t('slashCmd.session.theme.switched', word))
}

/**
 * `/setup [args]` (main Ink's setupHandoff): `hermes setup` runs in this terminal with the UI suspended; when it
 * exits 0 the profile is read again and a new conversation starts with what it configured.
 */
async function setup(host: ClientHost, args: string): Promise<void> {
  const s = host.strings()
  const argv = ['setup', ...args.split(/\s+/).filter(Boolean)]
  host.note('info', s.t('session.handoff.launching', argv.join(' ')))
  const done = await host.hermes(argv)
  if (done.error !== undefined) return host.note('error', s.t('session.handoff.launchError', done.error))
  if (done.code !== 0)
    return host.note('warning', s.t('session.handoff.exitedWithCode', 'setup', done.code ?? '?'))
  await host.reread()
  await host.fresh('') // a new conversation's notices start empty: say it there
  host.note('info', s.t('slashCmd.setup.setup.done'))
}

/**
 * `/new [title]` and `/clear`, as main's Ink TUI runs them (ui-tui slash/commands/core.ts `clear`): `/new` while a
 * turn runs leaves it running in the background and starts at once; `/clear` then asks to interrupt first;
 * otherwise both ask before the transcript goes, unless `approvals.destructive_slash_confirm` is off.
 */
function startNew(host: ClientHost, kind: 'new' | 'clear', title: string): Promise<void> | void {
  const s = host.strings()
  if (host.busy()) {
    if (kind === 'clear')
      return host.note(
        'info',
        s.t('session.lifecycle.interruptBeforeSwitch', s.t('slashCmd.core.clear.switchSessions')),
      )
    return host.fresh(title).then(() => host.note('info', s.t('slashCmd.core.clear.previousKeptRunning')))
  }
  const commit = async () => {
    await host.fresh(title)
    if (kind === 'new') host.note('info', s.t('slashCmd.core.clear.newSessionStarted'))
  }
  if (!host.confirmsDestructive()) return commit()
  host.confirm({
    title: s.t(kind === 'new' ? 'slashCmd.core.clear.titleNew' : 'slashCmd.core.clear.titleClear'),
    detail: s.t('slashCmd.core.clear.detail'),
    yes: s.t(kind === 'new' ? 'slashCmd.core.clear.confirmNew' : 'slashCmd.core.clear.confirmClear'),
    no: s.t('slashCmd.core.clear.cancelLabel'),
    onYes: commit,
  })
}

const NAMES = new Map<string, string>()
for (const [name, c] of Object.entries(CLIENT)) for (const word of [name, ...c.aliases]) NAMES.set(word, name)

/** How to run *line* here when it names a client command; null when it belongs to `commands.run`. */
export function clientCommand(
  host: ClientHost,
  line: string,
  listed: readonly Command[] = [],
): (() => void | Promise<void>) | null {
  const typed = line.trim()
  const [word = ''] = typed.slice(1).split(/\s+/)
  const name = NAMES.get(word)
  const found = name === undefined ? undefined : CLIENT[name]
  if (found?.yields === true && listed.some(c => c.runs === 'server' && c.name === name)) return null
  const args = typed.slice(1 + word.length).trim()
  return found === undefined ? null : () => found.run(host, args)
}

/** The commands this terminal offers, as the server last listed them (`commands.list`, at start and after
 * `/reload skills`: main's client re-reads its catalog after a reload). */
/** The commands offered for completion, listed for the conversation (its project's skills: `main` lists them
 * for the session, `commands.catalog`), again after `/reload skills`. */
export class Palette {
  commands: readonly Command[] = []

  constructor(private readonly scope: () => CommandScope) {}

  async list(client: WireClient): Promise<void> {
    const listed = await client.call('commands.list', this.scope()).catch(() => null)
    if (listed !== null) this.commands = palette(listed.commands)
  }
}

/** The palette: the server's commands, then this terminal's own that the server does not list. */
export function palette(server: readonly Command[]): Command[] {
  const known = new Set(server.flatMap(c => [c.name, ...c.aliases]))
  const own = Object.entries(CLIENT)
    .filter(([name, c]) => c.offered && !known.has(name))
    .map(([name, c]) => ({
      name,
      description: c.description,
      aliases: [...c.aliases],
      args: c.args,
      category: 'Terminal',
      runs: 'client' as const,
      shared: false,
    }))
  return [...server, ...own]
}
