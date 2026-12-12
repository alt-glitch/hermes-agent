/** Command palette rows in Portal order. The keyboard uses the same actions. */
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
  IconSettings2,
  IconSun,
  IconTool,
  IconTools,
  IconMessage,
  IconUpload,
  IconUsers,
  type Icon,
} from '@tabler/icons-react'

import type { Translator } from '../i18n/load'
import type { MessageKey } from '../i18n/types'
import { page, RUNS, type CommandContext } from './actions'
import { say as settingLabel, tabDef } from '../settings/catalog'
import { SETTING_FIELDS } from '../settings/targets'

export type Glyph =
  | { readonly kind: 'glyph'; readonly icon: Icon; readonly compact?: true }
  | { readonly kind: 'codicon'; readonly name: string }

const glyph = (icon: Icon): Glyph => ({ kind: 'glyph', icon })
const codicon = (name: string): Glyph => ({ kind: 'codicon', name })

/** A command can open a nested page without leaving the current chat. */
export type PalettePage = 'root' | 'settings' | 'theme' | 'mode' | 'pets' | 'marketplace'

/** A row does something: its own run, or a `RUNS` entry. Others are drawn disabled. */
export const runnable = (row: PaletteRow): boolean =>
  !row.disabled && (row.to !== undefined || row.run !== undefined || RUNS[row.runs ?? row.id] !== undefined)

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
  readonly to?: Exclude<PalettePage, 'root'>
  readonly disabled?: boolean
  /** A saved choice, independent of the current keyboard highlight. */
  readonly current?: boolean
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

const goToGroup = ({ t }: RowFacts): PaletteGroup => ({
  id: 'go',
  heading: t.t('commandCenter.goTo'),
  items: [
    row('nav.new', t.t('commandCenter.nav.newChat.title'), glyph(IconPlus), {
      action: 'session.new',
      runs: 'session.new',
      keywords: ['chat', 'create'],
    }),
    row('nav.window', t.t('keybinds.actions.session.newWindow'), glyph(IconAppWindow), {
      action: 'session.newWindow',
      runs: 'session.newWindow',
      keywords: ['window', 'instance', 'open', 'new'],
    }),
    row('nav.settings', t.t('commandCenter.nav.settings.title'), glyph(IconAdjustmentsHorizontal), {
      action: 'nav.settings',
    }),
    row('nav.connections', t.t('features.connections.page.title'), glyph(IconPlug), {
      keywords: ['connectors', 'connections', 'apps', 'mcp', 'servers', 'tools', 'messaging'],
    }),
    row('nav.capabilities', 'Hermes Market', glyph(IconTools), {
      action: 'nav.capabilities',
      keywords: ['skills', 'plugins', 'tools', 'capabilities', 'hermes market', 'market'],
    }),
    row('nav.messaging', t.t('commandCenter.nav.messaging.title'), glyph(IconMessage), {
      action: 'nav.messaging',
    }),
    row('nav.artifacts', t.t('simplifiedAgents.library'), glyph(IconPackage), {
      action: 'nav.artifacts',
      keywords: [t.t('commandCenter.nav.artifacts.title'), t.t('simplifiedAgents.library')],
    }),
    row('nav.cron', t.t('cron.title'), glyph(IconClock), {
      action: 'nav.cron',
      keywords: ['schedule', 'jobs', t.t('cron.title')],
    }),
    row('nav.profiles', t.t('profiles.title'), glyph(IconUsers), { action: 'nav.profiles' }),
    row('nav.agents', t.t('agents.title'), glyph(IconCpu), { action: 'nav.agents' }),
    row('nav.starmap', t.t('starmap.title'), glyph(IconChartDots3), {
      keywords: ['star map', 'memory', 'memories', 'skills', 'graph', 'learning', 'constellation'],
    }),
    row('session.newTab', t.t('zones.newSessionTab'), glyph(IconLayoutNavbar), { action: 'session.newTab' }),
    row('view.closeTab', t.t('keybinds.actions.view.closeTab'), glyph(IconLayoutNavbar), {
      action: 'view.closeTab',
    }),
    row('view.reopenTab', t.t('keybinds.actions.view.reopenTab'), glyph(IconLayoutNavbar), {
      action: 'view.reopenTab',
    }),
  ],
})

