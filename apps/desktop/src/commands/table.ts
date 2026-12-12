/**
 * The app's commands as data. `RUNS` is the one table of what a command does, keyed by the key
 * action id the keyboard binds (`settings/keymap.ts`) or by the palette's own id; the palette's
 * rows and the keyboard both run through it, so a row and its chord always do the same thing.
 * `paletteGroups` lists the palette's rows per shell in main's order and words.
 */

import type { ProfileTransfer } from '../profiles/transfer'
import type { Project } from '@hermes/wire'
import {
  IconActivity,
  IconAdjustmentsHorizontal,
  IconAppWindow,
  IconArchive,
  IconBell,
  IconBolt,
  IconBox,
  IconBrain,
  IconChartBar,
  IconChartDots3,
  IconClock,
  IconCloudUpload,
  IconCpu,
  IconDeviceDesktop,
  IconDownload,
  IconEgg,
  IconFileText,
  IconGlobe,
  IconInfoCircle,
  IconKey,
  IconKeyboard,
  IconLayersIntersect2,
  IconLayoutBottombar,
  IconLayoutDashboard,
  IconLayoutNavbar,
  IconLock,
  IconMessageCircle,
  IconMicrophone,
  IconPackage,
  IconPalette,
  IconPaw,
  IconPin,
  IconPlug,
  IconPlus,
  IconRefresh,
  IconSettings,
  IconSettings2,
  IconSun,
  IconTool,
  IconUpload,
  IconUsers,
  type Icon,
} from '@tabler/icons-react'

import type { Page, Route } from '../app/routes'
import type { Services } from '../app/services'
import type { Store } from '../core/store'
import type { FindRequest } from './find'
import { openHud } from '../hud/handoff'
import type { Translator } from '../i18n/load'
import type { MessageKey } from '../i18n/types'
import { restartGateway } from '../settings/gateway'
import { openProject } from '../workspace/project'
import { terminalAction } from '../workspace/terminals'
import { toggleMode, toggleRail, toggleTheme } from '../panes/visibility'
import { GROUPINGS } from '../sessions/view'
import { settingsRoute } from '../settings/tabs'

/**
 * A row's drawing. Classic draws Tabler glyphs that assistive tech sees as images; portal draws
 * its own glyph set, hidden from it; `kept` glyphs look the same in both (main has no portal twin).
 */
export type Glyph =
  | { readonly kind: 'glyph'; readonly icon: Icon; readonly kept?: true }
  | { readonly kind: 'codicon'; readonly name: string }

const glyph = (icon: Icon): Glyph => ({ kind: 'glyph', icon })
const codicon = (name: string): Glyph => ({ kind: 'codicon', name })

/** The palette's pages: the whole list, or only settings (opened from the Settings page). */
export type PalettePage = 'root' | 'settings'

/** What a command reaches: the window's services and the two acts the command layer owns. */
export interface CommandContext {
  readonly find: Store<FindRequest | null>
  readonly transfer: ProfileTransfer
  readonly services: Services
  /** Start an empty chat and put the keyboard in its composer. */
  newChat(profile?: string | null): void
  togglePalette(): void
  focusComposer(): void
}

const page =
  (name: Page, query: Readonly<Record<string, string>> = {}) =>
  (ctx: CommandContext): void =>
    ctx.services.navigate({ kind: 'page', page: name, query })

const go = (route: Route) => (ctx: CommandContext) => ctx.services.navigate(route)

const flip = (ctx: CommandContext, store: 'statusBarOpen' | 'chatsOpen'): void =>
  ctx.services[store].update(open => !open)

const profilesOf = ({ services }: CommandContext) =>
  services.profiles.state.get().value?.profiles.map(profile => profile.name) ?? []

const cycleProfile = (ctx: CommandContext, delta: number) => {
  const names = profilesOf(ctx)
  const current = names.indexOf(ctx.services.workspace.tabs.active.get().profile)
  const next = names.at((current + delta) % names.length)
  if (next) ctx.newChat(next)
}

const strip = ({ services }: CommandContext, bots: boolean) => {
  const { layout } = services.workspace
  if (layout.bots.get() === bots && services.chatsOpen.get()) services.chatsOpen.set(false)
  else {
    layout.bots.set(bots)
    services.chatsOpen.set(true)
  }
}

