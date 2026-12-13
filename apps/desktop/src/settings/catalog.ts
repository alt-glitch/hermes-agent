/** The settings tabs, their translated labels and the grouped links on Settings Home. */

import {
  IconArchive,
  IconBell,
  IconChartBar,
  IconCpu,
  IconDeviceDesktop,
  IconFileText,
  IconInfoCircle,
  IconKey,
  IconKeyboard,
  IconPalette,
  IconTool,
  IconUsers,
  type Icon,
} from '@tabler/icons-react'

import type { MessageKey } from '../i18n/types'
import type { Translator } from '../i18n/load'
import type { SettingsTab } from './tabs'

/** A catalog key, or text main shows in every language (a name with no catalog entry). */
export type Label = MessageKey | { readonly literal: string }

export const say = (t: Translator, label: Label): string =>
  typeof label === 'string' ? t.t(label) : label.literal

export interface SubpageDef {
  readonly id: string
  readonly label: MessageKey
}

export interface TabDef {
  readonly tab: SettingsTab
  readonly label: Label
  readonly subpages: readonly SubpageDef[]
}

const sub = (id: string, label: MessageKey): SubpageDef => ({ id, label })

const TABS: readonly TabDef[] = [
  {
    tab: 'config:model',
    label: 'features.settingsNavigation.models',
    subpages: [
      sub('main', 'settings.subpages.modelMain'),
      sub('auxiliary', 'settings.subpages.modelAuxiliary'),
      sub('delegation', 'settings.subpages.advancedDelegation'),
      sub('moa', 'settings.subpages.modelMoa'),
    ],
  },
  {
    tab: 'config:chat',
    label: 'settings.sections.chat',
    subpages: [
      sub('behavior', 'settings.subpages.chatBehavior'),
      sub('attachments', 'settings.subpages.chatAttachments'),
    ],
  },
  {
    tab: 'config:appearance',
    label: 'settings.sections.appearance',
    subpages: [
      sub('general', 'settings.subpages.appearanceGeneral'),
      sub('theme', 'settings.subpages.appearanceTheme'),
      sub('typography', 'settings.subpages.appearanceTypography'),
      sub('window-layout', 'settings.subpages.appearanceWindowLayout'),
      sub('chat-display', 'settings.subpages.appearanceChatDisplay'),
      sub('pet', 'settings.subpages.appearancePet'),
      sub('pet-studio', 'commandCenter.generatePet.title'),
    ],
  },
  {
    tab: 'config:workspace',
    label: 'settings.sections.workspace',
    subpages: [
      sub('projects', 'settings.subpages.workspaceProjects'),
      sub('shell', 'settings.subpages.workspaceShell'),
      sub('files', 'settings.subpages.workspaceFiles'),
    ],
  },
  {
    tab: 'config:safety',
    label: 'settings.sections.safety',
    subpages: [
      sub('approvals', 'settings.subpages.safetyApprovals'),
      sub('privacy', 'settings.subpages.safetyPrivacy'),
      sub('checkpoints', 'settings.subpages.safetyCheckpoints'),
    ],
  },
  {
    tab: 'config:browser',
    label: { literal: 'Browser' },
    subpages: [
      sub('profile', 'settings.subpages.browserProfile'),
      sub('network', 'settings.subpages.browserNetwork'),
    ],
  },
  {
    tab: 'vault',
    label: 'settings.nav.vault',
    subpages: [
      sub('credentials', 'settings.subpages.vaultCredentials'),
      sub('sources', 'settings.subpages.vaultSources'),
    ],
  },
  {
    tab: 'config:memory',
    label: 'settings.sections.memory',
    subpages: [
      sub('persistent', 'settings.subpages.memoryPersistent'),
      sub('context', 'settings.subpages.memoryContext'),
    ],
  },
  {
    tab: 'config:voice',
    label: 'settings.sections.voice',
    subpages: [
      sub('conversation', 'settings.subpages.voiceConversation'),
      sub('transcription', 'settings.subpages.voiceTranscription'),
      sub('speech', 'settings.subpages.voiceSpeech'),
    ],
  },
  {
    tab: 'config:advanced',
    label: 'settings.sections.advanced',
    subpages: [
      sub('desktop', 'settings.subpages.advancedDesktop'),
      sub('runtime', 'settings.subpages.advancedRuntime'),
      sub('tools', 'settings.subpages.advancedTools'),
      sub('terminal', 'settings.subpages.advancedTerminal'),
      sub('output', 'settings.subpages.advancedOutput'),
    ],
  },
  {
    tab: 'notifications',
    label: 'settings.nav.notifications',
    subpages: [
      sub('alerts', 'settings.subpages.notificationAlerts'),
      sub('sounds', 'settings.subpages.notificationSounds'),
    ],
  },
  {
    tab: 'billing',
    label: 'features.settingsNavigation.accountPlan',
    subpages: [sub('overview', 'settings.subpages.billingOverview')],
  },
  {
    tab: 'providers',
    label: 'settings.nav.providers',
    subpages: [
      sub('accounts', 'settings.nav.providerAccounts'),
      sub('keys', 'settings.nav.providerApiKeys'),
      sub('custom-endpoints', 'settings.nav.providerCustomEndpoints'),
      sub('local', 'settings.nav.providerLocalModels'),
    ],
  },
  {
    tab: 'gateway',
    label: 'features.settingsNavigation.gateways',
    subpages: [
      sub('connection', 'settings.subpages.gatewayConnection'),
      sub('devices', 'settings.subpages.gatewayDevices'),
      sub('managed-updates', 'settings.subpages.gatewayManagedUpdates'),
    ],
  },
  { tab: 'web-access', label: 'settings.gateway.webAccess.title', subpages: [] },
  {
    tab: 'keybinds',
    label: 'settings.nav.keybinds',
    subpages: [
      sub('shortcuts', 'settings.subpages.keyboardShortcuts'),
      sub('hud-gesture', 'settings.subpages.hudGesture'),
      sub('screen-capture', 'settings.subpages.screenCapture'),
    ],
  },
  {
    tab: 'keys',
    label: 'settings.nav.apiKeys',
    subpages: [
      sub('tools', 'settings.nav.keysTools'),
      sub('settings', 'settings.nav.keysSettings'),
      sub('custom', 'settings.nav.keysCustom'),
    ],
  },
  {
    tab: 'sessions',
    label: 'features.settingsNavigation.sessions',
    subpages: [
      sub('archived', 'settings.subpages.archivedSessions'),
      sub('default-directory', 'settings.subpages.defaultDirectory'),
    ],
  },
  { tab: 'backup', label: 'settings.nav.backup', subpages: [] },
  { tab: 'plugins', label: 'settings.nav.plugins', subpages: [] },
  {
    tab: 'about',
    label: 'features.settingsNavigation.about',
    subpages: [
      sub('updates', 'settings.subpages.appUpdates'),
      sub('uninstall', 'settings.subpages.uninstall'),
    ],
  },
  { tab: 'usage', label: 'settings.nav.usage', subpages: [] },
  { tab: 'system', label: 'settings.nav.system', subpages: [] },
]

