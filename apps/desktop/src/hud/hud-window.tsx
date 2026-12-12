/**
 * The HUD window (`boot.window.kind === 'hud'`): one chat in a frameless, see-through window over
 * other apps. The bar on top is the HUD's composer; the conversation's own `Thread` hangs under
 * it in a band that shows while something needs reading (`band.ts`). Main's process keeps the
 * session this window is on (`hud.session`), points it elsewhere (`hud.goto`), and gives the
 * main window the chat back when the HUD closes.
 */

import type { WindowRole } from '@hermes/desktop-ipc'
import { parseId } from '@hermes/wire'
import { useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from 'react'

import type { Owner, Route } from '../app/routes'
import { useServices } from '../app/services'
import { NewChat, OpenChat, useLive, type ComposerSlot } from '../conversation/chat-view'
import { AgentChip } from '../conversation/thread'
import { useStore } from '../core/react'
import { createStore, type ReadStore } from '../core/store'
import type { LiveSession } from '../session/live'
import type { Transcript } from '../transcript/types'
import { agentName } from '../shell/portal/chats-panel'
import { prompts as openPrompts, shownStatus, thread } from '../transcript/view'
import { bandDeadline, bandShown, bandStep, IDLE_BAND } from './band'
import { HudComposer } from './hud-composer'
import { ResizeFrame, useBarDrag, useClickThrough } from './gestures'
import { ToastStack } from '../notify/toast-stack'
import './hud.css'

type Role = Extract<WindowRole, { kind: 'hud' }>

const ownerOf = (profile: string | null, home: string, connection: string): Owner | null =>
  connection === 'local' && (profile === null || profile === home)
    ? null
    : { connection, profile: profile ?? home }

/** The route's session, or the one main opened the window on (main loads the page without a hash). */
const useHudRoute = (role: Role): Route => {
  const { route, navigate, bridge, backends, workspace } = useServices()
  const here = useStore(route)
  useEffect(() => {
    const opened = role.sessionId === null ? null : parseId('SessionId', role.sessionId)
    if (opened === null && role.profile !== null) workspace.tabs.newChat(role.profile)
    if (opened !== null && route.get().kind === 'new-chat')
      navigate({
        kind: 'session',
        session: opened,
        owner: ownerOf(role.profile, backends.home(), backends.connection),
      })
  }, [role, route, navigate, backends, workspace])
  useEffect(
    () =>
      bridge.on('hud.goto', goto => {
        const session = parseId('SessionId', goto)
        if (session !== null)
          navigate({
            kind: 'session',
            session,
            owner: ownerOf(role.profile, backends.home(), backends.connection),
          })
      }),
    [bridge, navigate, role, backends],
  )
  const session = here.kind === 'session' ? here.session : null
  // Main holds the session for this window, so leaving HUD mode can hand it to the main window.
  useEffect(
    () => bridge.send('hud.session', session === null ? {} : { sessionId: session }),
    [bridge, session],
  )
  return here
}

/** Whether the composer has the keyboard (`:focus` also goes when another app takes the window's focus). */
const useTyping = (root: React.RefObject<HTMLElement | null>, onLetGo: () => void): boolean => {
  const [typing, setTyping] = useState(false)
  useEffect(() => {
    const element = root.current
    if (element === null) return
    let was = false
    const measure = (): void => {
      const now = element.querySelector('[data-composer-input]:focus') !== null
      if (was && !now) onLetGo()
      was = now
      setTyping(now)
    }
    const later = (): void => void requestAnimationFrame(measure)
    measure()
    element.addEventListener('focusin', measure)
    element.addEventListener('focusout', later)
    window.addEventListener('blur', later)
    window.addEventListener('focus', later)
    return () => {
      element.removeEventListener('focusin', measure)
      element.removeEventListener('focusout', later)
      window.removeEventListener('blur', later)
      window.removeEventListener('focus', later)
    }
  }, [root, onLetGo])
  return typing
}

/** A short fingerprint of what the thread shows: it changes when a row or its text does. */
const fingerprint = (t: Transcript): string => {
  const rows = thread(t)
  const last = rows.at(-1)
  if (last === undefined) return ''
  const size = last.kind === 'assistant' ? last.text.length + last.tools.length : 1
  return `${rows.length}:${last.key}:${size}`
}

interface BandView {
  readonly shown: boolean
  readonly hasContent: boolean
  readonly letGo: () => void
}

/** The band's state for the open chat (none on a new chat): activity, holds, and the clock that ends them. */
const useBand = (live: LiveSession | null, typing: boolean, clock: () => number): BandView => {
  const [none] = useState(() => createStore<Transcript | null>(null))
  const source: ReadStore<Transcript | null> = live?.transcript ?? none
  const signature = useStore(source, t => (t === null ? '' : fingerprint(t)))
  const busy = useStore(source, t => t !== null && shownStatus(t).running)
  const awaiting = useStore(source, t => t !== null && openPrompts(t).length > 0)
  const [band, dispatch] = useReducer(bandStep, IDLE_BAND)
  const [, tick] = useReducer((n: number) => n + 1, 0)
  const typingRef = useRef(typing)
  typingRef.current = typing
  useEffect(() => {
    if (signature !== '') dispatch({ kind: 'activity', at: clock(), typing: typingRef.current })
  }, [signature, clock])
  const wasBusy = useRef(busy)
  useEffect(() => {
    if (wasBusy.current && !busy) dispatch({ kind: 'turn-ended', at: clock() })
    wasBusy.current = busy
  }, [busy, clock])
  const now = clock()
  const deadline = bandDeadline(band, now)
  useEffect(() => {
    if (deadline === null) return
    const timer = setTimeout(tick, Math.max(0, deadline - clock()) + 1)
    return () => clearTimeout(timer)
  }, [deadline, clock])
  const letGo = useMemo(() => () => dispatch({ kind: 'let-go', at: clock() }), [clock])
  return { shown: bandShown(band, { typing, busy, awaiting }, now), hasContent: signature !== '', letGo }
}

const Stage = ({
  route,
  role,
  composer,
}: {
  readonly route: Route
  readonly role: Role
  readonly composer: ComposerSlot
}) => {
  const { t, backends } = useServices()
  if (route.kind === 'session') {
    const profile = route.owner?.profile ?? backends.home()
    return (
      <OpenChat
        composer={composer}
        density="compact"
        header={t.shell === 'portal' ? <AgentChip name={agentName(profile)} profile={profile} /> : undefined}
        key={route.session}
        route={route}
      />
    )
  }
  return (
    <NewChat
      composer={composer}
      landing={<section aria-label={t.t('notifications.native.approvalTitle')} className="hud-approvals" />}
      profile={role.profile !== null && role.profile !== backends.home() ? role.profile : null}
    />
  )
}

const HudFrame = ({ role }: { readonly role: Role }) => {
  const { bridge, clock } = useServices()
  const route = useHudRoute(role)
  const root = useRef<HTMLDivElement>(null)
  const live = useLive(
    route.kind === 'session' ? (route.owner?.profile ?? null) : null,
    route.kind === 'session' ? route.session : null,
  )
  const shownLive = route.kind === 'session' ? live : null
  const letGoRef = useRef<() => void>(() => undefined)
  const onLetGo = useMemo(() => () => letGoRef.current(), [])
  const typing = useTyping(root, onLetGo)
  const band = useBand(shownLive, typing, clock)
  letGoRef.current = band.letGo
  const drag = useBarDrag(role)
  useClickThrough(root, role, typing)
  // The frost (a native material behind the window) only where the band covers the window.
  const frost = typing && band.hasContent
  useEffect(() => bridge.send('overlay.surface', { frost }), [bridge, frost])
  const composer: ComposerSlot = props => (
    <HudComposer
      {...props}
      inConversation={route.kind === 'session'}
      onExit={() => bridge.send('hud.close')}
      onReset={() => void bridge.invoke('hud.reset').catch(() => undefined)}
    />
  )
  return (
    <div
      className="hud"
      data-drag={role.windowing.drag}
      data-hud-band={band.hasContent}
      data-hud-shown={band.shown && band.hasContent}
      data-hud-typing={typing}
      ref={root}
      {...drag}
    >
      <div aria-hidden className="hud-sheet" />
      <Stage composer={composer} role={role} route={route} />
      <ResizeFrame role={role} />
    </div>
  )
}

export const HudWindow = (): ReactNode => {
  const { bridge, t } = useServices()
  const role = bridge.boot.window
  useEffect(() => {
    document.title = 'Hermes HUD'
  }, [])
  if (role.kind !== 'hud') return null
  return (
    <>
      <HudFrame role={role} />
      {t.shell === 'classic' ? (
        <>
          <section
            aria-label={t.t('notifications.region')}
            className="classic-toasts hud-toasts"
            data-where="top"
          >
            <ToastStack where="top" />
          </section>
          <section
            aria-label={t.t('notifications.region')}
            className="classic-toasts hud-toasts"
            data-where="corner"
          >
            <ToastStack where="corner" />
          </section>
        </>
      ) : (
        <section aria-label={t.t('notifications.region')} className="portal-toasts hud-toasts">
          <ToastStack where={null} />
        </section>
      )}
    </>
  )
}