const search = ({ services }: CommandContext) => {
  const { tabs, layout } = services.workspace
  tabs.select(tabs.active.get())
  layout.bots.set(false)
  services.chatsOpen.set(true)
  requestAnimationFrame(() => {
    const input = document.querySelector<HTMLInputElement>('.classic-search input, .portal-chat-search input')
    if (input) {
      input.focus()
      input.select()
    } else document.querySelector<HTMLButtonElement>('[data-open-chat-search]')?.click()
  })
}

/** What each command does. A palette row with no entry here is listed as main lists it and only closes the palette. */
export const RUNS: Readonly<Record<string, (ctx: CommandContext) => void>> = {
  'plugins.reload': ({ services }) => {
    void services.desktopPlugins.reload().then(() => {
      const current = services.desktopPlugins.state.get()
      return services.toasts.show(
        current.problem
          ? { kind: 'error', message: current.problem }
          : { kind: 'success', message: 'Desktop plugins reloaded (' + current.plugins.length + ').' },
      )
    })
  },
  'profile.export': ctx => void ctx.transfer.pickExport(),
  'profile.import': ctx => void ctx.transfer.pickImport(),
  'profile.default': ctx => ctx.newChat(null),
  'profile.next': ctx => cycleProfile(ctx, 1),
  'profile.prev': ctx => cycleProfile(ctx, -1),
  'profile.create': page('profiles', { create: '1' }),
  'profile.toggleAll': ctx => {
    const { workspace, sessionView, backends } = ctx.services
    const profile = workspace.tabs.active.get().profile
    const all = profile !== backends.home() || !!sessionView.get().profiles.length
    sessionView.update(view => ({ ...view, profiles: all ? [] : [profile] }))
    if (all) ctx.newChat(null)
    ctx.services.chatsOpen.set(true)
  },
  ...Object.fromEntries(
    Array.from({ length: 18 }, (_, index) => [
      'profile.switch.' + (index + 1),
      (ctx: CommandContext) => {
        const profile = profilesOf(ctx)[index]
        if (profile) ctx.newChat(profile)
      },
    ]),
  ),
  'bots.new': ctx =>
    ctx.services.navigate({
      kind: 'page',
      page: 'profiles',
      query: { create: 'bot', clone: ctx.services.backends.home() },
    }),
  'session.focusSearch': search,
  'session.new': ctx => ctx.newChat(),
  'session.newTab': ctx => {
    ctx.services.workspace.tabs.newTab()
    requestAnimationFrame(ctx.focusComposer)
  },
  'view.closeTab': ctx => {
    const { route, chat, navigate, workspace } = ctx.services
    if (route.get().kind === 'page') return navigate(chat.get())
    const focused = globalThis.document?.activeElement
    if (focused?.closest('.workspace-terminal')) return terminalAction(ctx.services, 'close')
    if (focused?.closest('.browser-panel'))
      return workspace.browser.closeActive(workspace.tabs.active.get(), () => workspace.sidebar.set(null))
    if (focused?.closest('.workspace-logs')) return workspace.sidebar.set(null)
    workspace.tabs.close()
  },
  'view.reopenTab': ctx => ctx.services.workspace.tabs.reopen(),
  'session.next': ctx => ctx.services.workspace.tabs.cycle(1),
  'session.prev': ctx => ctx.services.workspace.tabs.cycle(-1),
  ...Object.fromEntries(
    Array.from({ length: 9 }, (_, index) => [
      'view.tabSlot.' + (index + 1),
      (ctx: CommandContext) => ctx.services.workspace.tabs.slot(index),
    ]),
  ),
  'session.newWindow': ctx =>
    void ctx.services.bridge.invoke('window.openInstance', {}).catch(() => undefined),
  'nav.commandPalette': ctx => ctx.togglePalette(),
  'nav.commandCenter': ctx => {
    const { route, chat, navigate } = ctx.services
    const here = route.get()
    navigate(
      here.kind === 'page' && here.page === 'command-center'
        ? chat.get()
        : { kind: 'page', page: 'command-center', query: {} },
    )
  },
  'nav.settings': go(settingsRoute('home')),
  'keybinds.openPanel': go(settingsRoute('keybinds')),
  'nav.connections': page('connections'),
  'nav.capabilities': page('capabilities'),
  'nav.messaging': page('messaging'),
  'nav.artifacts': page('artifacts'),
  'nav.cron': page('cron'),
  'nav.profiles': page('profiles'),
  'nav.agents': page('agents'),
  'nav.starmap': page('starmap'),
  'nav.designSystem': page('design-system'),
  'cc.sessionImport': page('session-import'),
  'cc.sessions': page('command-center', { section: 'sessions' }),
  'cc.system': page('command-center', { section: 'system' }),
  'cc.usage': page('command-center', { section: 'usage' }),
  'cc.reloadWindow': () => globalThis.location.reload(),
  'appearance.theme': go(settingsRoute('config:appearance', 'theme')),
  'appearance.pets': go(settingsRoute('config:appearance', 'pet')),
  'appearance.mode': go(settingsRoute('config:appearance', 'theme')),
  'appearance.toggleMode': ctx => toggleTheme(ctx.services),
  'view.toggleSimpleMode': ctx => toggleMode(ctx.services),
  'view.toggleProfileRail': ctx => toggleRail(ctx.services),
  'view.cycleSidebarGrouping': ctx =>
    ctx.services.sessionView.update(view => ({
      ...view,
      grouping: GROUPINGS[(GROUPINGS.indexOf(view.grouping) + 1) % GROUPINGS.length] ?? 'date',
    })),
  'view.toggleTabStrip': ctx => ctx.services.workspace.layout.tabs.update(value => !value),
  'view.findInPage': ctx => ctx.find.set({ action: 'focus' }),
  'view.findNext': ctx => ctx.find.set({ action: ctx.find.get() ? 'next' : 'focus' }),
  'view.findPrevious': ctx => ctx.find.set({ action: ctx.find.get() ? 'previous' : 'focus' }),
  'view.toggleHud': ctx => openHud(ctx.services),
  'view.flipPanes': ctx => ctx.services.workspace.layout.flipped.update(value => !value),
  'layout.toggleEdit': ctx => ctx.services.workspace.layout.editing.update(value => !value),
  'layout.reset': ctx => ctx.services.workspace.layout.reset(),
  'strip.sessions': ctx => strip(ctx, false),
  'strip.bots': ctx => strip(ctx, true),
  'logs.toggle': ({ services }) => {
    const { tabs, sidebar } = services.workspace
    if (services.route.get().kind === 'page') {
      tabs.select(tabs.active.get())
      sidebar.set('logs')
    } else sidebar.update(side => (side === 'logs' ? null : 'logs'))
  },
  'view.toggleStatusbar': ctx => flip(ctx, 'statusBarOpen'),
  'workspace.openFolder': ctx => void openProject(ctx.services),
  'workspace.newWorktree': ctx => {
    if (ctx.services.backends.connection === 'local') ctx.services.workspace.worktreeOpen.set(true)
  },
  'view.toggleRightSidebar': ctx => ctx.services.workspace.toggleSidebar(),
  'view.toggleReview': ctx =>
    ctx.services.workspace.sidebar.update(panel => (panel === 'review' ? null : 'review')),
  'view.showFiles': ctx => ctx.services.workspace.sidebar.set('files'),
  'view.showBrowser': ({ services }) => {
    if (services.backends.connection !== 'local') return
    const { tabs, sidebar } = services.workspace
    if (services.route.get().kind === 'page') {
      tabs.select(tabs.active.get())
      sidebar.set('browser')
    } else sidebar.update(side => (side === 'browser' ? null : 'browser'))
  },
  'view.showTerminal': ctx => terminalAction(ctx.services, 'toggle'),
  'view.newTerminal': ctx => terminalAction(ctx.services, 'new'),
  'view.nextTerminal': ctx => terminalAction(ctx.services, 'next'),
  'view.prevTerminal': ctx => terminalAction(ctx.services, 'previous'),
  'view.closeTerminal': ctx => terminalAction(ctx.services, 'close'),
  'view.toggleSidebar': ctx => flip(ctx, 'chatsOpen'),
  'composer.focus': ctx => ctx.focusComposer(),
  'cc.update': ctx => ctx.services.updates.open.set(true),
  'cc.restart': ctx => void restartGateway(ctx.services),
}

