/**
 * What the Desktop reports about itself, as `main`'s renderer does (`store/desktop-metrics.ts`,
 * `app/gateway/report-startup-latency.ts`, `app/contrib/hooks/use-desktop-metrics.ts`). Every
 * report is fire-and-forget to the home agent's backend, which counts nothing unless that profile
 * opted in; telemetry never surfaces an error.
 *
 * - Startup: launch to the first backend attach, once per app launch (the main process latches it),
 *   with a fresh launch id the backend latches too.
 * - Areas opened: each page the person opens, once a UTC day per area.
 * - Friction: a lost backend connection (sent when it is back), a crashed window (kept by the main
 *   process while the profile collects, drained here once attached).
 * - Long frames: frames of 50 ms or more while the window is visible, with the visible time, per UTC
 *   day; a finished day is sent on the next attach and dropped once the backend settles it. Kept on
 *   this machine only while the profile collects.
 */

import { isProfileId } from '@hermes/desktop-ipc'
import type { FeatureUsed, FrameCount, WireClient } from '@hermes/wire'
import { isJsonObject, parseJson } from '@hermes/wire'

import type { Route } from '../app/routes'
import type { Services } from '../app/services'

type Area = FeatureUsed['area']
type FrameBucket = FrameCount['bucket']

export const FRAMES_KEY = 'hermes.desktop.metrics.frames.v1'
/** A finished day is kept this long waiting for an attach (the backend refuses older ones). */
const KEEP_DAYS = 7

const quiet = (work: Promise<unknown>): void => void work.catch(() => undefined)

export const utcDay = (now: number): string => new Date(now).toISOString().slice(0, 10)

/** One first-run step transition (`consent`, ...); the backend latches each once per profile. */
export const reportOnboarding = async (
  backends: Services['backends'],
  step: 'consent',
  event: 'completed' | 'reached' | 'abandoned',
): Promise<void> => {
  try {
    const client = await backends.client()
    await client.call('shared_metrics.desktop_onboarding', { step, event })
  } catch {
    // Telemetry never surfaces.
  }
}

const SETTINGS_AREAS: Readonly<Record<string, Area>> = {
  about: 'settings_about',
  billing: 'settings_billing',
  gateway: 'settings_gateway',
  keybinds: 'settings_keybinds',
  keys: 'settings_keys',
  notifications: 'settings_notifications',
  providers: 'settings_providers',
  sessions: 'settings_sessions',
  vault: 'settings_vault',
  'config:advanced': 'settings_config_advanced',
  'config:appearance': 'settings_config_appearance',
  'config:browser': 'settings_config_browser',
  'config:chat': 'settings_config_chat',
  'config:memory': 'settings_config_memory',
  'config:model': 'settings_config_model',
  'config:safety': 'settings_config_safety',
  'config:voice': 'settings_config_voice',
  'config:workspace': 'settings_config_workspace',
}

const PAGE_AREAS: Partial<Readonly<Record<string, Area>>> = {
  'command-center': 'command_center',
  'session-import': 'session_import',
  capabilities: 'capabilities',
  messaging: 'messaging',
  webhooks: 'webhooks',
  artifacts: 'artifacts',
  cron: 'cron',
  profiles: 'profiles',
  agents: 'agents',
  starmap: 'starmap',
  kanban: 'kanban',
}

/** The area a route opens, in `main`'s words; null for a place `main` has no area for. */
export const areaOf = (route: Route): Area | null => {
  if (route.kind === 'extension') return 'extension_page'
  if (route.kind !== 'page') return null
  if (route.page === 'settings') {
    const tab = route.query['tab'] ?? ''
    return SETTINGS_AREAS[tab] ?? (tab === '' ? null : 'settings_other')
  }
  return PAGE_AREAS[route.page] ?? null
}

/** A long frame's bucket (the browser reports frames of 50 ms or more). */
export const frameBucket = (duration: number): FrameBucket | null => {
  if (duration < 50) return null
  if (duration < 100) return '50ms_to_100ms'
  if (duration < 250) return '100ms_to_250ms'
  if (duration < 1000) return '250ms_to_1s'
  if (duration < 5000) return '1s_to_5s'
  return 'gte_5s'
}

