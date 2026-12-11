/**
 * Appearance's sub-pages in the classic shell: Theme, Typography, Window & layout, Chat display
 * and Pet. Each row is stored where main stores it, so a choice made in either build is the
 * other's too: the colour mode and the display switches are machine UI preferences (`prefs.*`,
 * main's localStorage keys and value spellings), the window scale is main's zoom
 * (`settings.zoomLevel`, factor 1.2^level), and the two fonts are the agent's config
 * (`desktop.font_family`, `terminal.font_family`).
 */

import { IconDeviceDesktop, IconMoon, IconSearch, IconSun } from '@tabler/icons-react'
import { useState, type ReactNode } from 'react'

import { useServices } from '../../app/services'
import type { MessageKey } from '../../i18n/types'
import { Toggle } from '../controls'
import { useConfigValue } from '../fields'
import { useDesktopSettings, usePrefFlag, usePrefText } from '../machine'
import { SettingRow } from '../row'
import './appearance-pages.css'

const THEME_KEY = 'hermes-desktop-mode-v1'
const SCALE_KEY = 'hermes.desktop.chat-text-scale.v1'
const MODE_KEY = 'hermes.desktop.interfaceMode.v1'
const DENSITY_KEY = 'hermes.desktop.sessionListDensity'
const TAB_STRIP_KEY = 'hermes.desktop.tabStripDefault'
const APP_ACTIONS_KEY = 'hermes.desktop.titlebarAppActions'
const BACKDROP_KEY = 'hermes.desktop.backdrop.v1'
const FILE_BROWSER_KEY = 'hermes.desktop.fileBrowserOpen'
const POPOUT_KEY = 'hermes.desktop.composerPopout.gesturesEnabled'
const BUBBLE_KEY = 'hermes.desktop.user-bubble-transparency.v1'
const DIRECTION_KEY = 'hermes.desktop.textDirection'
const TIMELINE_KEY = 'hermes.desktop.hideThreadTimeline'
const REACTIONS_KEY = 'hermes.desktop.reactions.v1'
const HEARTS_KEY = 'hermes.desktop.vibeHearts.v1'
const TECHNICAL_KEY = 'hermes.desktop.toolView.technical'
const DIFFS_KEY = 'hermes.desktop.toolView.hideCodeDiffs'
const REASONING_KEY = 'hermes.desktop.reasoning.collapsedByDefault'
const EMBEDS_KEY = 'hermes.desktop.embed-mode'

const SCALES = [0.9, 1, 1.1, 1.25, 1.5, 1.75] as const
const ZOOM_BASE = 1.2

/** Main's zoom: a percentage is Chromium's level log1.2(percent / 100). */
const levelOf = (scale: number): number => Math.log(scale) / Math.log(ZOOM_BASE)
const percentOf = (level: number): number => Math.round(ZOOM_BASE ** level * 100)

/** Families users ask for by name (main's suggestions, `themes/chat-font.ts`). */
const CHAT_FONTS = [
  'OpenDyslexic',
  'Atkinson Hyperlegible',
  'Lexend',
  'Inter',
  'IBM Plex Sans',
  'Source Sans 3',
  'Noto Sans',
  'Segoe UI',
  'SF Pro Text',
] as const
const TERMINAL_FONTS = [
  'JetBrains Mono',
  'Cascadia Code',
  'Fira Code',
  'MesloLGS NF',
  'Hack Nerd Font',
] as const

/** The palettes main ships (`themes/presets.ts`), by their own names. Only Nous is drawn here. */
const PALETTES = [
  ['nous', 'Nous', 'GitHub chrome, Nous blue accent'],
  ['github', 'GitHub', 'GitHub Light Default and Dark Default'],
  ['catppuccin', 'Catppuccin', 'Soothing pastels — Latte and Mocha'],
  ['everforest', 'Everforest', 'Warm, low-contrast forest greens'],
  ['solarized', 'Solarized', 'Fixed-contrast light and dark'],
  ['nous-alt', 'Nous Alt', 'Glass neutrals, cream on mission-blue'],
  ['classic', 'Classic Hermes', "Gold on navy, the CLI's original look"],
  ['midnight', 'Midnight', 'Deep blue-violet with cool accents'],
  ['ember', 'Ember', 'Warm crimson and bronze — forge vibes'],
  ['mono', 'Mono', 'Clean grayscale — minimal and focused'],
  ['noir', 'Noir', 'Pure black and graphite — a true neutral, zero tint'],
  ['slate', 'Slate', 'Cool slate blue — focused developer theme'],
  ['cyberpunk', 'Cyberpunk', 'Neon green on black — matrix terminal'],
] as const

