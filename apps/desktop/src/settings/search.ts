/**
 * A settings page's own search: every row the page draws, as data (its name, its line, the words
 * a user might type for it, the sub-page it lives on), and one ranking over them. Main filters
 * within the page and groups the hits by sub-page; a hit opens the sub-page. The words are main's
 * (`settings-manifest.ts`), so a search that found a row there finds it here.
 */

import type { Translator } from '../i18n/load'
import type { MessageKey } from '../i18n/types'
import { say, subpageOf, tabDef, type Label, type SubpageDef } from './catalog'
import { fieldDescription, fieldLabel, type RowDef } from './fields'
import type { SettingsTab } from './tabs'

type Shell = 'portal' | 'classic'

interface Copy {
  readonly label: Label
  readonly description?: Label
}

/** One row a page draws, before its words are looked up. */
export interface SearchRow {
  readonly id: string
  readonly subpage: string
  readonly keywords: readonly string[]
  readonly copy: Copy
  /** The portal's own words for the row; its classic name is then a keyword too. */
  readonly portal?: Copy
  /** Only one shell draws the row. */
  readonly only?: Shell
}

export interface SearchEntry {
  readonly id: string
  readonly label: string
  readonly description: string
  readonly keywords: readonly string[]
  /** The sub-page's name: the group the hit is listed under. */
  readonly context: string
  readonly page: SubpageDef | null
}

const words = (t: Translator, copy: Copy): { label: string; description: string } => ({
  label: say(t, copy.label),
  description: copy.description === undefined ? '' : say(t, copy.description),
})

/** The rows `shell` draws, in the words of `t`. */
export const searchEntries = (
  t: Translator,
  shell: Shell,
  tab: SettingsTab,
  rows: readonly SearchRow[],
): SearchEntry[] => {
  const def = tabDef(tab)
  return rows.flatMap(row => {
    if (row.only !== undefined && row.only !== shell) return []
    const page = subpageOf(def, row.subpage)
    const own = shell === 'portal' && row.portal !== undefined ? row.portal : row.copy
    const extra = own === row.copy ? [] : [say(t, row.copy.label)]
    return [
      {
        id: row.id,
        ...words(t, own),
        keywords: [...row.keywords, ...extra],
        context: page === null ? say(t, def.label) : t.t(page.label),
        page,
      },
    ]
  })
}

/** Config fields as hits, under the sub-page that draws them (main's `buildConfigSearchEntries`). */
export const fieldEntries = (
  t: Translator,
  tab: SettingsTab,
  pages: Readonly<Record<string, readonly RowDef[]>>,
): SearchEntry[] => {
  const def = tabDef(tab)
  const section = say(t, def.label)
  return Object.entries(pages).flatMap(([id, rows]) => {
    const page = subpageOf(def, id)
    return rows.flatMap(row =>
      row.kind === 'custom'
        ? []
        : [
            {
              id: `config-field:${row.key}`,
              label: fieldLabel(t, row),
              description: fieldDescription(t, row) ?? '',
              keywords: ['settings', tab.replace('config:', ''), section, row.key],
              context: page === null ? section : t.t(page.label),
              page,
            },
          ],
    )
  })
}

const fold = (text: string): string => text.trim().toLowerCase()

/** Main's ranking: every word must appear somewhere; the name counts most, then the group. */
const score = (entry: SearchEntry, query: string): number => {
  const needle = fold(query)
  if (needle === '') return 0
  const label = fold(entry.label)
  const context = fold(entry.context)
  const haystack = fold([entry.label, entry.context, entry.description, ...entry.keywords].join(' '))
  const terms = needle.split(/\s+/).filter(term => term !== '')
  if (!terms.every(term => haystack.includes(term))) return 0
  if (label === needle) return 100
  if (label.startsWith(needle)) return 90
  if (label.includes(needle)) return 80
  if (context.includes(needle)) return 70
  if (terms.every(term => label.includes(term) || context.includes(term))) return 60
  return 50
}

/** The hits for `query`, best first; rows that score the same keep the page's order. */
export const rankEntries = (entries: readonly SearchEntry[], query: string): SearchEntry[] =>
  entries
    .map((entry, index) => ({ entry, index, score: score(entry, query) }))
    .filter(hit => hit.score > 0)
    .toSorted((a, b) => b.score - a.score || a.index - b.index)
    .map(hit => hit.entry)

