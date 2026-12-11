/**
 * The settings map: every tab, its sub-pages, its names in each shell, and the portal home's
 * grouped list. Pure data; the two frames draw it. Labels are catalog keys, so a missing string
 * is a type error.
 */

import {
  IconArchive,
  IconBell,
  IconBolt,
  IconBox,
  IconBrain,
  IconChartBar,
  IconCircleLetterA,
  IconCloudUpload,
  IconCpu,
  IconDeviceDesktop,
  IconDownload,
  IconFileText,
  IconFolderOpen,
  IconGitFork,
  IconGlobe,
  IconInfoCircle,
  IconKey,
  IconKeyboard,
  IconLock,
  IconMessageCircle,
  IconMicrophone,
  IconNetwork,
  IconPalette,
  IconPaw,
  IconPhoto,
  IconSettings2,
  IconShieldLock,
  IconAdjustmentsHorizontal,
  IconTerminal2,
  IconTool,
  IconTrash,
  IconUsers,
  IconVolume2,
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
  readonly icon: Icon | 'account'
}

export interface TabDef {
  readonly tab: SettingsTab
  /** The classic nav's name, also the breadcrumb's middle step. */
  readonly label: Label
  readonly icon: Icon | 'extensions'
  readonly subpages: readonly SubpageDef[]
  /** A gap above the row in the classic nav (a new group). */
  readonly gapBefore?: boolean
  /** The portal page's H1 when it differs from `label`. */
  readonly portalTitle?: MessageKey
}

const sub = (id: string, label: MessageKey, icon: Icon | 'account'): SubpageDef => ({ id, label, icon })