/** Main's sentence under the gallery (not in the catalog). */
const PROFILE_NOTE = 'Saved for the default profile — each profile keeps its own theme.'

interface Segment {
  readonly id: string
  readonly label: string
  readonly icon?: ReactNode
}

const Segments = ({
  segments,
  value,
  onChange,
  disabled,
}: {
  readonly segments: readonly Segment[]
  readonly value: string
  readonly onChange: (next: string) => void
  readonly disabled?: boolean
}) => (
  <div className="s-segments">
    {segments.map(segment => (
      <button
        aria-pressed={value === segment.id}
        className="s-segment"
        disabled={disabled}
        key={segment.id}
        onClick={() => onChange(segment.id)}
        type="button"
      >
        {segment.icon}
        {segment.label}
      </button>
    ))}
  </div>
)

/** `waiting`: the renderer does not draw what the row changes yet, so it is shown, not offered. */
interface PrefRow {
  readonly prefKey: string
  readonly title: MessageKey
  readonly description: MessageKey
  readonly waiting?: boolean
}

const PrefSwitch = ({
  prefKey,
  fallback,
  title,
  description,
  waiting,
}: PrefRow & { readonly fallback: boolean }) => {
  const { t } = useServices()
  const [on, set] = usePrefFlag(prefKey, fallback)
  const label = t.t(title)
  return (
    <SettingRow
      control={<Toggle checked={on} disabled={waiting === true} label={label} onChange={set} />}
      description={t.t(description)}
      kind="switch"
      label={label}
    />
  )
}

/** A switch main stores as a word (`on`/`off`) rather than `true`/`false`. */
const WordSwitch = ({
  prefKey,
  fallback,
  title,
  description,
  waiting,
}: PrefRow & { readonly fallback: boolean }) => {
  const { t } = useServices()
  const [raw, set] = usePrefText(prefKey, fallback ? 'on' : 'off')
  const label = t.t(title)
  return (
    <SettingRow
      control={
        <Toggle
          checked={raw === 'on'}
          disabled={waiting === true}
          label={label}
          onChange={next => set(next ? 'on' : 'off')}
        />
      }
      description={t.t(description)}
      kind="switch"
      label={label}
    />
  )
}

const PrefChoice = ({
  prefKey,
  fallback,
  title,
  description,
  segments,
  waiting,
}: PrefRow & { readonly fallback: string; readonly segments: readonly Segment[] }) => {
  const { t } = useServices()
  const [value, set] = usePrefText(prefKey, fallback)
  return (
    <SettingRow
      control={<Segments disabled={waiting === true} onChange={set} segments={segments} value={value} />}
      description={t.t(description)}
      label={t.t(title)}
    />
  )
}

// ---- Theme ----

const ThemePage = () => {
  const { t } = useServices()
  const [mode, setMode] = usePrefText(THEME_KEY, 'light')
  const [query, setQuery] = useState('')
  const needle = query.trim().toLowerCase()
  const shown = PALETTES.filter(
    ([, name, description]) =>
      needle === '' || name.toLowerCase().includes(needle) || description.toLowerCase().includes(needle),
  )
  const placeholder = t.t('settings.appearance.themeSearchPlaceholder')
  return (
    <div className="s-theme">
      <div className="s-theme-head">
        <div className="s-row-title">
          <span>{t.t('settings.appearance.themeTitle')}</span>
        </div>
        <Segments
          onChange={setMode}
          segments={[
            { id: 'light', label: t.t('settings.modeOptions.light.label'), icon: <IconSun size={12} /> },
            { id: 'dark', label: t.t('settings.modeOptions.dark.label'), icon: <IconMoon size={12} /> },
            {
              id: 'system',
              label: t.t('settings.modeOptions.system.label'),
              icon: <IconDeviceDesktop size={12} />,
            },
          ]}
          value={mode === 'light' || mode === 'dark' ? mode : 'system'}
        />
      </div>
      <div className="s-row-desc s-theme-desc-line">{t.t('settings.appearance.themeDesc')}</div>
      <label className="s-theme-search">
        <IconSearch size={12} />
        <input
          aria-label={placeholder}
          onChange={event => setQuery(event.target.value)}
          placeholder={placeholder}
          type="text"
          value={query}
        />
      </label>
      <div className="s-theme-grid">
        {shown.map(([id, name, description]) => (
          // The other palettes wait on their token sets (desktop-ui): drawn, not offered.
          <button
            className="s-theme-card"
            data-active={id === 'nous' || undefined}
            disabled={id !== 'nous'}
            key={id}
            type="button"
          >
            <span aria-hidden className="s-theme-preview" data-palette={id}>
              <span className="s-theme-rail" />
              <span className="s-theme-stage">
                <span className="s-theme-bar" />
                <span className="s-theme-bar" data-short />
                <span className="s-theme-pill" />
              </span>
            </span>
            <span className="s-theme-name">{name}</span>
            <span className="s-theme-desc">{description}</span>
          </button>
        ))}
      </div>
      <p className="s-note">{PROFILE_NOTE}</p>
    </div>
  )
}