export interface FrameDay {
  readonly frames: Readonly<Partial<Record<FrameBucket, number>>>
  readonly visibleMs: number
}

export type FrameJournal = Readonly<Record<string, FrameDay>>

export const readJournal = (raw: string | null): FrameJournal => {
  const parsed = parseJson(raw ?? '')
  if (!isJsonObject(parsed)) return {}
  const journal: Record<string, FrameDay> = {}
  for (const [day, value] of Object.entries(parsed)) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !isJsonObject(value)) continue
    const frames: Partial<Record<FrameBucket, number>> = {}
    const counted = isJsonObject(value['frames']) ? value['frames'] : {}
    for (const [bucket, count] of Object.entries(counted))
      if (isBucket(bucket) && typeof count === 'number' && count > 0) frames[bucket] = Math.floor(count)
    const visible = value['visibleMs']
    journal[day] = { frames, visibleMs: typeof visible === 'number' && visible > 0 ? Math.floor(visible) : 0 }
  }
  return journal
}

const BUCKETS: ReadonlySet<string> = new Set<FrameBucket>([
  '50ms_to_100ms',
  '100ms_to_250ms',
  '250ms_to_1s',
  '1s_to_5s',
  'gte_5s',
])
const isBucket = (value: string): value is FrameBucket => BUCKETS.has(value)

/** The journal with one frame (or visible time) added to `day`, and days older than a week dropped. */
export const addToJournal = (
  journal: FrameJournal,
  day: string,
  change: { readonly bucket?: FrameBucket; readonly visibleMs?: number },
): FrameJournal => {
  const current = journal[day] ?? { frames: {}, visibleMs: 0 }
  const frames = change.bucket
    ? { ...current.frames, [change.bucket]: (current.frames[change.bucket] ?? 0) + 1 }
    : current.frames
  const oldest = utcDay(Date.parse(`${day}T00:00:00Z`) - KEEP_DAYS * 86_400_000)
  const kept = Object.fromEntries(Object.entries(journal).filter(([other]) => other >= oldest))
  return { ...kept, [day]: { frames, visibleMs: current.visibleMs + (change.visibleMs ?? 0) } }
}

/** Send every finished day; a day the backend settles is dropped from the journal. */
export const sendFinishedDays = async (
  client: WireClient,
  journal: FrameJournal,
  today: string,
): Promise<FrameJournal> => {
  const finished = Object.entries(journal).filter(([day]) => day < today)
  const settled = await Promise.all(
    finished.map(async ([day, value]) => {
      const frames = Object.entries(value.frames).map(([bucket, count]) => ({
        bucket: bucket as FrameBucket,
        count: count ?? 0,
      }))
      try {
        const answer = await client.call('shared_metrics.desktop_long_frames', {
          day,
          frames,
          visible_ms: value.visibleMs,
        })
        return answer.recorded ? day : null
      } catch {
        return null
      }
    }),
  )
  const done = new Set(settled.filter(day => day !== null))
  return Object.fromEntries(Object.entries(journal).filter(([day]) => !done.has(day)))
}