/** The classic nav, top to bottom. */
export const CLASSIC_NAV: readonly TabDef[] = [
  {
    tab: 'config:model',
    label: 'settings.sections.model',
    icon: IconBox,
    portalTitle: 'features.settingsNavigation.models',
    subpages: [
      sub('main', 'settings.subpages.modelMain', IconBox),
      sub('auxiliary', 'settings.subpages.modelAuxiliary', IconCpu),
      sub('delegation', 'settings.subpages.advancedDelegation', IconGitFork),
      sub('moa', 'settings.subpages.modelMoa', IconUsers),
    ],
  },
  {
    tab: 'config:chat',
    label: 'settings.sections.chat',
    icon: IconMessageCircle,
    subpages: [
      sub('behavior', 'settings.subpages.chatBehavior', IconMessageCircle),
      sub('attachments', 'settings.subpages.chatAttachments', IconPhoto),
    ],
  },
  {
    tab: 'config:appearance',
    label: 'settings.sections.appearance',
    icon: IconPalette,
    subpages: [
      sub('general', 'settings.subpages.appearanceGeneral', IconSettings2),
      sub('theme', 'settings.subpages.appearanceTheme', IconPalette),
      sub('typography', 'settings.subpages.appearanceTypography', IconCircleLetterA),
      sub('window-layout', 'settings.subpages.appearanceWindowLayout', IconDeviceDesktop),
      sub('chat-display', 'settings.subpages.appearanceChatDisplay', IconMessageCircle),
      sub('pet', 'settings.subpages.appearancePet', IconPaw),
    ],
  },
  {
    tab: 'config:workspace',
    label: 'settings.sections.workspace',
    icon: IconDeviceDesktop,
    subpages: [
      sub('projects', 'settings.subpages.workspaceProjects', IconFolderOpen),
      sub('shell', 'settings.subpages.workspaceShell', IconTerminal2),
      sub('files', 'settings.subpages.workspaceFiles', IconFileText),
    ],
  },
  {
    tab: 'config:safety',
    label: 'settings.sections.safety',
    icon: IconLock,
    subpages: [
      sub('approvals', 'settings.subpages.safetyApprovals', IconShieldLock),
      sub('privacy', 'settings.subpages.safetyPrivacy', IconLock),
      sub('checkpoints', 'settings.subpages.safetyCheckpoints', IconArchive),
    ],
  },
  {
    tab: 'config:browser',
    label: { literal: 'Browser' },
    icon: IconGlobe,
    subpages: [
      sub('profile', 'settings.subpages.browserProfile', IconGlobe),
      sub('network', 'settings.subpages.browserNetwork', IconNetwork),
    ],
  },
  {
    tab: 'vault',
    label: 'settings.nav.vault',
    icon: IconShieldLock,
    subpages: [
      sub('credentials', 'settings.subpages.vaultCredentials', IconKey),
      sub('sources', 'settings.subpages.vaultSources', IconLock),
    ],
  },
  {
    tab: 'config:memory',
    label: 'settings.sections.memory',
    icon: IconBrain,
    subpages: [
      sub('persistent', 'settings.subpages.memoryPersistent', IconBrain),
      sub('context', 'settings.subpages.memoryContext', IconFileText),
    ],
  },
  {
    tab: 'config:voice',
    label: 'settings.sections.voice',
    icon: IconMicrophone,
    subpages: [
      sub('conversation', 'settings.subpages.voiceConversation', IconMicrophone),
      sub('transcription', 'settings.subpages.voiceTranscription', IconFileText),
      sub('speech', 'settings.subpages.voiceSpeech', IconVolume2),
    ],
  },
  {
    tab: 'config:advanced',
    label: 'settings.sections.advanced',
    icon: IconTool,
    subpages: [
      sub('desktop', 'settings.subpages.advancedDesktop', IconDeviceDesktop),
      sub('runtime', 'settings.subpages.advancedRuntime', IconCpu),
      sub('tools', 'settings.subpages.advancedTools', IconTool),
      sub('terminal', 'settings.subpages.advancedTerminal', IconTerminal2),
      sub('output', 'settings.subpages.advancedOutput', IconFileText),
    ],
  },
  {
    tab: 'notifications',
    label: 'settings.nav.notifications',
    icon: IconBell,
    subpages: [
      sub('alerts', 'settings.subpages.notificationAlerts', IconBell),
      sub('sounds', 'settings.subpages.notificationSounds', IconVolume2),
    ],
  },
  {
    tab: 'billing',
    label: 'settings.nav.billing',
    icon: IconChartBar,
    portalTitle: 'features.settingsNavigation.accountPlan',
    subpages: [sub('overview', 'settings.subpages.billingOverview', IconChartBar)],
  },
  {
    tab: 'providers',
    label: 'settings.nav.providers',
    icon: IconBolt,
    gapBefore: true,
    subpages: [
      sub('accounts', 'settings.nav.providerAccounts', 'account'),
      sub('keys', 'settings.nav.providerApiKeys', IconKey),
      sub('custom-endpoints', 'settings.nav.providerCustomEndpoints', IconGlobe),
    ],
  },
  {
    tab: 'gateway',
    label: 'settings.nav.gateway',
    icon: IconGlobe,
    portalTitle: 'features.settingsNavigation.gateways',
    subpages: [
      sub('connection', 'settings.subpages.gatewayConnection', IconDeviceDesktop),
      sub('devices', 'settings.subpages.gatewayDevices', IconNetwork),
      sub('managed-updates', 'settings.subpages.gatewayManagedUpdates', IconDownload),
    ],
  },
  { tab: 'web-access', label: 'settings.gateway.webAccess.title', icon: IconNetwork, subpages: [] },
  {
    tab: 'keybinds',
    label: 'settings.nav.keybinds',
    icon: IconKeyboard,
    subpages: [
      sub('shortcuts', 'settings.subpages.keyboardShortcuts', IconKeyboard),
      sub('hud-gesture', 'settings.subpages.hudGesture', IconKeyboard),
      sub('screen-capture', 'settings.subpages.screenCapture', IconPhoto),
    ],
  },
  {
    tab: 'keys',
    label: 'settings.nav.apiKeys',
    icon: IconKey,
    subpages: [
      sub('tools', 'settings.nav.keysTools', IconTool),
      sub('settings', 'settings.nav.keysSettings', IconSettings2),
      sub('custom', 'settings.nav.keysCustom', IconAdjustmentsHorizontal),
    ],
  },
  {
    tab: 'sessions',
    label: 'settings.nav.sessions',
    icon: IconArchive,
    portalTitle: 'features.settingsNavigation.sessions',
    subpages: [
      sub('archived', 'settings.subpages.archivedSessions', IconArchive),
      sub('default-directory', 'settings.subpages.defaultDirectory', IconFolderOpen),
    ],
  },
  { tab: 'backup', label: 'settings.nav.backup', icon: IconCloudUpload, subpages: [] },
  { tab: 'plugins', label: 'settings.nav.plugins', icon: 'extensions', gapBefore: true, subpages: [] },
  {
    tab: 'about',
    label: 'settings.nav.about',
    icon: IconInfoCircle,
    gapBefore: true,
    portalTitle: 'features.settingsNavigation.about',
    subpages: [
      sub('updates', 'settings.subpages.appUpdates', IconDownload),
      sub('uninstall', 'settings.subpages.uninstall', IconTrash),
    ],
  },
]

/** Tabs reachable only from the portal (the classic shell keeps them in the Command Center). */
const PORTAL_ONLY: readonly TabDef[] = [
  { tab: 'usage', label: 'settings.nav.usage', icon: IconChartBar, subpages: [] },
  { tab: 'system', label: 'settings.nav.system', icon: IconCpu, subpages: [] },
]

const BY_TAB: ReadonlyMap<SettingsTab, TabDef> = new Map(
  [...CLASSIC_NAV, ...PORTAL_ONLY].map(def => [def.tab, def]),
)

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