/** A row does something: its own run, or a `RUNS` entry. Others are drawn disabled. */
export const runnable = (row: PaletteRow): boolean =>
  row.run !== undefined || RUNS[row.runs ?? row.id] !== undefined

/** One palette row. */
export interface PaletteRow {
  readonly id: string
  readonly label: string
  readonly keywords: readonly string[]
  readonly glyph: Glyph
  /** The key action whose chord the row shows. */
  readonly action?: string
  /** The state the row acts on (`on`, a version). */
  readonly detail?: string
  /** A passive fact (a version) rather than a state the row changes. */
  readonly detailTone?: 'muted'
  /** Drills into a further list (drawn with a chevron). */
  readonly more?: true
  /** Running it keeps the palette open (a toggle whose note updates in place). */
  readonly keepOpen?: true
  /** The `RUNS` entry; absent: the row runs `id`. */
  readonly runs?: string
  /** A run of its own (a chat to open). */
  readonly run?: (ctx: CommandContext) => void
}

export interface PaletteGroup {
  readonly id: string
  readonly heading: string
  readonly items: readonly PaletteRow[]
}

/** What the rows report: live state the palette reads each time it opens. */
export interface RowFacts {
  readonly t: Translator
  readonly version: string
  readonly statusBar: boolean
  readonly chatsTab: boolean
  readonly tabs: boolean
  readonly editing: boolean
  readonly terminal: boolean
  readonly simple?: boolean
  readonly logs?: boolean
  readonly bots?: boolean
  readonly rail?: boolean
  readonly homeProfile: string
  readonly local?: boolean
  readonly projects?: readonly Project[]
}