// ---- Typography ----

const ScaleRow = ({
  title,
  description,
  value,
  onChange,
  waiting,
}: {
  readonly title: string
  readonly description: string
  readonly value: number | null
  readonly onChange: (scale: number) => void
  readonly waiting?: boolean
}) => (
  <SettingRow
    control={
      <div className="s-segments">
        {SCALES.map(step => (
          <button
            aria-pressed={value !== null && Math.abs(value - step) < 0.005}
            className="s-segment"
            disabled={waiting === true}
            key={step}
            onClick={() => onChange(step)}
            type="button"
          >
            {`${Math.round(step * 100)}%`}
          </button>
        ))}
      </div>
    }
    description={description}
    label={title}
  />
)

const FontRow = ({
  configKey,
  title,
  description,
  placeholder,
  reset,
  suggestions,
  preview,
}: {
  readonly configKey: string
  readonly title: string
  readonly description: string
  readonly placeholder: string
  readonly reset: string
  readonly suggestions: readonly string[]
  readonly preview: ReactNode
}) => {
  const { t } = useServices()
  const { value, set } = useConfigValue(configKey)
  const stored = typeof value === 'string' ? value : ''
  const [draft, setDraft] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const shown = draft ?? stored
  const commit = (next: string) => {
    setDraft(null)
    setOpen(false)
    if (next.trim() !== stored) set(next.trim())
  }
  return (
    <div className="s-font-row">
      <SettingRow
        control={
          <div className="s-font-controls">
            <div className="s-combo">
              <input
                aria-autocomplete="list"
                aria-expanded={open}
                aria-label={title}
                className="s-input"
                onBlur={() => draft !== null && commit(draft)}
                onChange={event => setDraft(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter') event.currentTarget.blur()
                }}
                placeholder={placeholder}
                role="combobox"
                value={shown}
              />
              <button
                aria-label={t.t('settings.config.showOptions')}
                className="s-combo-toggle"
                onClick={() => setOpen(!open)}
                type="button"
              />
            </div>
            <button
              className="s-text-button"
              disabled={stored === ''}
              onClick={() => commit('')}
              type="button"
            >
              {reset}
            </button>
          </div>
        }
        description={description}
        label={title}
      />
      {open && (
        <div className="s-font-options" role="listbox">
          {suggestions.map(font => (
            <div
              aria-selected={font === stored}
              className="s-font-option"
              key={font}
              onClick={() => commit(font)}
              onKeyDown={() => undefined}
              role="option"
              tabIndex={-1}
            >
              {font}
            </div>
          ))}
        </div>
      )}
      {preview}
    </div>
  )
}

const TypographyPage = () => {
  const { t } = useServices()
  const [desktop, setDesktop] = useDesktopSettings()
  const [chatScale, setChatScale] = usePrefText(SCALE_KEY, '1.1')
  const zoom = desktop === null ? 100 : percentOf(desktop.zoomLevel)
  return (
    <div className="sc-rows">
      <ScaleRow
        description={t.t('settings.appearance.uiScaleDesc', { percent: zoom })}
        onChange={scale => setDesktop({ zoomLevel: levelOf(scale) })}
        title={t.t('settings.appearance.uiScaleTitle')}
        value={desktop === null ? null : zoom / 100}
      />
      <ScaleRow
        description={t.t('settings.appearance.chatTextScaleDesc')}
        onChange={scale => setChatScale(String(scale))}
        title={t.t('settings.appearance.chatTextScaleTitle')}
        value={Number(chatScale)}
        waiting
      />
      <FontRow
        configKey="desktop.font_family"
        description={t.t('settings.appearance.chatFontDesc')}
        placeholder={t.t('settings.appearance.chatFontPlaceholder')}
        preview={
          <div className="s-font-preview">
            <span className="s-muted s-font-preview-label">{t.t('settings.appearance.chatFontPreview')}</span>
            <span>{t.t('settings.appearance.chatFontSample')}</span>
          </div>
        }
        reset={t.t('settings.appearance.chatFontReset')}
        suggestions={CHAT_FONTS}
        title={t.t('settings.appearance.chatFontTitle')}
      />
      <FontRow
        configKey="terminal.font_family"
        description={t.t('settings.appearance.terminalFontDesc')}
        placeholder={t.t('settings.appearance.terminalFontPlaceholder')}
        preview={
          <div className="s-font-preview" data-mono>
            <span className="s-muted s-font-preview-label">
              {t.t('settings.appearance.terminalFontPreview')}
            </span>{' '}
            <span>~/project git:main ❯</span>
          </div>
        }
        reset={t.t('settings.appearance.terminalFontReset')}
        suggestions={TERMINAL_FONTS}
        title={t.t('settings.appearance.terminalFontTitle')}
      />
    </div>
  )
}

