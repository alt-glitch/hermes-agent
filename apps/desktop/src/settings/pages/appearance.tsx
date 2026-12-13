/**
 * Appearance: how this machine draws Hermes. Every value here is a machine UI preference
 * (`prefs.*`, shared by every window on the machine) except the language, which is the agent's
 * `display.language` as in main.
 */

import { composing } from '../../core/ime'
import { Popover } from 'radix-ui'
import { useId, useMemo, useState, type KeyboardEvent, type ReactNode } from 'react'

import { useColorMode } from '../../panes/visibility'
import { MODE_KEY } from '../../panes/layout'
import {
  TIPS_KEY,
  TOURS_KEY,
  SHOWN_KEY,
  RETIRED_KEY,
  guidanceChoice,
  resetTips,
  spentCount,
} from '../guidance'
import { useServices } from '../../app/services'
import { BUNDLED_LOCALES } from '../../i18n/load'
import type { MessageKey } from '../../i18n/types'
import { Button, Card, Disclosure, Section } from '../blocks'
import { Toggle } from '../controls'
import { usePrefFlag, usePrefText } from '../machine'
import type { SettingId } from '../targets'
import { RowSearch, SearchBox, SettingRow } from '../row'
import { EmbedSettings } from '../../media/embed-settings'
import { ChatDisplay, ChatSize, Typography, WindowLayout } from './reading'
import { MinimizeToTrayRow } from './minimize-to-tray'
import { OpenPets, PetSettings } from './pet-settings'
import { ThemeGallery } from './theme-gallery'
import { PetStudioPage } from './pet-studio'
import { ACCENT_KEY, ARTWORK_KEY, BACKDROP_KEY, SIDEBAR_STYLE_KEY } from '../presentation'
import type { PageViewProps } from './views'
import './appearance.css'

const INTRO_KEY = 'hermes.desktop.intro-splash.v1'
const PRICING_KEY = 'hermes.desktop.model-pricing.v1'
const TIMELINE_KEY = 'hermes.desktop.hideThreadTimeline'
const RESUME_KEY = 'hermes.desktop.resumeLastSession.v1'

/** Each language by its own name (main's locale table). */
const NATIVE_NAMES: Readonly<Record<string, string>> = {
  en: 'English',
  zh: '简体中文',
  'zh-hant': '繁體中文',
  ja: '日本語',
  ar: 'العربية',
  ru: 'Русский',
  fr: 'Français',
  de: 'Deutsch',
  es: 'Español',
}

const ACCENTS = [
  ['blue', '#0000f2'],
  ['violet', '#6d28d9'],
  ['pink', '#b0124f'],
  ['red', '#c40d0d'],
  ['orange', '#a33f00'],
  ['yellow', '#f2f200'],
  ['green', '#00f279'],
  ['cyan', '#00f2f2'],
] as const

/** How many agent rows each sidebar view's picture shows. */
const SIDEBAR_ROWS = { cards: 2, slim: 3, rows: 5 } as const

/** A small window in one mode: a rail with an accent dot, and a stage with an accent message. */
const ModeWindow = ({ mode }: { readonly mode: 'light' | 'dark' }) => (
  <span className="s-thumb-window" data-mode={mode}>
    <span className="s-thumb-rail">
      <span className="s-thumb-dot" />
      <span className="s-thumb-bar" />
      <span className="s-thumb-bar" />
    </span>
    <span className="s-thumb-stage">
      <span className="s-thumb-bar" />
      <span className="s-thumb-message" />
    </span>
  </span>
)

const ModeArt = ({ mode }: { readonly mode: 'system' | 'light' | 'dark' }) => (
  <span aria-hidden className="s-thumb">
    {mode === 'system' ? (
      <span className="s-thumb-split">
        <ModeWindow mode="light" />
        <ModeWindow mode="dark" />
      </span>
    ) : (
      <ModeWindow mode={mode} />
    )}
  </span>
)

const SidebarArt = ({ view }: { readonly view: keyof typeof SIDEBAR_ROWS }) => (
  <span aria-hidden className="s-thumb">
    <span className="s-thumb-sidebar" data-view={view}>
      <span className="s-thumb-head" />
      {Array.from({ length: SIDEBAR_ROWS[view] }, (_, index) => (
        <span className="s-thumb-row" data-active={index === 0 || undefined} key={index}>
          <span className="s-thumb-dot" />
          <span className="s-thumb-bar" />
        </span>
      ))}
    </span>
  </span>
)