const BY_TAB: ReadonlyMap<SettingsTab, TabDef> = new Map(TABS.map(def => [def.tab, def]))

export const tabDef = (tab: SettingsTab): TabDef => {
  const def = BY_TAB.get(tab)
  if (def === undefined) throw new Error(`no settings tab ${tab}`)
  return def
}

/** The sub-page a link names, or the tab's first one. */
export const subpageOf = (def: TabDef, page: string | null): SubpageDef | null =>
  def.subpages.find(candidate => candidate.id === page) ?? def.subpages[0] ?? null

/** One row of the portal home: where it leads, its name and its one-line description. */
export interface HomeRow {
  readonly to: SettingsTab | 'docs'
  readonly label: MessageKey
  readonly description: MessageKey
  readonly icon: Icon
}

export interface HomeSection {
  readonly title: MessageKey
  readonly description: MessageKey
  readonly rows: readonly HomeRow[]
}

const row = (to: HomeRow['to'], label: MessageKey, description: MessageKey, icon: Icon): HomeRow => ({
  to,
  label,
  description,
  icon,
})

export const PORTAL_HOME: readonly HomeSection[] = [
  {
    title: 'features.settingsHome.sections.account.title',
    description: 'features.settingsHome.sections.account.description',
    rows: [
      row(
        'billing',
        'features.settingsNavigation.accountPlan',
        'features.settingsHome.rows.billing',
        IconUsers,
      ),
      row('usage', 'settings.nav.usage', 'features.settingsHome.rows.usage', IconChartBar),
      row(
        'sessions',
        'features.settingsNavigation.sessions',
        'features.settingsHome.rows.sessions',
        IconArchive,
      ),
    ],
  },
  {
    title: 'features.settingsHome.sections.models.title',
    description: 'features.settingsHome.sections.models.description',
    rows: [
      row(
        'config:model',
        'features.settingsHome.modelsRowLabel',
        'features.settingsHome.rows.models',
        IconCpu,
      ),
      row(
        'providers',
        'features.agentSettingsEditor.providers',
        'features.settingsHome.rows.providers',
        IconKey,
      ),
    ],
  },
  {
    title: 'features.settingsHome.sections.look.title',
    description: 'features.settingsHome.sections.look.description',
    rows: [
      row(
        'config:appearance',
        'settings.sections.appearance',
        'features.settingsHome.rows.appearance',
        IconPalette,
      ),
      row(
        'notifications',
        'settings.nav.notifications',
        'features.settingsHome.rows.notifications',
        IconBell,
      ),
      row('keybinds', 'settings.nav.keybinds', 'features.settingsHome.rows.keybinds', IconKeyboard),
    ],
  },
  {
    title: 'features.settingsHome.sections.computers.title',
    description: 'features.settingsHome.sections.computers.description',
    rows: [
      row(
        'gateway',
        'features.settingsNavigation.gateways',
        'features.settingsHome.rows.gateway',
        IconDeviceDesktop,
      ),
      row('system', 'settings.nav.system', 'features.settingsHome.rows.system', IconCpu),
    ],
  },
  {
    title: 'features.settingsHome.sections.help.title',
    description: 'features.settingsHome.sections.help.description',
    rows: [
      row('about', 'features.settingsNavigation.about', 'features.settingsHome.rows.about', IconInfoCircle),
      row('docs', 'catalog.documentation', 'features.settingsHome.rows.documentation', IconFileText),
      row('config:advanced', 'settings.sections.advanced', 'features.settingsHome.rows.advanced', IconTool),
    ],
  },
]