const row = (
  id: string,
  label: string,
  icon: Glyph,
  extra: Omit<PaletteRow, 'id' | 'label' | 'glyph' | 'keywords'> & {
    readonly keywords?: readonly string[]
  } = {},
): PaletteRow => ({ id, label, glyph: icon, keywords: [], ...extra })

/** A binary setting: the verb as the label, where it stands as the note (main's literal on/off). */
const toggle = (id: string, label: string, icon: Glyph, on: boolean, action?: string): PaletteRow => ({
  id,
  label,
  glyph: icon,
  keywords: ['on', 'off', 'enable', 'disable'],
  detail: on ? 'on' : 'off',
  keepOpen: true,
  ...(action === undefined ? {} : { action }),
})

const BOLT = glyph(IconBolt)
const LAYOUT = glyph(IconLayoutDashboard)

const goToGroup = ({ t }: RowFacts, portal: boolean): PaletteGroup => ({
  id: 'go',
  heading: t.t('commandCenter.goTo'),
  items: [
    row('nav.new', t.t('commandCenter.nav.newChat.title'), glyph(IconPlus), {
      action: 'session.new',
      runs: 'session.new',
      keywords: ['chat', 'create'],
    }),
    row('session.newTab', t.t('zones.newSessionTab'), glyph(IconLayoutNavbar), { action: 'session.newTab' }),
    row('view.closeTab', t.t('keybinds.actions.view.closeTab'), glyph(IconLayoutNavbar), {
      action: 'view.closeTab',
    }),
    row('view.reopenTab', t.t('keybinds.actions.view.reopenTab'), glyph(IconLayoutNavbar), {
      action: 'view.reopenTab',
    }),
    row('nav.window', t.t('keybinds.actions.session.newWindow'), glyph(IconAppWindow), {
      action: 'session.newWindow',
      runs: 'session.newWindow',
      keywords: ['window', 'instance', 'open', 'new'],
    }),
    row('nav.settings', t.t('commandCenter.nav.settings.title'), glyph(IconSettings), {
      action: 'nav.settings',
    }),
    ...(portal
      ? [
          row('nav.connections', t.t('features.connections.page.title'), glyph(IconPlug), {
            keywords: ['connectors', 'connections', 'apps', 'mcp', 'servers', 'tools', 'messaging'],
          }),
          row('nav.capabilities', 'Hermes Market', glyph(IconTool), {
            action: 'nav.capabilities',
            keywords: ['skills', 'plugins', 'tools', 'capabilities', 'hermes market', 'market'],
          }),
        ]
      : [
          row('nav.capabilities', t.t('commandCenter.nav.capabilities.title'), glyph(IconTool), {
            action: 'nav.capabilities',
            keywords: ['skills', 'tools', 'toolsets', 'mcp', 'capabilities', 'connectors', 'connections'],
          }),
        ]),
    row('nav.messaging', t.t('commandCenter.nav.messaging.title'), glyph(IconMessageCircle), {
      action: 'nav.messaging',
    }),
    row(
      'nav.artifacts',
      t.t(portal ? 'simplifiedAgents.library' : 'commandCenter.nav.artifacts.title'),
      glyph(IconPackage),
      {
        action: 'nav.artifacts',
        keywords: [t.t('commandCenter.nav.artifacts.title'), t.t('simplifiedAgents.library')],
      },
    ),
    row('nav.cron', t.t(portal ? 'cron.title' : 'shell.statusbar.cron'), glyph(IconClock), {
      action: 'nav.cron',
      keywords: ['schedule', 'jobs', t.t('cron.title')],
    }),
    row('nav.profiles', t.t('profiles.title'), glyph(IconUsers), { action: 'nav.profiles' }),
    row('nav.agents', t.t('agents.title'), glyph(IconCpu), { action: 'nav.agents' }),
    row('nav.starmap', t.t('starmap.title'), glyph(IconChartDots3), {
      keywords: ['star map', 'memory', 'memories', 'skills', 'graph', 'learning', 'constellation'],
    }),
  ],
})