/** "No background" is main's English in every language (not in the catalog). */
const NO_ARTWORK = 'No background'
const ARTWORKS = ['ascend', 'vanilla'] as const

/** The language picker: a list filtered as you type; Enter picks the first match. */
const LanguageButton = () => {
  const { t, setLocale } = useServices()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const labelId = useId()
  const current = t.locale
  const matches = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return BUNDLED_LOCALES.filter(
      code =>
        needle === '' || code.includes(needle) || (NATIVE_NAMES[code] ?? code).toLowerCase().includes(needle),
    )
  }, [query])
  const [active, setActive] = useState(0)
  const pick = (code: string) => {
    setOpen(false)
    setQuery('')
    if (code !== current) void setLocale(code)
  }
  const onKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (composing(event.nativeEvent)) return
    if (event.key === 'ArrowDown') setActive(index => Math.min(index + 1, matches.length - 1))
    else if (event.key === 'ArrowUp') setActive(index => Math.max(index - 1, 0))
    else if (event.key === 'Enter') {
      const code = matches[Math.min(active, matches.length - 1)]
      if (code !== undefined) pick(code)
    } else return
    event.preventDefault()
  }
  return (
    <Popover.Root
      onOpenChange={next => {
        setOpen(next)
        setQuery('')
        setActive(0)
      }}
      open={open}
    >
      <Popover.Trigger aria-label={t.t('language.switchTo')} className="s-language">
        <span>{NATIVE_NAMES[current] ?? current}</span>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content align="end" className="s-language-menu" sideOffset={4}>
          {/* Main's list input is named by an empty label, not by its placeholder. */}
          <span hidden id={labelId} />
          <input
            aria-expanded
            aria-labelledby={labelId}
            autoFocus
            className="s-language-search"
            onChange={event => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={onKey}
            placeholder={t.t('language.searchPlaceholder')}
            role="combobox"
            value={query}
          />
          <div aria-label="Suggestions" className="s-language-list" role="listbox">
            {matches.map((code, index) => (
              <div
                aria-selected={code === current}
                className="s-language-option"
                data-active={index === active}
                key={code}
                onClick={() => pick(code)}
                onKeyDown={() => undefined}
                role="option"
                tabIndex={-1}
              >
                <span>{NATIVE_NAMES[code] ?? code}</span> <span className="s-language-code">{code}</span>
              </div>
            ))}
            {matches.length === 0 && <div className="s-note">{t.t('language.noResults')}</div>}
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

const LanguageRow = () => {
  const { t } = useServices()
  return (
    <SettingRow
      setting="appearance.language"
      control={<LanguageButton />}
      description={t.t('features.appearanceOverview.languageDescription')}
      label={t.t('language.label')}
    />
  )
}

const FlagRow = ({
  setting,
  prefKey,
  fallback,
  title,
  description,
}: {
  readonly setting?: SettingId
  readonly prefKey: string
  readonly fallback: boolean
  readonly title: MessageKey
  readonly description: MessageKey
}) => {
  const { t } = useServices()
  const [on, set] = usePrefFlag(prefKey, fallback)
  const label = t.t(title)
  return (
    <SettingRow
      setting={setting}
      control={<Toggle checked={on} label={label} onChange={set} />}
      description={t.t(description)}
      label={label}
    />
  )
}

/** A labelled group of radios; each radio is named, its visible caption is optional. */
const RadioGroup = ({
  name,
  options,
  value,
  onChange,
  captions,
  kind,
  titled,
}: {
  readonly name: string
  readonly options: readonly { readonly id: string; readonly label: string; readonly swatch?: ReactNode }[]
  readonly value: string
  readonly onChange: (next: string) => void
  readonly captions: boolean
  readonly kind: string
  /** Show the group's name above it (otherwise it is for assistive technology only). */
  readonly titled?: boolean
}) => (
  <fieldset className="s-radios" data-kind={kind}>
    <legend className={titled === true ? 's-radios-title' : 's-sr'}>{name}</legend>
    {options.map(option => (
      <label className="s-radio" key={option.id}>
        <input
          aria-label={option.label}
          checked={value === option.id}
          name={name}
          onChange={() => onChange(option.id)}
          type="radio"
        />
        {option.swatch}
        {captions && <span className="s-radio-caption">{option.label}</span>}
      </label>
    ))}
  </fieldset>
)

const Theme = () => {
  const { t } = useServices()
  const [mode, setMode] = useColorMode()
  const [accent, setAccent] = usePrefText(ACCENT_KEY, 'blue')
  const [sidebar, setSidebar] = usePrefText(SIDEBAR_STYLE_KEY, 'cards')
  const [artwork, setArtwork] = usePrefText(ARTWORK_KEY, 'none')
  const picked = t.t('features.firstTime.splash.theme.artwork.selected')
  const saved = <span className="s-muted">{t.t('features.settingsPages.savedHere.device')}</span>
  return (
    <Section aside={saved} region title={t.t('settings.appearance.themeTitle')}>
      <Card>
        <SettingRow
          setting="appearance.theme"
          control={
            <RadioGroup
              captions
              kind="mode"
              name={t.t('features.appearanceTheme.colorMode.title')}
              onChange={setMode}
              options={[
                {
                  id: 'system',
                  label: t.t('settings.modeOptions.system.label'),
                  swatch: <ModeArt mode="system" />,
                },
                {
                  id: 'light',
                  label: t.t('settings.modeOptions.light.label'),
                  swatch: <ModeArt mode="light" />,
                },
                {
                  id: 'dark',
                  label: t.t('settings.modeOptions.dark.label'),
                  swatch: <ModeArt mode="dark" />,
                },
              ]}
              value={mode}
            />
          }
          description={t.t('features.appearanceTheme.colorMode.description')}
          label={t.t('features.appearanceTheme.colorMode.title')}
        />
        <SettingRow
          control={
            <RadioGroup
              captions={false}
              kind="accent"
              name={t.t('features.appearanceTheme.accent.title')}
              onChange={setAccent}
              options={ACCENTS.map(([id, colour]) => ({
                id,
                label: t.t(`features.firstTime.splash.theme.colors.${id}`),
                swatch: <span className="s-accent" style={{ background: colour }} />,
              }))}
              value={accent}
            />
          }
          description={t.t('features.appearanceTheme.accent.description')}
          label={t.t('features.appearanceTheme.accent.title')}
        />
        <SettingRow
          setting="appearance.sidebar-style"
          control={
            <RadioGroup
              captions
              kind="sidebar"
              name={t.t('features.appearanceTheme.sidebarView')}
              onChange={setSidebar}
              options={(['cards', 'slim', 'rows'] as const).map(id => ({
                id,
                label: t.t(`features.appearanceTheme.sidebarViews.${id}.title`),
                swatch: <SidebarArt view={id} />,
              }))}
              value={sidebar}
            />
          }
          description={t.t(
            `features.appearanceTheme.sidebarViews.${sidebar === 'slim' || sidebar === 'rows' ? sidebar : 'cards'}.description`,
          )}
          label={t.t('features.appearanceTheme.sidebarView')}
        />
      </Card>
      <div className="s-artwork">
        <RadioGroup
          captions={false}
          kind="artwork"
          titled
          name={t.t('features.firstTime.splash.theme.artwork.title')}
          onChange={setArtwork}
          options={[
            {
              id: 'none',
              label: NO_ARTWORK,
              swatch: (
                <span className="s-artwork-tile" data-art="none">
                  {artwork === 'none' && (
                    <span aria-hidden className="s-artwork-tag">
                      {picked}
                    </span>
                  )}
                  <span aria-hidden className="s-artwork-none">
                    {NO_ARTWORK}
                  </span>
                </span>
              ),
            },
            ...ARTWORKS.map(id => ({
              id,
              label: t.t(`features.firstTime.splash.theme.artwork.names.${id}`),
              swatch: (
                <span className="s-artwork-tile" data-art={id}>
                  {artwork === id && (
                    <span aria-hidden className="s-artwork-tag">
                      {picked}
                    </span>
                  )}
                </span>
              ),
            })),
          ]}
          value={artwork}
        />
      </div>
    </Section>
  )
}

const InterfaceModeRow = () => {
  const { t } = useServices()
  const [mode, setMode] = usePrefText(MODE_KEY, 'advanced')
  return (
    <SettingRow
      setting="appearance.interface-mode"
      control={
        <div className="s-segments">
          {(['simple', 'advanced'] as const).map(id => (
            <button
              aria-pressed={mode === id}
              className="s-segment"
              key={id}
              onClick={() => setMode(id)}
              type="button"
            >
              {t.t(`interfaceMode.${id}.label`)}
            </button>
          ))}
        </div>
      }
      description={t.t('interfaceMode.hint')}
      label={t.t('interfaceMode.title')}
    />
  )
}

const PortalReading = ({ search }: { readonly search: boolean }) => {
  const { t, writePrefs, toasts } = useServices()
  const [tips] = usePrefFlag(TIPS_KEY, true)
  const [tours] = usePrefFlag(TOURS_KEY, true)
  const [retired] = usePrefText(RETIRED_KEY, '')
  const [shown] = usePrefText(SHOWN_KEY, '')
  const count = spentCount(retired, shown)
  const change = (edits: Readonly<Record<string, string | null>>) =>
    void writePrefs(edits).catch(error => {
      toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    })
  const [backdrop, setBackdrop] = usePrefFlag(BACKDROP_KEY, false)
  const tipsLabel = t.t('features.appearanceOverview.tips')
  const artLabel = t.t('features.appearanceOverview.artwork')
  const saved = <span className="s-muted">{t.t('features.settingsPages.savedHere.device')}</span>
  return (
    <Section aside={saved} title={t.t('features.appearanceOverview.reading')}>
      <Card>
        <InterfaceModeRow />
        <ChatSize />
        <LanguageRow />
        <SettingRow
          setting="appearance.tips"
          control={
            <Toggle checked={tours || tips} label={tipsLabel} onChange={on => change(guidanceChoice(on))} />
          }
          description={t.t('features.appearanceOverview.tipsDescription')}
          label={tipsLabel}
          status={
            count > 0 ? (
              <Button onClick={() => change(resetTips)}>
                {t.t('settings.appearance.tipsReset', { count })}
              </Button>
            ) : null
          }
        />
        <SettingRow
          setting="appearance.artwork"
          control={<Toggle checked={backdrop} label={artLabel} onChange={setBackdrop} />}
          description={t.t('features.appearanceOverview.artworkDescription')}
          label={artLabel}
        />
      </Card>
      {search ? (
        <AdvancedRows />
      ) : (
        <Disclosure
          description={t.t('features.appearanceOverview.advancedDescription')}
          title={t.t('settings.sections.advanced')}
        >
          <AdvancedRows />
        </Disclosure>
      )}
    </Section>
  )
}

/** Machine display preferences shared across profiles. */
const PreferenceRows = () => (
  <>
    <FlagRow
      setting="appearance.intro-splash"
      description="settings.appearance.introSplashDesc"
      fallback
      prefKey={INTRO_KEY}
      title="settings.appearance.introSplashTitle"
    />
    <FlagRow
      setting="appearance.model-pricing"
      description="settings.appearance.modelPricingDesc"
      fallback={false}
      prefKey={PRICING_KEY}
      title="settings.appearance.modelPricingTitle"
    />
    <FlagRow
      setting="appearance.hide-thread-timeline"
      description="settings.appearance.hideThreadTimelineDesc"
      fallback={false}
      prefKey={TIMELINE_KEY}
      title="settings.appearance.hideThreadTimelineTitle"
    />
    <FlagRow
      setting="appearance.resume-last-session"
      description="settings.appearance.resumeLastSessionDesc"
      fallback
      prefKey={RESUME_KEY}
      title="settings.appearance.resumeLastSessionTitle"
    />
  </>
)

const AdvancedRows = () => (
  <>
    <PreferenceRows />
    <ThemeGallery compact />
    <Typography />
    <WindowLayout />
    <MinimizeToTrayRow />
    <ChatDisplay />
    <EmbedSettings />
    <OpenPets />
  </>
)

export const AppearancePage = ({ page }: PageViewProps) => {
  const { t } = useServices()
  const [query, setQuery] = useState('')
  const needle = query.trim().toLocaleLowerCase()
  if (page === 'theme') return <ThemeGallery />
  if (page === 'pet') return <PetSettings />
  if (page === 'pet-studio') return <PetStudioPage />
  const box = (
    <SearchBox placeholder={t.t('settings.search.appearancePlaceholder')} value={query} onChange={setQuery} />
  )
  return (
    <RowSearch value={needle}>
      <div className="s-appearance" data-searching={!!needle}>
        <div className="s-search-wrap">{box}</div>
        <div className="s-stack">
          <Theme />
          <PortalReading search={!!needle} />
        </div>
        {needle && <p className="s-appearance-empty s-note">{t.t('settings.search.noResults', { query })}</p>}
      </div>
    </RowSearch>
  )
}
