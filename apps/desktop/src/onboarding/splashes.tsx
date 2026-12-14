/**
 * The discovery splashes over the chat area (main app/discovery/splash-surface.tsx, rename-splash.tsx,
 * first-time-splash.tsx, make-it-yours.tsx): "Hermes got a new look" for someone who used Hermes
 * before and "Welcome to Hermes" for someone new. A row lights its place in the rail; it never
 * navigates (the nav itself does, and a click there closes the splash: splash-layer.tsx). Its own
 * buttons and Escape close it; closing marks it seen (first-splash.ts).
 */

import { type ReactNode, type RefObject, useEffect, useId, useMemo, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { places, renames } from '../app/places'
import { useStore } from '../core/react'
import { useColorMode } from '../panes/visibility'
import { usePrefText } from '../settings/machine'
import { ACCENT_KEY, ARTWORK_KEY } from '../settings/presentation'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { useLoadedChats } from './chats'
import type { Splash } from './guidance'
import './splash.css'

/** A place in the rail a row can light: each rail button carries `data-nav-spot` with its area. */
type NavSpot = 'chats' | 'agents' | 'connections' | 'library' | 'routines' | 'machines'
const NAV_SPOT: Readonly<Record<NavSpot, string>> = {
  chats: 'chat',
  agents: 'profiles',
  connections: 'connections',
  library: 'artifacts',
  routines: 'cron',
  machines: 'settings',
}

/** Light the place's rail button while a row points at it (main NavSpotlight, connector off). */
const useNavHighlight = (spot: NavSpot | null): void => {
  useEffect(() => {
    if (spot === null) return
    const lit = [...document.querySelectorAll<HTMLElement>(`[data-nav-spot="${NAV_SPOT[spot]}"]`)]
    for (const element of lit) element.setAttribute('data-splash-highlight', 'true')
    return () => {
      for (const element of lit) element.removeAttribute('data-splash-highlight')
    }
  }, [spot])
}

/** After the splash's own way out, focus goes where the person was headed: back to the bell that
 *  reopened it, else into the composer to get to work. */
const useLeave = (reopened: boolean): (() => void) => {
  const { splash } = useServices()
  return () => {
    splash.set(null)
    requestAnimationFrame(() => {
      const target = reopened
        ? document.querySelector<HTMLElement>('[data-nav-spot="notifications"]')
        : document.querySelector<HTMLElement>('[data-composer-input]')
      target?.focus({ preventScroll: true })
    })
  }
}

/** It takes focus when the person opened it, or when focus was nowhere or in the chat it made inert;
 *  Escape closes it when nothing above it (a menu, a dialog) took the key first. */
const useSplashFrame = (takeFocus: boolean, onEscape: () => void): RefObject<HTMLElement | null> => {
  const { setupPhase } = useServices()
  const surface = useRef<HTMLElement | null>(null)
  useEffect(() => {
    const root = document.documentElement
    root.dataset['discoverySplash'] = 'true'
    return () => {
      delete root.dataset['discoverySplash']
    }
  }, [])
  useEffect(() => {
    const focus = document.activeElement
    const stranded = !focus || focus === document.body || Boolean(focus.closest('[inert]'))
    if (!takeFocus && !stranded) return
    const frame = requestAnimationFrame(() => surface.current?.focus({ preventScroll: true }))
    return () => cancelAnimationFrame(frame)
  }, [takeFocus])
  useEffect(() => {
    let pending: ReturnType<typeof setTimeout> | undefined
    // The lowest Escape layer (main ESCAPE_PRIORITY.splash): decided once the key's dispatch is over, so
    // a layer that registered after this one (a drag, a menu) has had its say; never while the
    // first-run setup card covers the window and the splash under it cannot be seen.
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      clearTimeout(pending)
      pending = setTimeout(() => {
        if (!event.defaultPrevented && setupPhase.get() !== 'shown') onEscape()
      })
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      clearTimeout(pending)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [onEscape, setupPhase])
  return surface
}

interface Row {
  readonly id: NavSpot
  readonly glyph: string
  readonly label: ReactNode
  /** What `label` and `meta` say together, in words. */
  readonly name: string
  readonly line: string
  readonly meta?: string | undefined
}

/** The card of rows: one lit at a time by hover, focus or a tap, none at rest. */
const Places = ({ label, rows }: { readonly label: string; readonly rows: readonly Row[] }) => {
  const [picked, setPicked] = useState<NavSpot | null>(null)
  const [hovered, setHovered] = useState<NavSpot | null>(null)
  const [focused, setFocused] = useState<NavSpot | null>(null)
  const active = hovered ?? focused ?? picked
  useNavHighlight(active)
  return (
    <ul
      aria-label={label}
      className="discovery-welcome-card discovery-welcome-places"
      onPointerLeave={() => setHovered(null)}
    >
      {rows.map(row => (
        <li data-active={row.id === active || undefined} key={row.id}>
          <button
            aria-label={`${row.name}: ${row.line}`}
            className="discovery-welcome-place"
            onBlur={() => setFocused(current => (current === row.id ? null : current))}
            onClick={() => setPicked(row.id)}
            onFocus={() => setFocused(row.id)}
            onPointerEnter={event => {
              if (event.pointerType !== 'touch') setHovered(row.id)
            }}
            type="button"
          >
            <Codicon aria-hidden className="discovery-welcome-glyph" name={row.glyph} />
            <span aria-hidden className="discovery-welcome-place-text">
              <span className="discovery-welcome-place-name">{row.label}</span>
              <span className="discovery-welcome-place-line">{row.line}</span>
            </span>
            {row.meta !== undefined && (
              <span aria-hidden className="discovery-welcome-place-meta">
                {row.meta}
              </span>
            )}
          </button>
        </li>
      ))}
    </ul>
  )
}

const ACCENTS = ['blue', 'violet', 'pink', 'red', 'orange', 'yellow', 'green', 'cyan'] as const
const MODES = ['system', 'light', 'dark'] as const
/** The artwork this build ships (settings/pages/appearance.tsx offers the same). */
const ARTWORKS = ['ascend', 'vanilla'] as const

/** Colour, light or dark, and the artwork: the same machine preferences Settings > Appearance writes. */
const MakeItYours = () => {
  const { t } = useServices()
  const group = useId()
  const [mode, setMode] = useColorMode()
  const [accent, setAccent] = usePrefText(ACCENT_KEY, 'blue')
  const [artwork, setArtwork] = usePrefText(ARTWORK_KEY, 'none')
  const copy = 'features.firstTime.splash.theme'
  return (
    <>
      <div className="discovery-welcome-card discovery-theme-controls">
        <div className="discovery-theme-controls-row">
          <fieldset className="discovery-theme-colors">
            <legend className="sr-only">{t.t(`${copy}.color`)}</legend>
            {ACCENTS.map(color => (
              <label
                className="discovery-theme-color"
                data-accent={color}
                key={color}
                title={t.t(`${copy}.colors.${color}`)}
              >
                <input
                  aria-label={t.t(`${copy}.colors.${color}`)}
                  checked={accent === color}
                  className="sr-only"
                  name={`${group}-color`}
                  onChange={() => setAccent(color)}
                  type="radio"
                  value={color}
                />
                <span aria-hidden className="discovery-theme-swatch" />
              </label>
            ))}
          </fieldset>
          <fieldset className="discovery-theme-modes">
            <legend className="sr-only">{t.t('settings.appearance.colorMode')}</legend>
            {MODES.map(option => (
              <label className="discovery-theme-mode" key={option}>
                <input
                  checked={mode === option}
                  className="sr-only"
                  name={`${group}-mode`}
                  onChange={() => setMode(option)}
                  type="radio"
                  value={option}
                />
                <span>{t.t(`settings.modeOptions.${option}.label`)}</span>
              </label>
            ))}
          </fieldset>
        </div>
      </div>
      <fieldset className="discovery-artworks">
        <legend className="discovery-welcome-lead-title">{t.t(`${copy}.artwork.title`)}</legend>
        <div className="discovery-artworks-shell">
          <div className="discovery-artworks-track">
            {(['none', ...ARTWORKS] as const).map(entry => (
              <label className="discovery-artwork" data-artwork={entry} key={entry}>
                <input
                  aria-label={entry === 'none' ? 'No background' : t.t(`${copy}.artwork.names.${entry}`)}
                  checked={artwork === entry}
                  className="sr-only"
                  name={`${group}-artwork`}
                  onChange={() => setArtwork(entry)}
                  type="radio"
                  value={entry}
                />
                {artwork === entry && (
                  <span aria-hidden className="discovery-artwork-tag">
                    {t.t(`${copy}.artwork.selected`)}
                  </span>
                )}
                {entry === 'none' && (
                  <span aria-hidden className="discovery-artwork-none-label">
                    No background
                  </span>
                )}
              </label>
            ))}
          </div>
        </div>
      </fieldset>
    </>
  )
}

/** Step two of either splash: "Make it yours", Back, and the way in. */
const Style = ({
  onBack,
  leave,
  done,
  subtitle,
}: {
  readonly onBack: () => void
  readonly leave: () => void
  readonly done: string
  readonly subtitle: string
}) => {
  const { t } = useServices()
  const id = useId()
  const title = useRef<HTMLHeadingElement>(null)
  useEffect(() => title.current?.focus({ preventScroll: true }), [])
  const copy = 'features.firstTime.splash'
  return (
    <>
      <div className="discovery-welcome-eyebrow-row">
        <p className="discovery-welcome-eyebrow">{t.t(`${copy}.theme.eyebrow`)}</p>
        <Button className="discovery-welcome-back" onClick={onBack} size="inline" variant="text">
          <Codicon className="discovery-welcome-back-glyph" name="arrow-left" />
          {t.t(`${copy}.theme.back`)}
        </Button>
      </div>
      <div className="discovery-welcome-heading">
        <h1 className="discovery-welcome-title" id={`${id}-title`} ref={title} tabIndex={-1}>
          {t.t(`${copy}.theme.title`)}
        </h1>
        <p className="discovery-welcome-subtitle" data-tone="compact">
          {subtitle}
        </p>
      </div>
      <MakeItYours />
      <div className="discovery-welcome-actions">
        <Button className="discovery-welcome-action" onClick={leave}>
          {done}
        </Button>
      </div>
    </>
  )
}

type Count = { readonly value: number; readonly more: boolean } | null

/** What each renamed place holds, as its own page counts it; null hides a count rather than guess. */
const useRenamedCounts = (): Readonly<Record<NavSpot, Count>> => {
  const { profiles, workspace, backends, clock } = useServices()
  const agents = useStore(profiles.state, state => state.value?.profiles)
  const names = useMemo(() => (agents ?? []).map(agent => agent.name), [agents])
  const chats = useLoadedChats()
  const library = useStore(workspace.library.state)
  const [routines, setRoutines] = useState<number | null>(null)
  // Main's item index checks a stale index when something shows its count.
  useEffect(() => {
    if (library.updated === null && !library.busy && names.length > 0)
      void workspace.library.refresh(names, clock)
  }, [clock, library.busy, library.updated, names, workspace.library])
  useEffect(() => {
    let live = true
    void backends
      .client()
      .then(client => client.call('cron.list'))
      .then(
        list => live && setRoutines(list.jobs.length),
        () => undefined,
      )
    return () => {
      live = false
    }
  }, [backends])
  return {
    chats: chats.ready ? { value: chats.rows.length, more: chats.more } : null,
    agents: agents === undefined ? null : { value: agents.length, more: false },
    library: library.updated === null || library.busy ? null : { value: library.rows.length, more: false },
    routines: routines === null ? null : { value: routines, more: false },
    // A window shows one machine's agents.
    machines: { value: 1, more: false },
    connections: null,
  }
}

const GLYPH: Readonly<Record<NavSpot, string>> = {
  chats: 'comment-discussion',
  agents: 'robot',
  connections: 'symbol-misc',
  library: 'file',
  routines: 'clock',
  machines: 'server',
}

/** "Hermes got a new look": each classic noun beside the redesign's name, what it is for, and the
 *  person's own count of it. */
const RenameSplash = ({ reopened }: { readonly reopened: boolean }) => {
  const { t } = useServices()
  const [step, setStep] = useState<'overview' | 'style'>('overview')
  const leave = useLeave(reopened)
  const frame = useSplashFrame(reopened, leave)
  const counts = useRenamedCounts()
  const destinations = places(t)
  const id = useId()
  const copy = 'features.discovery.renameSplash'
  const number = new Intl.NumberFormat(t.locale)
  const rows: readonly Row[] = renames.map(([classic, key]) => {
    const count = counts[key]
    const shown =
      count === null
        ? undefined
        : count.more
          ? t.t(`${copy}.atLeast`, { count: number.format(count.value) })
          : number.format(count.value)
    const previous = t.t(`features.discovery.classicNames.${classic}`)
    const renamed = t.t(`${copy}.renamed`, { classic: previous, current: destinations[key].name })
    return {
      id: key,
      glyph: GLYPH[key],
      name: shown === undefined ? renamed : `${renamed} (${shown})`,
      label: (
        <>
          {previous}
          <Codicon className="discovery-rename-arrow" name="arrow-right" />
          {destinations[key].name}
        </>
      ),
      line: t.t(`${copy}.lines.${key}`),
      meta: shown,
    }
  })
  return (
    <section
      aria-describedby={`${id}-subtitle`}
      aria-labelledby={`${id}-title`}
      className="discovery-splash"
      data-slot="discovery-splash"
      data-splash="rename"
      data-step={step === 'style' ? 'style' : undefined}
      ref={frame}
      tabIndex={-1}
    >
      <div className="discovery-welcome">
        {step === 'style' ? (
          <Style
            done={t.t(`${copy}.done`)}
            leave={leave}
            onBack={() => setStep('overview')}
            subtitle={t.t('features.firstTime.splash.theme.subtitle')}
          />
        ) : (
          <>
            <p className="discovery-welcome-eyebrow">{t.t(`${copy}.eyebrow`)}</p>
            <div className="discovery-welcome-heading">
              <h1 className="discovery-welcome-title" id={`${id}-title`}>
                {t.t(`${copy}.title`)}
              </h1>
              <p className="discovery-welcome-subtitle" data-tone="regular" id={`${id}-subtitle`}>
                {t.t(`${copy}.subtitle`)}
              </p>
            </div>
            <Places label={t.t(`${copy}.listLabel`)} rows={rows} />
            <div className="discovery-welcome-actions">
              <Button className="discovery-welcome-action" onClick={leave}>
                {t.t(`${copy}.done`)}
              </Button>
              <Button
                className="discovery-welcome-action"
                onClick={() => setStep('style')}
                variant="secondary"
              >
                {t.t('features.firstTime.splash.style.action')}
              </Button>
            </div>
            <p className="discovery-welcome-footnote">{t.t(`${copy}.footnote`)}</p>
          </>
        )}
      </div>
    </section>
  )
}

const FIRST_TIME_PLACES = ['chats', 'agents', 'connections', 'routines'] as const

/** "Welcome to Hermes": what each place in the nav is for, then "Make it yours" and the way in. */
const FirstTimeSplash = ({ reopened }: { readonly reopened: boolean }) => {
  const { t } = useServices()
  const [step, setStep] = useState<'places' | 'style'>('places')
  const leave = useLeave(reopened)
  const frame = useSplashFrame(reopened, leave)
  const destinations = places(t)
  const id = useId()
  const copy = 'features.firstTime.splash'
  const rows: readonly Row[] = FIRST_TIME_PLACES.map(key => {
    const name = key === 'connections' ? t.t(`${copy}.placeNames.connections`) : destinations[key].name
    const line = `${t.t(`${copy}.lines.${key}.line`)} ${t.t(`${copy}.lines.${key}.example`)}`
    return { id: key, glyph: GLYPH[key], name, label: name, line }
  })
  return (
    <section
      aria-describedby={`${id}-subtitle`}
      aria-labelledby={`${id}-title`}
      className="discovery-splash"
      data-slot="discovery-splash"
      data-splash="first-time"
      data-step={step}
      ref={frame}
      tabIndex={-1}
    >
      <div className="discovery-welcome">
        {step === 'style' ? (
          <Style
            done={t.t(`${copy}.start`)}
            leave={leave}
            onBack={() => setStep('places')}
            subtitle={t.t(`${copy}.theme.subtitle`)}
          />
        ) : (
          <>
            <p className="discovery-welcome-eyebrow">{t.t(`${copy}.eyebrow`)}</p>
            <div className="discovery-welcome-heading">
              <h1 className="discovery-welcome-title" id={`${id}-title`}>
                {t.t(`${copy}.title`)}
              </h1>
              <p className="discovery-welcome-subtitle" id={`${id}-subtitle`}>
                {t.t(`${copy}.subtitle`)}
              </p>
            </div>
            <Places label={t.t(`${copy}.listLabel`)} rows={rows} />
            <div className="discovery-welcome-lead">
              <h2 className="discovery-welcome-lead-title">{t.t(`${copy}.style.title`)}</h2>
              <p className="discovery-welcome-lead-line">{t.t(`${copy}.style.line`)}</p>
            </div>
            <div className="discovery-welcome-actions">
              <Button className="discovery-welcome-action" onClick={() => setStep('style')}>
                {t.t(`${copy}.style.action`)}
              </Button>
            </div>
          </>
        )}
      </div>
    </section>
  )
}

export const SplashView = ({ kind, reopened }: { readonly kind: Splash; readonly reopened: boolean }) =>
  kind === 'rename' ? <RenameSplash reopened={reopened} /> : <FirstTimeSplash reopened={reopened} />