/** Start every report for this window; returns the function that stops them. */
export const startReports = (services: Services): (() => void) => {
  const { backends, bridge, route, kv, clock } = services
  const stops: (() => void)[] = []
  let collecting = false
  let attachedOnce = false
  let lostConnections = 0
  const opened = new Set<string>()

  const withClient = (run: (client: WireClient) => Promise<unknown>): void =>
    quiet(backends.client().then(run))

  const reportArea = (area: Area) => {
    const key = `${utcDay(clock())}:${area}`
    if (opened.has(key)) return
    opened.add(key)
    withClient(client => client.call('shared_metrics.desktop_feature_use', { area }))
  }

  const onAttach = () =>
    withClient(async client => {
      const consent = await client.call('shared_metrics.status', {})
      collecting = consent.enabled
      const profile = backends.home()
      if (isProfileId(profile)) await bridge.invoke('telemetry.setEnabled', { profile, on: consent.enabled })
      if (!attachedOnce) {
        attachedOnce = true
        const elapsed = await bridge.invoke('telemetry.startup.claim')
        if (elapsed !== null)
          await client.call('shared_metrics.startup_latency', {
            surface: 'desktop',
            elapsed_ms: elapsed,
            launch_id: crypto.randomUUID(),
          })
      }
      const lost = lostConnections
      lostConnections = 0
      await Promise.all(
        Array.from({ length: lost }, () =>
          client.call('shared_metrics.desktop_friction', { friction: 'backend_disconnect', detail: 'other' }),
        ),
      )
      const crashes = await bridge.invoke('telemetry.crash.take')
      if (crashes !== null) {
        let sent = false
        try {
          await Promise.all(
            crashes.reasons.map(reason =>
              client.call('shared_metrics.desktop_friction', { friction: 'renderer_crash', detail: reason }),
            ),
          )
          sent = true
        } finally {
          await bridge.invoke('telemetry.crash.ack', { sent })
        }
      }
      if (!collecting) {
        kv.remove(FRAMES_KEY)
        return
      }
      const left = await sendFinishedDays(client, readJournal(kv.get(FRAMES_KEY)), utcDay(clock()))
      kv.set(FRAMES_KEY, JSON.stringify(left))
    })

  let wasConnected = backends.connected.get()
  if (wasConnected) onAttach()
  stops.push(
    backends.connected.subscribe(() => {
      const now = backends.connected.get()
      if (wasConnected && !now) lostConnections += 1
      if (now && !wasConnected) onAttach()
      wasConnected = now
    }),
  )

  const routeArea = () => {
    const area = areaOf(route.get())
    if (area !== null) reportArea(area)
  }
  routeArea()
  stops.push(route.subscribe(routeArea))

  // Long frames and visible time, journaled per UTC day while the profile collects.
  const journal = (change: { readonly bucket?: FrameBucket; readonly visibleMs?: number }) => {
    if (!collecting) return
    kv.set(FRAMES_KEY, JSON.stringify(addToJournal(readJournal(kv.get(FRAMES_KEY)), utcDay(clock()), change)))
  }
  let visibleSince = document.visibilityState === 'visible' ? clock() : null
  const flushVisible = () => {
    if (visibleSince === null) return
    const now = clock()
    journal({ visibleMs: Math.max(0, now - visibleSince) })
    visibleSince = document.visibilityState === 'visible' ? now : null
  }
  const onVisibility = () => {
    flushVisible()
    if (document.visibilityState === 'visible') visibleSince = clock()
  }
  document.addEventListener('visibilitychange', onVisibility)
  stops.push(() => document.removeEventListener('visibilitychange', onVisibility))
  const minute = setInterval(flushVisible, 60_000)
  stops.push(() => clearInterval(minute))
  const kind = PerformanceObserver.supportedEntryTypes.includes('long-animation-frame')
    ? 'long-animation-frame'
    : 'longtask'
  if (PerformanceObserver.supportedEntryTypes.includes(kind)) {
    const observer = new PerformanceObserver(list => {
      if (document.visibilityState !== 'visible') return
      for (const entry of list.getEntries()) {
        const bucket = frameBucket(entry.duration)
        if (bucket !== null) journal({ bucket })
      }
    })
    observer.observe({ type: kind, buffered: false })
    stops.push(() => observer.disconnect())
  }

  return () => {
    flushVisible()
    for (const stop of stops) stop()
  }
}

/** A slash command the person typed in a composer, run here or by the backend (`main` counts both). */
export const reportSlash = (
  backends: Services['backends'],
  profile: string,
  name: string,
  skill: boolean,
): void =>
  quiet(
    backends
      .client(profile)
      .then(client =>
        client.call('shared_metrics.slash_command', { command: name, origin: skill ? 'skill' : 'command' }),
      ),
  )
