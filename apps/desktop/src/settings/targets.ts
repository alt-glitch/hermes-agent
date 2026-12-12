/** Stable ids shared by saved links, palette results and their owning controls. */
import type { MessageKey } from '../i18n/types'

const field = (label: MessageKey, ...keywords: string[]) => ({ label, keywords })

export const APPEARANCE_FIELDS = {
  'appearance.language': field('language.label', 'locale'),
  'appearance.interface-mode': field('interfaceMode.title', 'simple', 'advanced', 'interface mode'),
  'appearance.theme': field('features.appearanceTheme.colorMode.title', 'dark', 'light'),
  'appearance.sidebar-style': field('features.appearanceTheme.sidebarView', 'cards', 'slim', 'rows'),
  'appearance.artwork': field('features.appearanceOverview.artwork', 'background', 'backdrop'),
  'appearance.tips': field('features.appearanceOverview.tips', 'tips', 'guided tours'),
  'appearance.intro-splash': field('settings.appearance.introSplashTitle', 'welcome screen'),
  'appearance.model-pricing': field('settings.appearance.modelPricingTitle', 'cost', 'price'),
  'appearance.hide-thread-timeline': field('settings.appearance.hideThreadTimelineTitle', 'timeline'),
  'appearance.resume-last-session': field(
    'settings.appearance.resumeLastSessionTitle',
    'resume last session',
  ),
  'appearance.chat-text-scale': field('features.appearanceOverview.size', 'chat text size'),
  'appearance.ui-scale': field('settings.appearance.uiScaleTitle', 'zoom', 'interface scale'),
  'appearance.chat-font': field('settings.appearance.chatFontTitle', 'typeface'),
  'appearance.terminal-font': field('settings.appearance.terminalFontTitle', 'monospace'),
  'appearance.tab-strip': field('keybinds.actions.view.toggleTabStrip', 'tabs', 'tab bar'),
  'appearance.reasoning-collapsed': field('settings.appearance.reasoningCollapsedTitle', 'reasoning'),
  'appearance.text-direction': field('settings.appearance.textDirectionTitle', 'rtl', 'ltr'),
}

export type SettingId = keyof typeof APPEARANCE_FIELDS

export const appearanceField = (value: string | undefined): SettingId | undefined => {
  if (value === 'appearance.tours') return 'appearance.tips'
  return value && Object.hasOwn(APPEARANCE_FIELDS, value) ? (value as SettingId) : undefined
}
