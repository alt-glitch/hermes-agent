/**
 * Appearance: how this machine draws Hermes. Every value here is a machine UI preference
 * (`prefs.*`, shared by every window on the machine) except the language, which is the agent's
 * `display.language` as in main. The portal draws the basics (theme, reading & display); the
 * classic shell lists the general switches under sub-pages.
 */

import { IconChevronDown, IconSearch, IconWorld } from '@tabler/icons-react'
import { Popover } from 'radix-ui'
import { useId, useMemo, useState, type KeyboardEvent, type ReactNode } from 'react'

import { THEME_KEY, MODE_KEY } from '../../panes/layout'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { BUNDLED_LOCALES } from '../../i18n/load'
import type { MessageKey } from '../../i18n/types'
import { Card, Disclosure, Section } from '../blocks'
import { Toggle } from '../controls'
import { usePrefFlag, usePrefText } from '../machine'
import { RowSearch, SettingRow } from '../row'
import { EmbedSettings } from '../../media/embed-settings'
import { ChatDisplay, ChatSize, Typography, WindowLayout } from './reading'
import { OpenPets, PetSettings } from './pet-settings'
import { ACCENT_KEY, ARTWORK_KEY, BACKDROP_KEY, SIDEBAR_STYLE_KEY } from '../presentation'
import type { PageViewProps } from './views'
import './appearance.css'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const TOURS_KEY = 'hermes.desktop.tours.v1'
const TIPS_KEY = 'hermes.desktop.tips.rotation.v1'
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

/** Main's own English copy on this page that the catalog does not carry. */
const ADVANCED_COUNT = 22

const ShellRow = () => {
  const { t, look, writePrefs } = useServices()
  const portal = useStore(look, value => value.shell === 'portal')
  const label = t.t('simplifiedAgents.title')
  return (
    <SettingRow
      control={
        <Toggle
          checked={portal}
          label={label}
          onChange={next => void writePrefs({ [SHELL_KEY]: String(next) })}
        />
      }
      description={t.t('simplifiedAgents.description')}
      label={label}
    />
  )
}