const commandsGroup = (facts: RowFacts): PaletteGroup => {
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
      toggle(
        'view.toggleProfileRail',
        t.t('keybinds.actions.view.toggleProfileRail'),
        glyph(IconUsers),
        facts.rail ?? true,
        'view.toggleProfileRail',
      ),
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
      row('nav.designSystem', t.t('features.designSystem.title'), BOLT),
      row('bots.new', 'New bot…', BOLT, { keywords: ['bot', 'agent', 'profile', 'teammate', 'create'] }),
      toggle(
        'view.showTerminal',
        t.t('keybinds.actions.view.showTerminal'),
        LAYOUT,
        facts.terminal,
        'view.showTerminal',
      ),
      toggle('logs.toggle', 'Toggle logs', glyph(IconFileText), !!facts.logs),
      toggle('strip.sessions', stripTab(t.t('sidebar.sessions')), LAYOUT, facts.chatsTab),
      toggle('yolo.toggle', 'Toggle yolo', BOLT, false),
      row('screen.open', t.t('plugins.hermesBots.screen.menu'), BOLT, {
        detail: `${facts.homeProfile} · ${t.t('commandCenter.thisDevice')}`,
      }),
    ],
  }
}

const commandCenterGroup = ({ t, version }: RowFacts): PaletteGroup => ({
  id: 'command-center',
  heading: t.t('commandCenter.commandCenter'),
  items: [
    row('cc.sessionImport', t.t('sessionImport.action'), glyph(IconDownload), {
      keywords: ['import', 'claude', 'codex', 'conversation'],
    }),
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
      to: 'theme',
      keywords: ['theme', 'appearance', 'color', 'palette', 'skin', 'dark', 'light', 'look'],
    }),
    row('appearance.mode', t.t('commandCenter.changeColorMode'), glyph(IconSun), {
      to: 'mode',
      keywords: ['appearance', 'color mode', 'brightness', 'dark', 'light', 'system'],
    }),
    row('appearance.pets', t.t('commandCenter.pets.title'), glyph(IconPaw), {
      to: 'pets',
      keywords: ['pet', 'petdex', 'mascot', 'pets', 'paw'],
    }),
    row(
      'appearance.generatePet',
      t.t('commandCenter.generatePet.title'),
      { kind: 'glyph', icon: IconEgg, compact: true },
      { keywords: ['pet', 'generate', 'create', 'make', 'new pet', 'mascot', 'hatch'] },
    ),
  ],
})

interface Destination {
  readonly id: string
  readonly name: MessageKey | { readonly literal: string }
  /** Display override. Keep the settings page name searchable. */
  readonly label?: MessageKey
  readonly icon: Glyph
  readonly query: Readonly<Record<string, string>>
  readonly keywords?: readonly string[]
}

const tab = (name: string, extra: Readonly<Record<string, string>> = {}) => ({ tab: name, ...extra })

