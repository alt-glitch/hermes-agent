/** Stable ids shared by saved links, palette results and their owning controls. */
import type { MessageKey } from '../i18n/types'
import { COMMON, MORE, type Kind } from '../notify/preferences'
import type { SettingsTab } from './tabs'

const onPage =
  (view: SettingsTab, page: string) =>
  <Id extends string>(id: Id, label: MessageKey, ...keywords: string[]) => ({
    id,
    view,
    page,
    label,
    keywords,
  })

const appearance = onPage('config:appearance', 'general')
const desktop = onPage('config:advanced', 'desktop')
const alerts = onPage('notifications', 'alerts')
const sounds = onPage('notifications', 'sounds')

export const notificationField = (kind: Kind) =>
  `notifications.kind-${kind.replace(/[A-Z]/g, upper => '-' + upper.toLowerCase())}` as const

export const SETTING_FIELDS = [
  appearance('appearance.language', 'language.label', 'locale'),
  appearance('appearance.interface-mode', 'interfaceMode.title', 'simple', 'advanced', 'interface mode'),
  appearance('appearance.theme', 'features.appearanceTheme.colorMode.title', 'dark', 'light'),
  appearance('appearance.sidebar-style', 'features.appearanceTheme.sidebarView', 'cards', 'slim', 'rows'),
  appearance('appearance.artwork', 'features.appearanceOverview.artwork', 'background', 'backdrop'),
  appearance('appearance.tips', 'features.appearanceOverview.tips', 'tips', 'guided tours'),
  appearance('appearance.intro-splash', 'settings.appearance.introSplashTitle', 'welcome screen'),
  appearance('appearance.model-pricing', 'settings.appearance.modelPricingTitle', 'cost', 'price'),
  appearance('appearance.hide-thread-timeline', 'settings.appearance.hideThreadTimelineTitle', 'timeline'),
  appearance(
    'appearance.resume-last-session',
    'settings.appearance.resumeLastSessionTitle',
    'resume last session',
  ),
  appearance('appearance.chat-text-scale', 'features.appearanceOverview.size', 'chat text size'),
  appearance('appearance.ui-scale', 'settings.appearance.uiScaleTitle', 'zoom', 'interface scale'),
  appearance('appearance.chat-font', 'settings.appearance.chatFontTitle', 'typeface'),
  appearance('appearance.terminal-font', 'settings.appearance.terminalFontTitle', 'monospace'),
  appearance('appearance.tab-strip', 'keybinds.actions.view.toggleTabStrip', 'tabs', 'tab bar'),
  appearance('appearance.reasoning-collapsed', 'settings.appearance.reasoningCollapsedTitle', 'reasoning'),
  appearance('appearance.text-direction', 'settings.appearance.textDirectionTitle', 'rtl', 'ltr'),
  appearance(
    'appearance.minimize-to-tray',
    'settings.config.minimizeToTrayTitle',
    'tray',
    'background',
    'minimize',
    'dock',
    'taskbar',
    'menu bar',
  ),
  appearance('appearance.embeds', 'settings.appearance.embedsTitle', 'media', 'previews', 'external content'),
  onPage('config:appearance', 'pet')(
    'appearance.pet',
    'settings.appearance.pet.chooseTitle',
    'mascot',
    'companion',
  ),
  desktop('advanced.keep-awake', 'settings.config.keepAwakeTitle', 'sleep', 'power', 'idle', 'caffeinate'),
  desktop('advanced.disable-f12', 'settings.config.disableF12Title', 'devtools', 'inspector', 'debug'),
  desktop('advanced.external-links', 'settings.config.alwaysExternalLinksTitle', 'browser', 'open links'),
  desktop(
    'advanced.quick-entry',
    'settings.quickEntry.enabledTitle',
    'global shortcut',
    'spotlight',
    'summon',
  ),
  desktop('advanced.quick-entry-shortcut', 'settings.quickEntry.shortcutTitle', 'hotkey', 'keybind', 'chord'),
  alerts('notifications.enable-all', 'settings.notifications.enableAll', 'alerts'),
  ...[...COMMON, ...MORE].map(kind =>
    alerts(notificationField(kind), `settings.notifications.kinds.${kind}.label`, kind),
  ),
  sounds('notifications.mute-sounds', 'settings.notifications.muteSoundsTitle', 'silent', 'quiet'),
  sounds(
    'notifications.completion-sound',
    'features.settingsPages.notifications.completionSound',
    'chime',
    'tone',
  ),
  onPage('sessions', 'archived')(
    'sessions.auto-archive',
    'settings.sessions.autoArchiveTitle',
    'history',
    'retention',
  ),
  onPage('gateway', 'connection')(
    'gateway.diagnostics',
    'settings.gateway.diagnostics',
    'logs',
    'troubleshoot',
  ),
]

type SettingField = (typeof SETTING_FIELDS)[number]
export type SettingId = SettingField['id']

const byId = new Map<string, SettingField>(SETTING_FIELDS.map(field => [field.id, field]))

export const settingField = (value: string | undefined): SettingField | undefined =>
  byId.get(value === 'appearance.tours' ? 'appearance.tips' : (value ?? ''))