const k = (key: MessageKey): Label => key
const row = (
  id: string,
  subpage: string,
  keywords: readonly string[],
  copy: Copy,
  extra: Partial<Pick<SearchRow, 'portal' | 'only'>> = {},
): SearchRow => ({ id, subpage, keywords, copy, ...extra })

/**
 * Appearance, in main's manifest order. `translucency` is listed only where the machine can show
 * it (the caller drops it otherwise).
 */
export const APPEARANCE_SEARCH: readonly SearchRow[] = [
  row('appearance.language', 'general', ['locale'], {
    label: k('language.label'),
    description: k('language.description'),
  }),
  row(
    'appearance.intro-splash',
    'general',
    ['splash', 'intro', 'welcome', 'screen', 'wordmark', 'empty chat', 'new chat'],
    {
      label: k('settings.appearance.introSplashTitle'),
      description: k('settings.appearance.introSplashDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.welcome.title'),
        description: k('features.appearanceAdvanced.welcome.description'),
      },
    },
  ),
  row(
    'appearance.model-pricing',
    'general',
    ['price', 'cost', 'tokens', 'model picker', 'cache'],
    {
      label: k('settings.appearance.modelPricingTitle'),
      description: k('settings.appearance.modelPricingDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.pricing.title'),
        description: k('features.appearanceAdvanced.pricing.description'),
      },
    },
  ),
  row(
    'appearance.resume-last-session',
    'general',
    ['resume', 'reopen', 'launch', 'startup', 'last chat', 'session'],
    {
      label: k('settings.appearance.resumeLastSessionTitle'),
      description: k('settings.appearance.resumeLastSessionDesc'),
    },
  ),
  row(
    'appearance.tips',
    'general',
    ['tips', 'hints', 'coach marks', 'onboarding', 'help', 'guided', 'tours', 'tips & guided tours'],
    { label: k('settings.appearance.tipsTitle'), description: k('settings.appearance.tipsDesc') },
  ),
  row(
    'appearance.tours',
    'general',
    ['tour', 'tours', 'walkthrough', 'guide', 'guided', 'onboarding', 'help', 'tips', 'tips & guided tours'],
    { label: k('settings.appearance.toursTitle'), description: k('settings.appearance.toursDesc') },
  ),
  row('appearance.theme', 'theme', ['color mode', 'skin', 'light', 'dark'], {
    label: k('settings.appearance.themeTitle'),
    description: k('settings.appearance.themeDesc'),
  }),
  row(
    'appearance.ui-scale',
    'typography',
    ['zoom', 'size', 'ui scale', 'interface scale', 'interface', 'ui'],
    // The classic line is a formatter (the current percentage): main leaves it to the row.
    { label: k('settings.appearance.uiScaleTitle') },
    {
      portal: {
        label: k('features.appearanceAdvanced.interfaceScale.title'),
        description: k('features.appearanceAdvanced.interfaceScale.description'),
      },
    },
  ),
  row(
    'appearance.chat-text-scale',
    'typography',
    ['chat', 'text', 'font', 'size', 'scale', 'zoom', 'text size'],
    {
      label: k('settings.appearance.chatTextScaleTitle'),
      description: k('settings.appearance.chatTextScaleDesc'),
    },
    {
      portal: {
        label: k('features.appearanceOverview.size'),
        description: k('features.appearanceOverview.sizeDescription'),
      },
    },
  ),
  row('appearance.chat-font', 'typography', ['font', 'typeface', 'family', 'text'], {
    label: k('settings.appearance.chatFontTitle'),
    description: k('settings.appearance.chatFontDesc'),
  }),
  row('appearance.terminal-font', 'typography', ['font', 'monospace', 'nerd font', 'glyphs', 'shell'], {
    label: k('settings.appearance.terminalFontTitle'),
    description: k('settings.appearance.terminalFontDesc'),
  }),
  row(
    'appearance.simplified-agents',
    'general',
    ['redesign', 'interface', 'classic', 'layout', 'agents', 'sidebar', 'bots'],
    { label: k('simplifiedAgents.title'), description: k('simplifiedAgents.description') },
  ),
  row(
    'appearance.interface-mode',
    'window-layout',
    [
      'simple',
      'advanced',
      'mode',
      'interface',
      'interface mode',
      'simple mode',
      'advanced mode',
      'switch to simple mode',
      'switch to advanced mode',
      'turn on simple mode',
      'turn off simple mode',
      'chrome',
      'minimal',
      'focus',
      'layout',
    ],
    { label: k('interfaceMode.title'), description: k('interfaceMode.hint') },
  ),
  row(
    'appearance.session-density',
    'window-layout',
    ['sidebar', 'sessions', 'session', 'list', 'session list density', 'compact', 'comfortable', 'density'],
    {
      label: k('settings.appearance.sessionDensityTitle'),
      description: k('settings.appearance.sessionDensityDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.density.title'),
        description: k('features.appearanceAdvanced.density.description'),
      },
    },
  ),
  row(
    'appearance.tab-strip',
    'window-layout',
    ['tabs', 'tab bar', 'strip'],
    { label: k('settings.appearance.tabStripTitle'), description: k('settings.appearance.tabStripDesc') },
    { only: 'classic' },
  ),
  row(
    'appearance.app-actions',
    'window-layout',
    ['titlebar', 'settings gear', 'layout', 'HUD', 'left', 'right', 'tabs'],
    { label: k('settings.appearance.appActionsTitle'), description: k('settings.appearance.appActionsDesc') },
    { only: 'classic' },
  ),
  row('appearance.translucency', 'window-layout', ['opacity', 'transparent', 'glass', 'blur'], {
    label: k('settings.appearance.translucencyTitle'),
    description: k('settings.appearance.translucencyDesc'),
  }),
  row('appearance.backdrop', 'window-layout', ['background', 'blur'], {
    label: k('settings.appearance.backdropTitle'),
    description: k('settings.appearance.backdropDesc'),
  }),
  row(
    'appearance.file-browser',
    'window-layout',
    ['file browser', 'files', 'file tree', 'explorer', 'right sidebar', 'panel', 'startup'],
    {
      label: k('settings.appearance.fileBrowserTitle'),
      description: k('settings.appearance.fileBrowserDesc'),
    },
  ),
  row(
    'appearance.composer-popout',
    'window-layout',
    ['composer', 'floating', 'drag', 'popout', 'pop out', 'dock', 'lock', 'peel', 'input'],
    {
      label: k('settings.appearance.composerPopoutTitle'),
      description: k('settings.appearance.composerPopoutDesc'),
    },
  ),
  row(
    'appearance.user-bubble',
    'chat-display',
    ['user', 'opacity', 'transparent', 'transparency', 'message', 'bubble'],
    { label: k('settings.appearance.userBubbleTitle'), description: k('settings.appearance.userBubbleDesc') },
    {
      portal: {
        label: k('features.appearanceAdvanced.bubble.title'),
        description: k('features.appearanceAdvanced.bubble.description'),
      },
    },
  ),
  row(
    'appearance.text-direction',
    'chat-display',
    ['rtl', 'ltr', 'right to left', 'left to right', 'bidi', 'arabic', 'hebrew', 'persian', 'align'],
    {
      label: k('settings.appearance.textDirectionTitle'),
      description: k('settings.appearance.textDirectionDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.textDirection.title'),
        description: k('features.appearanceAdvanced.textDirection.description'),
      },
    },
  ),
  row(
    'appearance.hide-thread-timeline',
    'chat-display',
    ['thread', 'conversation', 'timeline', 'bars', 'rail', 'navigation', 'hide'],
    {
      label: k('settings.appearance.hideThreadTimelineTitle'),
      description: k('settings.appearance.hideThreadTimelineDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.timeline.title'),
        description: k('features.appearanceAdvanced.timeline.description'),
      },
    },
  ),
  row(
    'appearance.reactions',
    'chat-display',
    ['emoji', 'tapback', 'react', 'reactions'],
    { label: k('settings.appearance.reactionsTitle'), description: k('settings.appearance.reactionsDesc') },
    {
      portal: {
        label: k('features.appearanceAdvanced.reactions.title'),
        description: k('features.appearanceAdvanced.reactions.description'),
      },
    },
  ),
  row(
    'appearance.vibe-hearts',
    'chat-display',
    ['hearts', 'vibe', 'celebrate', 'confetti', 'fun'],
    { label: k('settings.appearance.vibeHeartsTitle'), description: k('settings.appearance.vibeHeartsDesc') },
    { only: 'classic' },
  ),
  row(
    'appearance.tool-view',
    'chat-display',
    ['tool display', 'tool call display', 'tool calls', 'tools', 'technical'],
    { label: k('settings.appearance.toolViewTitle'), description: k('settings.appearance.toolViewDesc') },
    {
      portal: {
        label: k('features.appearanceAdvanced.toolCalls.title'),
        description: k('features.appearanceAdvanced.toolCalls.description'),
      },
    },
  ),
  row(
    'appearance.hide-code-diffs',
    'chat-display',
    ['code', 'diff', 'patch', 'file edits', 'inline', 'added', 'removed'],
    {
      label: k('settings.appearance.hideCodeDiffsTitle'),
      description: k('settings.appearance.hideCodeDiffsDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.hideCodeDiffs.title'),
        description: k('features.appearanceAdvanced.hideCodeDiffs.description'),
      },
    },
  ),
  row(
    'appearance.reasoning-collapsed',
    'chat-display',
    ['thinking', 'reasoning', 'collapse', 'expand', 'chain of thought', 'by default'],
    {
      label: k('settings.appearance.reasoningCollapsedTitle'),
      description: k('settings.appearance.reasoningCollapsedDesc'),
    },
    {
      portal: {
        label: k('features.appearanceAdvanced.collapseThinking.title'),
        description: k('features.appearanceAdvanced.collapseThinking.description'),
      },
    },
  ),
  row(
    'appearance.embeds',
    'chat-display',
    [
      'external content',
      'privacy',
      'inline embeds',
      'inline',
      'embeds',
      'link previews',
      'links',
      'previews',
    ],
    { label: k('settings.appearance.embedsTitle'), description: k('settings.appearance.embedsDesc') },
    {
      portal: {
        label: k('features.appearanceAdvanced.linkPreviews.title'),
        description: k('features.appearanceAdvanced.linkPreviews.description'),
      },
    },
  ),
  row(
    'appearance.reading-width',
    'window-layout',
    ['reading', 'width', 'comfortable', 'wide', 'full', 'column', 'chat', 'layout', 'measure'],
    {
      label: k('features.appearanceAdvanced.readingWidth.title'),
      description: k('features.appearanceAdvanced.readingWidth.description'),
    },
    { only: 'portal' },
  ),
  row(
    'appearance.sidebar-style',
    'general',
    ['sidebar', 'view', 'default', 'compact', 'extra compact', 'dense', 'agents', 'cramped', 'layout'],
    {
      label: k('features.appearanceTheme.sidebarView'),
      description: k('features.appearanceTheme.sidebarViews.cards.description'),
    },
    { only: 'portal' },
  ),
  row(
    'appearance.artwork',
    'general',
    ['artwork', 'art', 'background', 'wallpaper', 'canvas', 'visual', 'paint'],
    {
      label: k('features.appearanceOverview.artwork'),
      description: k('features.appearanceOverview.artworkDescription'),
    },
    { only: 'portal' },
  ),
  row('appearance.pet', 'pet', ['pet', 'mascot', 'petdex', 'companion', 'buddy'], {
    label: k('settings.appearance.pet.chooseTitle'),
    description: k('settings.appearance.pet.chooseDesc'),
  }),
]

/** The Advanced page's own rows (its config fields are listed from the rows it draws). */
export const ADVANCED_SEARCH: readonly SearchRow[] = [
  row(
    'advanced.keep-awake',
    'desktop',
    ['sleep', 'awake', 'caffeinate', 'idle', 'overnight', 'power', 'while working', 'turn'],
    { label: k('settings.config.keepAwakeTitle'), description: k('settings.config.keepAwakeDesc') },
  ),
  row('advanced.disable-f12', 'desktop', ['devtools', 'developer tools', 'f12', 'inspector', 'debug'], {
    label: k('settings.config.disableF12Title'),
    description: k('settings.config.disableF12Desc'),
  }),
  row(
    'advanced.quick-entry',
    'desktop',
    ['quick entry', 'global shortcut', 'spotlight', 'summon', 'prompt anywhere'],
    { label: k('settings.quickEntry.enabledTitle'), description: k('settings.quickEntry.enabledDesc') },
  ),
  row('advanced.quick-entry-shortcut', 'desktop', ['quick entry', 'shortcut', 'hotkey', 'keybind', 'chord'], {
    label: k('settings.quickEntry.shortcutTitle'),
    description: k('settings.quickEntry.shortcutDesc'),
  }),
]