/** The settings pages the palette lists, in main's order: config sections, then the rest. */
const DESTINATIONS: readonly Destination[] = [
  {
    id: 'model',
    name: 'settings.sections.model',
    label: 'features.settingsNavigation.models',
    icon: glyph(IconBox),
    query: tab('config:model'),
  },
  {
    id: 'chat',
    name: 'settings.sections.chat',
    icon: glyph(IconMessageCircle),
    query: tab('config:chat'),
  },
  {
    id: 'appearance',
    name: 'settings.sections.appearance',
    icon: glyph(IconPalette),
    query: tab('config:appearance'),
  },
  {
    id: 'keybinds',
    name: 'settings.nav.keybinds',
    icon: glyph(IconKeyboard),
    query: tab('keybinds'),
    keywords: ['keyboard', 'hotkeys', 'shortcuts', 'keybinds'],
  },
  {
    id: 'notifications',
    name: 'settings.nav.notifications',
    icon: glyph(IconBell),
    query: tab('notifications'),
    keywords: ['notifications', 'sound', 'alerts'],
  },
  {
    id: 'workspace',
    name: 'settings.sections.workspace',
    icon: glyph(IconDeviceDesktop),
    query: tab('config:workspace'),
  },
  { id: 'safety', name: 'settings.sections.safety', icon: glyph(IconLock), query: tab('config:safety') },
  { id: 'browser', name: { literal: 'Browser' }, icon: glyph(IconGlobe), query: tab('config:browser') },
  { id: 'memory', name: 'settings.sections.memory', icon: glyph(IconBrain), query: tab('config:memory') },
  {
    id: 'voice',
    name: 'settings.sections.voice',
    icon: glyph(IconMicrophone),
    query: tab('config:voice'),
  },
  {
    id: 'advanced',
    name: 'settings.sections.advanced',
    icon: glyph(IconTool),
    query: tab('config:advanced'),
  },
  {
    id: 'billing',
    name: 'settings.nav.billing',
    label: 'features.settingsNavigation.accountPlan',
    icon: glyph(IconChartBar),
    query: tab('billing'),
    keywords: ['account', 'plan', 'subscription', 'credits'],
  },
  {
    id: 'accounts',
    name: 'settings.nav.providerAccounts',
    icon: glyph(IconBolt),
    query: tab('providers', { pview: 'accounts' }),
    keywords: ['sign in', 'oauth', 'login'],
  },
  {
    id: 'api-keys',
    name: 'settings.nav.providerApiKeys',
    icon: glyph(IconKey),
    query: tab('providers', { pview: 'keys' }),
    keywords: ['providers', 'api key', 'keys', 'secrets', 'tokens'],
  },
  {
    id: 'gateway',
    name: 'settings.nav.gateway',
    label: 'features.settingsNavigation.gateways',
    icon: glyph(IconGlobe),
    query: tab('gateway'),
    keywords: ['remote', 'ssh', 'machine', 'machines'],
  },
  {
    id: 'keys-tools',
    name: 'settings.nav.keysTools',
    icon: glyph(IconKey),
    query: tab('keys', { kview: 'tools' }),
  },
  {
    id: 'keys-settings',
    name: 'settings.nav.keysSettings',
    icon: glyph(IconSettings2),
    query: tab('keys', { kview: 'settings' }),
  },
  {
    id: 'keys-custom',
    name: 'settings.nav.keysCustom',
    icon: glyph(IconAdjustmentsHorizontal),
    query: tab('keys', { kview: 'custom' }),
  },
  {
    id: 'sessions',
    name: 'settings.nav.archivedChats',
    label: 'features.settingsNavigation.sessions',
    icon: glyph(IconArchive),
    query: tab('sessions'),
    keywords: ['history', 'archived', 'chats'],
  },
  {
    id: 'usage',
    name: 'commandCenter.sections.usage',
    icon: glyph(IconChartBar),
    query: tab('usage'),
  },
  {
    id: 'system',
    name: 'commandCenter.sections.system',
    icon: glyph(IconActivity),
    query: tab('system'),
  },
  { id: 'plugins', name: 'settings.nav.plugins', icon: codicon('extensions'), query: tab('plugins') },
  {
    id: 'about',
    name: 'settings.nav.about',
    label: 'features.settingsNavigation.about',
    icon: glyph(IconInfoCircle),
    query: tab('about'),
    keywords: ['version', 'updates'],
  },
  {
    id: 'backup',
    name: 'settings.backup.backupCommand',
    icon: glyph(IconArchive),
    query: tab('backup'),
    keywords: ['backup', 'export', 'archive'],
  },
  {
    id: 'transfer',
    name: 'settings.backup.transferCommand',
    icon: glyph(IconCloudUpload),
    query: tab('backup'),
    keywords: ['move', 'migrate', 'cloud', 'transfer'],
  },
]

/** Individual settings are search results. Keep the empty palette a list of destinations. */
export const settingRows = ({ t }: RowFacts): PaletteGroup => ({
  id: 'settings-fields',
  heading: t.t('commandCenter.settings'),
  items: SETTING_FIELDS.map(({ id, view, label, keywords }) => {
    const owner = settingLabel(t, tabDef(view).label)
    return row(`settings.field.${id}`, t.t(label), glyph(IconAdjustmentsHorizontal), {
      detail: owner,
      detailTone: 'muted',
      keywords: [owner, ...keywords],
      run: page('settings', tab(view, { setting: id })),
    })
  }),
})

/** Settings names and their search terms. */
export const settingsGroup = ({ t }: RowFacts): PaletteGroup => {
  const say = (label: Destination['name']) => (typeof label === 'string' ? t.t(label) : label.literal)
  return {
    id: 'settings',
    heading: t.t('commandCenter.settings'),
    items: DESTINATIONS.map(entry => {
      const name = say(entry.name)
      const label = entry.label ? t.t(entry.label) : name
      return row(`settings.${entry.id}`, label, entry.icon, {
        keywords: ['settings', name, ...(entry.keywords ?? [])],
        run: page('settings', entry.query),
      })
    }),
  }
}

/** The palette's rows with nothing typed, in main's group order (the tie-break of the ranking). */
export const paletteGroups = (facts: RowFacts): readonly PaletteGroup[] => [
  goToGroup(facts),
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
  commandsGroup(facts),
  commandCenterGroup(facts),
  appearanceGroup(facts),
  settingsGroup(facts),
]

/** Rows that appear once the user types: deep links into Capabilities. */
export const capabilityRows = ({ t }: RowFacts): PaletteGroup => {
  const cap = 'Hermes Market'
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
      row('cap.connectors', t.t('features.connections.page.title'), glyph(IconLayersIntersect2), {
        keywords: ['connectors', 'apps', 'mcp', 'servers', 'tools', 'capabilities'],
        run: page('connections', { tab: 'connectors' }),
      }),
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