const commandsGroup = (facts: RowFacts, portal: boolean): PaletteGroup => {
  const { t } = facts
  const stripTab = (title: string) => t.t('zones.toggleStripTab', { title })
  return {
    id: 'commands',
    heading: t.t('commandCenter.commands'),
    items: [
      row(
        'mode.simple',
        t.t(facts.simple ? 'interfaceMode.actions.switchToAdvanced' : 'interfaceMode.actions.switchToSimple'),
        glyph(IconAdjustmentsHorizontal),
        {
          runs: 'view.toggleSimpleMode',
          action: 'view.toggleSimpleMode',
          detail: t.t(
            facts.simple
              ? 'interfaceMode.actions.currentlySimple'
              : 'interfaceMode.actions.currentlyAdvanced',
          ),
          keywords: ['interface', 'mode', 'simple', 'advanced'],
        },
      ),
      toggle('layout.toggleEdit', 'Toggle layout edit mode', LAYOUT, facts.editing, 'layout.toggleEdit'),
      row('view.findInPage', t.t('keybinds.actions.view.findInPage'), codicon('search'), {
        action: 'view.findInPage',
        keywords: ['search', 'find', 'text'],
      }),
      row('view.toggleHud', t.t('titlebar.enterHud'), codicon('comment-discussion'), {
        action: 'view.toggleHud',
        keywords: ['hud', 'floating'],
      }),
      row('plugins.reload', 'Reload desktop plugins', BOLT, {
        keywords: ['plugins', 'reload', 'refresh', 'desktop'],
      }),
      row('layout.reset', 'Reset layout', LAYOUT, { keywords: ['layout', 'reset', 'default', 'panes'] }),
      toggle(
        'view.toggleStatusbar',
        t.t('keybinds.actions.view.toggleStatusbar'),
        glyph(IconLayoutBottombar),
        facts.statusBar,
        'view.toggleStatusbar',
      ),
      ...(portal
        ? []
        : [
            toggle(
              'view.toggleProfileRail',
              t.t('keybinds.actions.view.toggleProfileRail'),
              glyph(IconUsers),
              facts.rail ?? true,
              'view.toggleProfileRail',
            ),
          ]),
      toggle(
        'view.toggleTabStrip',
        t.t('keybinds.actions.view.toggleTabStrip'),
        glyph(IconLayoutNavbar),
        facts.tabs,
        'view.toggleTabStrip',
      ),
      row('keybinds.panel', t.t('keybinds.title'), BOLT, {
        runs: 'keybinds.openPanel',
        keywords: ['keybinds', 'shortcuts', 'hotkeys', 'keyboard'],
      }),
      row('profile.export', 'Export profile…', glyph(IconUpload), {
        keywords: ['profile', 'export', 'share'],
      }),
      row('profile.import', 'Import profile…', glyph(IconDownload), {
        keywords: ['profile', 'import', 'share'],
      }),
      ...(portal ? [row('nav.designSystem', t.t('features.designSystem.title'), BOLT)] : []),
      row('bots.new', 'New bot…', BOLT, { keywords: ['bot', 'agent', 'profile', 'teammate', 'create'] }),
      toggle(
        'view.showTerminal',
        t.t('keybinds.actions.view.showTerminal'),
        LAYOUT,
        facts.terminal,
        'view.showTerminal',
      ),
      toggle('logs.toggle', 'Toggle logs', glyph(IconFileText), !!facts.logs),
      toggle('strip.sessions', stripTab(t.t('sidebar.sessions')), LAYOUT, facts.chatsTab && !facts.bots),
      ...(portal
        ? []
        : [toggle('strip.bots', stripTab(t.t('common.bots')), LAYOUT, facts.chatsTab && !!facts.bots)]),
      toggle('yolo.toggle', 'Toggle yolo', BOLT, false),
      ...(portal
        ? [
            row('screen.open', t.t('plugins.hermesBots.screen.menu'), BOLT, {
              detail: `${facts.homeProfile} · ${t.t('commandCenter.thisDevice')}`,
            }),
          ]
        : []),
    ],
  }
}