// ---- Window & layout ----

const WindowLayoutPage = () => {
  const { t } = useServices()
  return (
    <div className="sc-rows">
      <PrefChoice
        description="interfaceMode.hint"
        fallback="advanced"
        prefKey={MODE_KEY}
        waiting
        segments={[
          { id: 'simple', label: t.t('interfaceMode.simple.label') },
          { id: 'advanced', label: t.t('interfaceMode.advanced.label') },
        ]}
        title="interfaceMode.title"
      />
      <PrefChoice
        description="settings.appearance.sessionDensityDesc"
        fallback="compact"
        prefKey={DENSITY_KEY}
        waiting
        segments={[
          { id: 'compact', label: t.t('settings.appearance.sessionDensityCompact') },
          { id: 'comfortable', label: t.t('settings.appearance.sessionDensityComfortable') },
          { id: 'detailed', label: t.t('settings.appearance.sessionDensityDetailed') },
        ]}
        title="settings.appearance.sessionDensityTitle"
      />
      <PrefChoice
        description="settings.appearance.tabStripDesc"
        fallback="auto"
        prefKey={TAB_STRIP_KEY}
        waiting
        segments={[
          { id: 'auto', label: t.t('settings.appearance.tabStripAuto') },
          { id: 'always', label: t.t('settings.appearance.tabStripAlways') },
          { id: 'never', label: t.t('settings.appearance.tabStripNever') },
        ]}
        title="settings.appearance.tabStripTitle"
      />
      <PrefChoice
        description="settings.appearance.appActionsDesc"
        fallback="right"
        prefKey={APP_ACTIONS_KEY}
        waiting
        segments={[
          { id: 'right', label: t.t('settings.appearance.appActionsRight') },
          { id: 'left', label: t.t('settings.appearance.appActionsLeft') },
        ]}
        title="settings.appearance.appActionsTitle"
      />
      <TranslucencyRows />
      <PrefSwitch
        description="settings.appearance.backdropDesc"
        fallback={false}
        prefKey={BACKDROP_KEY}
        waiting
        title="settings.appearance.backdropTitle"
      />
      <PrefSwitch
        description="settings.appearance.fileBrowserDesc"
        fallback={false}
        prefKey={FILE_BROWSER_KEY}
        waiting
        title="settings.appearance.fileBrowserTitle"
      />
      <PrefSwitch
        description="settings.appearance.composerPopoutDesc"
        fallback={false}
        prefKey={POPOUT_KEY}
        waiting
        title="settings.appearance.composerPopoutTitle"
      />
    </div>
  )
}

/** Window translucency, where the machine can show it (filled in by `translucency.tsx`). */
const TranslucencyRows = () => null

// ---- Chat display ----

const BubbleRow = () => {
  const { t } = useServices()
  const [raw, set] = usePrefText(BUBBLE_KEY, '0')
  const parsed = Number(raw)
  const value = Number.isFinite(parsed) ? Math.min(100, Math.max(0, Math.round(parsed))) : 0
  const label = t.t('settings.appearance.userBubbleTitle')
  return (
    <SettingRow
      control={
        <div className="s-slider">
          <input
            aria-label={label}
            disabled
            max={100}
            min={0}
            onChange={event => set(event.target.value)}
            step={5}
            type="range"
            value={value}
          />
          <span className="s-slider-value">{`${value}%`}</span>
        </div>
      }
      description={t.t('settings.appearance.userBubbleDesc')}
      label={label}
    />
  )
}