/** The language picker: a list filtered as you type; Enter picks the first match. */
const LanguageButton = ({ shell }: { readonly shell: 'portal' | 'classic' }) => {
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
      <Popover.Trigger aria-label={t.t('language.switchTo')} className="s-language" data-shell={shell}>
        {shell === 'classic' ? (
          <>
            <span className="s-language-name">
              <IconWorld size={14} />
              <span>{NATIVE_NAMES[current] ?? current}</span>
            </span>
            <IconChevronDown size={12} />
          </>
        ) : (
          <span>{NATIVE_NAMES[current] ?? current}</span>
        )}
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

const LanguageRow = ({ shell }: { readonly shell: 'portal' | 'classic' }) => {
  const { t } = useServices()
  return (
    <SettingRow
      control={<LanguageButton shell={shell} />}
      description={
        shell === 'portal'
          ? t.t('features.appearanceOverview.languageDescription')
          : t.t('language.description')
      }
      label={t.t('language.label')}
    />
  )
}

const FlagRow = ({
  prefKey,
  fallback,
  title,
  description,
}: {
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
      control={<Toggle checked={on} label={label} onChange={set} />}
      description={t.t(description)}
      label={label}
    />
  )
}

const SearchBox = ({
  value,
  onChange,
  placeholder,
  shell,
}: {
  readonly value: string
  readonly onChange: (value: string) => void
  readonly placeholder: string
  readonly shell: 'portal' | 'classic'
}) => (
  <label className="s-search-box">
    {shell === 'portal' ? <IconSearch aria-hidden size={16} /> : <IconSearch size={16} />}
    <input
      aria-label={placeholder}
      value={value}
      onChange={event => onChange(event.target.value)}
      placeholder={placeholder}
      type="search"
    />
  </label>
)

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

const Theme = ({ classic = false }: { readonly classic?: boolean }) => {
  const { t } = useServices()
  const [mode, setMode] = usePrefText(THEME_KEY, 'system')
  const [accent, setAccent] = usePrefText(ACCENT_KEY, 'blue')
  const [sidebar, setSidebar] = usePrefText(SIDEBAR_STYLE_KEY, 'cards')
  const [artwork, setArtwork] = usePrefText(ARTWORK_KEY, 'none')
  const picked = t.t('features.firstTime.splash.theme.artwork.selected')
  const saved = <span className="s-muted">{t.t('features.settingsPages.savedHere.device')}</span>
  return (
    <Section aside={saved} region title={t.t('settings.appearance.themeTitle')}>
      <Card>
        <SettingRow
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
        {!classic && (
          <>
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
          </>
        )}
      </Card>
      {!classic && (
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
      )}
    </Section>
  )
}

const InterfaceModeRow = () => {
  const { t } = useServices()
  const [mode, setMode] = usePrefText(MODE_KEY, 'advanced')
  return (
    <SettingRow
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
  const { t } = useServices()
  const [tours, setTours] = usePrefFlag(TOURS_KEY, true)
  const [backdrop, setBackdrop] = usePrefFlag(BACKDROP_KEY, false)
  const tipsLabel = t.t('features.appearanceOverview.tips')
  const artLabel = t.t('features.appearanceOverview.artwork')
  const saved = <span className="s-muted">{t.t('features.settingsPages.savedHere.device')}</span>
  return (
    <Section aside={saved} title={t.t('features.appearanceOverview.reading')}>
      <Card>
        <InterfaceModeRow />
        <ShellRow />
        <ChatSize portal />
        <LanguageRow shell="portal" />
        <SettingRow
          control={<Toggle checked={tours} label={tipsLabel} onChange={setTours} />}
          description={t.t('features.appearanceOverview.tipsDescription')}
          label={tipsLabel}
        />
        <SettingRow
          control={<Toggle checked={backdrop} label={artLabel} onChange={setBackdrop} />}
          description={t.t('features.appearanceOverview.artworkDescription')}
          label={artLabel}
        />
      </Card>
      {search ? (
        <AdvancedRows />
      ) : (
        <Disclosure
          count={ADVANCED_COUNT}
          description={t.t('features.appearanceOverview.advancedDescription')}
          title={t.t('settings.sections.advanced')}
        >
          <AdvancedRows />
        </Disclosure>
      )}
    </Section>
  )
}

/** The machine's display preferences main lists under General (classic) and Advanced (portal). */
const PreferenceRows = () => (
  <>
    <FlagRow
      description="settings.appearance.introSplashDesc"
      fallback
      prefKey={INTRO_KEY}
      title="settings.appearance.introSplashTitle"
    />
    <FlagRow
      description="settings.appearance.modelPricingDesc"
      fallback={false}
      prefKey={PRICING_KEY}
      title="settings.appearance.modelPricingTitle"
    />
    <FlagRow
      description="settings.appearance.hideThreadTimelineDesc"
      fallback={false}
      prefKey={TIMELINE_KEY}
      title="settings.appearance.hideThreadTimelineTitle"
    />
    <FlagRow
      description="settings.appearance.resumeLastSessionDesc"
      fallback
      prefKey={RESUME_KEY}
      title="settings.appearance.resumeLastSessionTitle"
    />
    <FlagRow
      description="settings.appearance.tipsDesc"
      fallback
      prefKey={TIPS_KEY}
      title="settings.appearance.tipsTitle"
    />
    <FlagRow
      description="settings.appearance.toursDesc"
      fallback
      prefKey={TOURS_KEY}
      title="settings.appearance.toursTitle"
    />
  </>
)

const AdvancedRows = () => (
  <>
    <PreferenceRows />
    <Typography portal />
    <WindowLayout />
    <ChatDisplay />
    <EmbedSettings />
    <OpenPets />
  </>
)

const ClassicRows = ({ page, search }: { readonly page: string | null; readonly search: boolean }) => {
  const general = page === null || page === 'general'
  return (
    <>
      {(search || general) && (
        <>
          <ShellRow />
          <InterfaceModeRow />
          <LanguageRow shell="classic" />
          <PreferenceRows />
          <EmbedSettings />
        </>
      )}
      {(search || page === 'theme') && <Theme classic />}
      {search && <OpenPets />}
      {(search || page === 'typography') && <Typography />}
      {(search || page === 'window-layout') && <WindowLayout />}
      {(search || page === 'chat-display') && (
        <>
          <ChatDisplay />
          <FlagRow
            prefKey={BACKDROP_KEY}
            fallback={false}
            title="settings.appearance.backdropTitle"
            description="settings.appearance.backdropDesc"
          />
        </>
      )}
    </>
  )
}

export const AppearancePage = ({ page, shell }: PageViewProps) => {
  const { t } = useServices()
  const [query, setQuery] = useState('')
  const needle = query.trim().toLocaleLowerCase()
  if (page === 'pet') return <PetSettings />
  const box = (
    <SearchBox
      placeholder={t.t('settings.search.appearancePlaceholder')}
      shell={shell}
      value={query}
      onChange={setQuery}
    />
  )
  return (
    <RowSearch value={needle}>
      <div className="s-appearance" data-searching={!!needle}>
        {shell === 'portal' ? (
          <>
            <div className="s-search-wrap">{box}</div>
            <div className="s-stack">
              <Theme />
              <PortalReading search={!!needle} />
            </div>
          </>
        ) : (
          <>
            {box}
            <div className="sc-rows" data-flush>
              <ClassicRows page={page} search={!!needle} />
            </div>
          </>
        )}
        {needle && <p className="s-appearance-empty s-note">{t.t('settings.search.noResults', { query })}</p>}
      </div>
    </RowSearch>
  )
}