const commandCenterGroup = ({ t, version }: RowFacts, portal: boolean): PaletteGroup => ({
  id: 'command-center',
  heading: t.t('commandCenter.commandCenter'),
  items: [
    ...(portal ? [] : [row('cc.sessions', t.t('commandCenter.sections.sessions'), glyph(IconArchive))]),
    row('cc.sessionImport', t.t('sessionImport.action'), glyph(IconDownload), {
      keywords: ['import', 'claude', 'codex', 'conversation'],
    }),
    ...(portal
      ? []
      : [
          row('cc.system', t.t('commandCenter.sections.system'), glyph(IconActivity)),
          row('cc.usage', t.t('commandCenter.sections.usage'), glyph(IconChartBar)),
        ]),
    row('cc.restart', t.t('commandCenter.restartGateway'), glyph(IconRefresh), {
      keywords: ['machine', 'hermes', 'gateway', 'restart', 'reconnect', 'system'],
    }),
    row('cc.update', t.t('commandCenter.updateHermes'), glyph(IconDownload), {
      detail: `v${version}`,
      detailTone: 'muted',
      keywords: ['update', 'upgrade', 'hermes', 'version'],
    }),
    row('cc.reloadWindow', t.t('commandCenter.reloadWindow'), glyph(IconRefresh), {
      keywords: ['reload', 'window', 'refresh', 'restart', 'ui', 'stuck'],
    }),
    row('cc.browser', t.t('commandCenter.toggleBrowser'), codicon('globe'), {
      action: 'view.showBrowser',
      runs: 'view.showBrowser',
      keywords: ['browser', 'web', 'url', 'open', 'toggle'],
    }),
  ],
})

const appearanceGroup = ({ t }: RowFacts): PaletteGroup => ({
  id: 'appearance',
  heading: t.t('commandCenter.appearance'),
  items: [
    row('appearance.theme', t.t('commandCenter.changeTheme'), glyph(IconPalette), {
      more: true,
      keywords: ['theme', 'appearance', 'color', 'palette', 'skin', 'dark', 'light', 'look'],
    }),
    row('appearance.mode', t.t('commandCenter.changeColorMode'), glyph(IconSun), {
      more: true,
      keywords: ['appearance', 'color mode', 'brightness', 'dark', 'light', 'system'],
    }),
    row('appearance.pets', t.t('commandCenter.pets.title'), glyph(IconPaw), {
      more: true,
      keywords: ['pet', 'petdex', 'mascot', 'pets', 'paw'],
    }),
    row(
      'appearance.generatePet',
      t.t('commandCenter.generatePet.title'),
      { kind: 'glyph', icon: IconEgg, kept: true },
      { keywords: ['pet', 'generate', 'create', 'make', 'new pet', 'mascot', 'hatch'] },
    ),
  ],
})

interface Destination {
  readonly id: string
  readonly classic: MessageKey | { readonly literal: string }
  /** The portal's own name, when it differs. */
  readonly portal?: MessageKey
  readonly portalOnly?: true
  readonly icon: Glyph
  readonly query: Readonly<Record<string, string>>
  readonly keywords?: readonly string[]
}

const tab = (name: string, extra: Readonly<Record<string, string>> = {}) => ({ tab: name, ...extra })