const ChatDisplayPage = () => {
  const { t } = useServices()
  const [direction, setDirection] = usePrefText(DIRECTION_KEY, 'auto')
  const [technical, setTechnical] = usePrefFlag(TECHNICAL_KEY, false)
  return (
    <div className="sc-rows">
      <BubbleRow />
      <SettingRow
        control={
          <Segments
            disabled
            onChange={setDirection}
            segments={[
              { id: 'auto', label: t.t('settings.appearance.textDirection.auto') },
              { id: 'rtl', label: t.t('settings.appearance.textDirection.rtl') },
              { id: 'ltr', label: t.t('settings.appearance.textDirection.ltr') },
            ]}
            value={direction === 'rtl' || direction === 'ltr' ? direction : 'auto'}
          />
        }
        description={t.t('settings.appearance.textDirectionDesc')}
        label={t.t('settings.appearance.textDirectionTitle')}
      />
      <PrefSwitch
        description="settings.appearance.hideThreadTimelineDesc"
        fallback={false}
        prefKey={TIMELINE_KEY}
        title="settings.appearance.hideThreadTimelineTitle"
      />
      <WordSwitch
        description="settings.appearance.reactionsDesc"
        fallback={false}
        prefKey={REACTIONS_KEY}
        waiting
        title="settings.appearance.reactionsTitle"
      />
      <WordSwitch
        description="settings.appearance.vibeHeartsDesc"
        fallback
        prefKey={HEARTS_KEY}
        waiting
        title="settings.appearance.vibeHeartsTitle"
      />
      <SettingRow
        control={
          <Segments
            disabled
            onChange={next => setTechnical(next === 'technical')}
            segments={[
              { id: 'product', label: t.t('settings.appearance.product') },
              { id: 'technical', label: t.t('settings.appearance.technical') },
            ]}
            value={technical ? 'technical' : 'product'}
          />
        }
        description={t.t('settings.appearance.toolViewDesc')}
        label={t.t('settings.appearance.toolViewTitle')}
      />
      <PrefSwitch
        description="settings.appearance.hideCodeDiffsDesc"
        fallback={false}
        prefKey={DIFFS_KEY}
        waiting
        title="settings.appearance.hideCodeDiffsTitle"
      />
      <PrefSwitch
        description="settings.appearance.reasoningCollapsedDesc"
        fallback
        prefKey={REASONING_KEY}
        title="settings.appearance.reasoningCollapsedTitle"
      />
      <PrefChoice
        description="settings.appearance.embedsDesc"
        fallback="ask"
        prefKey={EMBEDS_KEY}
        waiting
        segments={[
          { id: 'ask', label: t.t('settings.appearance.embedsAsk') },
          { id: 'always', label: t.t('settings.appearance.embedsAlways') },
          { id: 'off', label: t.t('settings.appearance.embedsOff') },
        ]}
        title="settings.appearance.embedsTitle"
      />
    </div>
  )
}

// ---- Pet ----

const PetPage = () => {
  const { t, toasts } = useServices()
  const [query, setQuery] = useState('')
  const placeholder = t.t('settings.appearance.pet.searchPlaceholder')
  const label = t.t('settings.appearance.pet.chooseTitle')
  return (
    <div className="s-pet">
      <p className="s-note">{t.t('settings.appearance.pet.intro')}</p>
      <div className="s-pet-choose">
        <div className="s-pet-choose-head">
          <div className="s-row-title">
            <span>{label}</span>
          </div>
          <Toggle
            checked={false}
            label={label}
            // No pet is installed and the petdex gallery is not reachable from here: nothing to turn on.
            onChange={() =>
              toasts.show({ kind: 'warning', message: t.t('settings.appearance.pet.noneAvailable') })
            }
          />
        </div>
        <div className="s-row-desc">{t.t('settings.appearance.pet.chooseDesc')}</div>
      </div>
      <label className="s-theme-search">
        <IconSearch size={12} />
        <input
          aria-label={placeholder}
          onChange={event => setQuery(event.target.value)}
          placeholder={placeholder}
          type="text"
          value={query}
        />
      </label>
      <p className="s-note">{t.t('settings.appearance.pet.unreachable')}</p>
      <p className="s-note">{t.t('settings.appearance.pet.count', { n: 0 })}</p>
    </div>
  )
}

/** The classic sub-page `page` of Appearance other than General. */
export const AppearanceSubpage = ({ page }: { readonly page: string }) => {
  switch (page) {
    case 'theme':
      return <ThemePage />
    case 'typography':
      return <TypographyPage />
    case 'window-layout':
      return <WindowLayoutPage />
    case 'chat-display':
      return <ChatDisplayPage />
    case 'pet':
      return <PetPage />
    default:
      return null
  }
}