/** The settings pages the palette lists, in main's order: config sections, then the rest. */
const DESTINATIONS: readonly Destination[] = [
  {
    id: 'model',
    classic: 'settings.sections.model',
    portal: 'features.settingsNavigation.models',
    icon: glyph(IconBox),
    query: tab('config:model'),
  },
  {
    id: 'chat',
    classic: 'settings.sections.chat',
    icon: glyph(IconMessageCircle),
    query: tab('config:chat'),
  },
  {
    id: 'appearance',
    classic: 'settings.sections.appearance',
    icon: glyph(IconPalette),
    query: tab('config:appearance'),
  },
  {
    id: 'keybinds',
    classic: 'settings.nav.keybinds',
    icon: glyph(IconKeyboard),
    query: tab('keybinds'),
    keywords: ['keyboard', 'hotkeys', 'shortcuts', 'keybinds'],
  },
  {
    id: 'notifications',
    classic: 'settings.nav.notifications',
    icon: glyph(IconBell),
    query: tab('notifications'),
    keywords: ['notifications', 'sound', 'alerts'],
  },
  {
    id: 'workspace',
    classic: 'settings.sections.workspace',
    icon: glyph(IconDeviceDesktop),
    query: tab('config:workspace'),
  },
  { id: 'safety', classic: 'settings.sections.safety', icon: glyph(IconLock), query: tab('config:safety') },
  { id: 'browser', classic: { literal: 'Browser' }, icon: glyph(IconGlobe), query: tab('config:browser') },
  { id: 'memory', classic: 'settings.sections.memory', icon: glyph(IconBrain), query: tab('config:memory') },
  {
    id: 'voice',
    classic: 'settings.sections.voice',
    icon: glyph(IconMicrophone),
    query: tab('config:voice'),
  },
  {
    id: 'advanced',
    classic: 'settings.sections.advanced',
    icon: glyph(IconTool),
    query: tab('config:advanced'),
  },
  {
    id: 'billing',
    classic: 'settings.nav.billing',
    portal: 'features.settingsNavigation.accountPlan',
    icon: glyph(IconChartBar),
    query: tab('billing'),
    keywords: ['account', 'plan', 'subscription', 'credits'],
  },
  {
    id: 'accounts',
    classic: 'settings.nav.providerAccounts',
    icon: glyph(IconBolt),
    query: tab('providers', { pview: 'accounts' }),
    keywords: ['sign in', 'oauth', 'login'],
  },
  {
    id: 'api-keys',
    classic: 'settings.nav.providerApiKeys',
    icon: glyph(IconKey),
    query: tab('providers', { pview: 'keys' }),
    keywords: ['providers', 'api key', 'keys', 'secrets', 'tokens'],
  },
  {
    id: 'gateway',
    classic: 'settings.nav.gateway',
    portal: 'features.settingsNavigation.gateways',
    icon: glyph(IconGlobe),
    query: tab('gateway'),
    keywords: ['remote', 'ssh', 'machine', 'machines'],
  },
  {
    id: 'keys-tools',
    classic: 'settings.nav.keysTools',
    icon: glyph(IconKey),
    query: tab('keys', { kview: 'tools' }),
  },
  {
    id: 'keys-settings',
    classic: 'settings.nav.keysSettings',
    icon: glyph(IconSettings2),
    query: tab('keys', { kview: 'settings' }),
  },
  {
    id: 'keys-custom',
    classic: 'settings.nav.keysCustom',
    icon: glyph(IconAdjustmentsHorizontal),
    query: tab('keys', { kview: 'custom' }),
  },
  {
    id: 'sessions',
    classic: 'settings.nav.archivedChats',
    portal: 'features.settingsNavigation.sessions',
    icon: glyph(IconArchive),
    query: tab('sessions'),
    keywords: ['history', 'archived', 'chats'],
  },
  {
    id: 'usage',
    classic: 'commandCenter.sections.usage',
    portalOnly: true,
    icon: glyph(IconChartBar),
    query: tab('usage'),
  },
  {
    id: 'system',
    classic: 'commandCenter.sections.system',
    portalOnly: true,
    icon: glyph(IconActivity),
    query: tab('system'),
  },
  { id: 'plugins', classic: 'settings.nav.plugins', icon: codicon('extensions'), query: tab('plugins') },
  {
    id: 'about',
    classic: 'settings.nav.about',
    portal: 'features.settingsNavigation.about',
    icon: glyph(IconInfoCircle),
    query: tab('about'),
    keywords: ['version', 'updates'],
  },
  {
    id: 'backup',
    classic: 'settings.backup.backupCommand',
    icon: glyph(IconArchive),
    query: tab('backup'),
    keywords: ['backup', 'export', 'archive'],
  },
  {
    id: 'transfer',
    classic: 'settings.backup.transferCommand',
    icon: glyph(IconCloudUpload),
    query: tab('backup'),
    keywords: ['move', 'migrate', 'cloud', 'transfer'],
  },
]

/** The Settings group: each page under the name this shell gives it, the other shell's name a keyword. */
export const settingsGroup = ({ t }: RowFacts, portal: boolean): PaletteGroup => {
  const say = (label: Destination['classic']) => (typeof label === 'string' ? t.t(label) : label.literal)
  return {
    id: 'settings',
    heading: t.t('commandCenter.settings'),
    items: DESTINATIONS.filter(entry => portal || entry.portalOnly !== true).map(entry => {
      const classic = say(entry.classic)
      const label = portal && entry.portal !== undefined ? t.t(entry.portal) : classic
      return row(`settings.${entry.id}`, label, entry.icon, {
        keywords: ['settings', classic, ...(entry.keywords ?? [])],
        run: page('settings', entry.query),
      })
    }),
  }
}

/** The palette's rows with nothing typed, in main's group order (the tie-break of the ranking). */
export const paletteGroups = (facts: RowFacts, portal: boolean): readonly PaletteGroup[] => [
  goToGroup(facts, portal),
  {
    id: 'projects',
    heading: facts.t.t('commandCenter.projects'),
    items:
      facts.local === false
        ? []
        : [
            row('project.openFolder', facts.t.t('commandCenter.openFolder'), codicon('folder-opened'), {
              action: 'workspace.openFolder',
              runs: 'workspace.openFolder',
              keywords: ['open', 'folder', 'directory', 'project', 'add', 'import', 'workspace'],
            }),
            row(
              'workspace.newWorktree',
              facts.t.t('sidebar.projects.newWorktreeTitle'),
              codicon('git-branch'),
              {
                action: 'workspace.newWorktree',
                keywords: ['worktree', 'git', 'branch', 'convert', 'project'],
              },
            ),
            ...(facts.projects ?? []).flatMap(project =>
              project.folders.map(folder =>
                row(
                  'project.' + project.id + '/' + folder.path,
                  facts.t.t('commandCenter.newSessionInProject', { project: project.name }),
                  codicon('folder'),
                  {
                    detail: folder.label ?? folder.path,
                    keywords: [project.name, project.slug, folder.path, 'folder', 'workspace', 'project'],
                    run: ({ services }) => {
                      const { tabs } = services.workspace
                      tabs.startIn(tabs.active.get().profile, folder.path)
                    },
                  },
                ),
              ),
            ),
          ],
  },
  commandsGroup(facts, portal),
  commandCenterGroup(facts, portal),
  appearanceGroup(facts),
  settingsGroup(facts, portal),
]

/** Rows that appear once the user types: deep links into Capabilities. */
export const capabilityRows = ({ t }: RowFacts, portal: boolean): PaletteGroup => {
  const cap = portal ? 'Hermes Market' : t.t('commandCenter.nav.capabilities.title')
  return {
    id: 'capabilities',
    heading: cap,
    items: [
      row('cap.skills', `${cap}: ${t.t('skills.tabSkills')}`, glyph(IconTool), {
        keywords: ['skills', 'capabilities'],
        run: page('capabilities', { tab: 'skills' }),
      }),
      row('cap.toolsets', `${cap}: ${t.t('skills.tabToolsets')}`, glyph(IconAdjustmentsHorizontal), {
        keywords: ['tools', 'toolsets', 'capabilities'],
        run: page('capabilities', { tab: 'toolsets' }),
      }),
      row(
        'cap.connectors',
        portal ? t.t('features.connections.page.title') : `${cap}: ${t.t('connectorsPage.title')}`,
        glyph(IconLayersIntersect2),
        {
          keywords: ['connectors', 'apps', 'mcp', 'servers', 'tools', 'capabilities'],
          run: page(portal ? 'connections' : 'capabilities', { tab: 'connectors' }),
        },
      ),
      row('cap.plugins', `${cap}: ${t.t('skills.tabPlugins')}`, glyph(IconPackage), {
        keywords: ['plugins', 'extensions', 'catalog', 'addon'],
        run: page('capabilities', { tab: 'plugins' }),
      }),
    ],
  }
}

/** A chat as a palette row: found by its title, its preview and the word "chat". */
export const chatRow = (
  chat: {
    readonly id: string
    readonly title: string
    readonly preview: string
    readonly profile: string
    readonly pinned: boolean
  },
  open: (ctx: CommandContext) => void,
): PaletteRow =>
  row(
    `${chat.pinned ? 'pinned' : 'chat'}:${chat.profile}:${chat.id}`,
    chat.title,
    glyph(chat.pinned ? IconPin : IconMessageCircle),
    {
      keywords: [...(chat.pinned ? ['pinned'] : []), 'chat', 'session', chat.preview].filter(
        word => word !== '',
      ),
      run: open,
    },
  )
