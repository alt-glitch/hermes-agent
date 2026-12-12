/** A guide is ephemeral and belongs to the selected chat. Only named Portal controls are
 * addressable. Resolve only these markers. Never run an agent selector against the document. */
import { isJsonArray, isJsonObject, type Json, type JsonObject } from '@hermes/wire'
import type { GuestControl } from '@hermes/desktop-ipc'
import type { Services } from '../app/services'
import { guestRect, visibleGuest } from '../browser/guidance'
import type { Translator } from '../i18n/load'
import { RETIRED_KEY, retiredTips, TIPS_KEY, TOURS_KEY } from '../settings/guidance'

const stops = {
  sessions: 'sessions-sidebar',
  composer: 'composer',
  newSession: 'sidebar-nav-new-session',
  model: 'model-pill',
  rightPane: 'right-pane-toggle',
  capabilities: 'sidebar-nav-capabilities',
  messaging: 'sidebar-nav-messaging',
} as const
type Stop = keyof typeof stops
const essentials: Stop[] = ['sessions', 'composer', 'newSession', 'model']
const selector = (id: Stop) => `[data-tour="${stops[id]}"]`

export const anchor = (id: Stop) => {
  const nodes = document.querySelectorAll<HTMLElement>(selector(id))
  const node = nodes[0]
  if (nodes.length !== 1 || !node || node.closest('[hidden],[inert],[data-pane-hidden]')) return null
  const rect = node.getBoundingClientRect()
  return rect.width >= 4 && rect.height >= 4 && node.checkVisibility({ visibilityProperty: true })
    ? node
    : null
}
type Step = {
  readonly target: Stop | null
  readonly control?: GuestControl
  readonly title: string
  readonly text: string
  readonly side: 'top' | 'bottom' | 'left' | 'right'
}
export interface Tutorial {
  readonly tab: string
  readonly tip: string | null
  readonly steps: readonly Step[]
  readonly index: number
  readonly preview?: Preview | null
}

/** Pin the active chat, browser tab and guest document across collection,
 * display and every refresh. Navigating to the same URL also retires it. */
const previewOf = ({ workspace, route, backends, prefs }: Services) => {
  const tab = workspace.tabs.active.get()
  const deck = workspace.browser.forChat(tab, false)
  const page = deck?.state.get().active
  const doc = page?.document.get()
  if (!deck || !page || !doc) throw new Error('Open a page in Preview first.')
  const connected = backends.attached(tab.profile)
  const active = () => {
    const here = route.get()
    return (
      here.kind === 'session' &&
      tab.route.kind === 'session' &&
      here.session === tab.route.session &&
      tab === workspace.tabs.active.get() &&
      deck.state.get().active === page &&
      workspace.sidebar.get() === 'browser' &&
      connected.get() &&
      !page.popped.get() &&
      page.document.get() === doc &&
      prefs.get()[TOURS_KEY] !== 'false' &&
      visibleGuest(doc.view)
    )
  }
  const watch = (gone: () => void) => {
    const check = () => {
      if (!active()) gone()
    }
    const remove = [
      deck.state,
      page.document,
      page.popped,
      workspace.tabs.active,
      workspace.sidebar,
      route,
      connected,
      prefs,
    ].map(store => store.subscribe(check))
    return () => remove.forEach(stop => stop())
  }
  const inspect = async () => {
    const changed = new Error('The preview changed. Request targets on the current page.')
    if (!active()) throw changed
    let stale = false
    const stop = watch(() => {
      stale = true
    })
    try {
      const controls = await doc.inspect()
      if (stale || !active()) throw changed
      return controls
    } finally {
      stop()
    }
  }
  return { view: doc.view, inspect, watch, active }
}
type Preview = ReturnType<typeof previewOf>

const list = Object.keys(stops) as Stop[]
const targets = (t: Translator) =>
  list.flatMap(id => {
    const node = anchor(id)
    if (!node) return []
    const { x, y, width, height } = node.getBoundingClientRect()
    return [
      {
        label: t.t(`appTour.${id}.title`),
        role: node.getAttribute('role') ?? node.tagName.toLowerCase(),
        selector: selector(id),
        stable: true,
        rect: [x, y, width, height].map(Math.round),
      },
    ]
  })

const tour = (services: Services, quick: boolean): Step[] => {
  const { t, workspace } = services
  const ids: Stop[] = [...essentials]
  if (!quick)
    ids.push(
      ...(workspace.layout.simple.get()
        ? (['capabilities', 'messaging'] as const)
        : (['rightPane', 'capabilities'] as const)),
    )
  return ids.filter(anchor).map(id => ({
    target: id,
    title: t.t(`appTour.${id}.title`),
    text: t.t(`appTour.${id}.text`),
    side: 'top',
  }))
}

const copy = (value: Json | undefined) => (typeof value === 'string' ? value.trim().slice(0, 2000) : '')
const custom = (value: Json, controls: readonly GuestControl[] | null): Step => {
  if (!isJsonObject(value)) throw new Error('Expected a tour step.')
  const requested = value['selector']
  const target = requested && !controls ? list.find(id => selector(id) === requested) : null
  const control = controls?.find(item => item.selector === requested)
  if (target === undefined || (target && !anchor(target)) || (controls && requested && !control))
    throw new Error('No element matches this selector. Request targets again.')
  const title = copy(value['title'])
  const text = copy(value['text'])
  if (!target && !control && !text && !title) throw new Error('A step needs a title, text or target.')
  const side = value['side']
  return {
    target,
    ...(control ? { control } : {}),
    title,
    text,
    side: side === 'left' || side === 'right' || side === 'bottom' ? side : 'top',
  }
}

/** Match existing retired tip ids without storing any agent text or selector. */
export const agentTipId = (target: string, text: string) => {
  const raw = JSON.stringify([target, text])
  let hash = 0xcbf29ce484222325n
  for (let i = 0; i < raw.length; i++)
    hash = BigInt.asUintN(64, (hash ^ BigInt(raw.charCodeAt(i))) * 0x100000001b3n)
  return 'agent:' + hash.toString(16).padStart(16, '0')
}

export const advance = (services: Services, action: 'next' | 'prev'): JsonObject => {
  const { tutorial, workspace } = services
  const current = tutorial.get()
  if (!current || current.tip || current.tab !== workspace.tabs.active.get().key)
    return { success: false, error: 'No tour is running — start one first.' }
  const index = Math.max(0, current.index + (action === 'next' ? 1 : -1))
  if (index >= current.steps.length) {
    tutorial.set(null)
    return { success: true, action, done: true }
  }
  tutorial.set({ ...current, index })
  return { success: true, action, activeStep: index }
}

export const guide = async (
  services: Services,
  method: 'tour' | 'tip.show',
  args: JsonObject,
  latest: () => boolean,
): Promise<JsonObject> => {
  const { tutorial, workspace, prefs, t } = services
  const tab = workspace.tabs.active.get().key
  const tip = method === 'tip.show'
  if (prefs.get()[tip ? TIPS_KEY : TOURS_KEY] === 'false')
    return { success: false, error: 'Guidance disabled in Appearance.' }
  const action = tip ? 'show' : args['action']
  const guest = !tip && args['surface'] === 'preview'
  const current = tutorial.get()
  if (
    (action === 'next' || action === 'prev' || action === 'stop') &&
    current &&
    (guest !== !!current.preview || (current.preview && !current.preview.active()))
  )
    return { success: false, error: 'There is no tour running on this surface.' }
  if (action === 'stop') {
    if (tutorial.get()?.tab === tab) tutorial.set(null)
    return { success: true, action }
  }
  if (action === 'next' || action === 'prev') return advance(services, action)
  try {
    const preview = guest ? previewOf(services) : null
    const controls = preview ? await preview.inspect() : null
    if (action === 'targets') {
      if (!preview || !controls) return { success: true, targets: targets(t) }
      return {
        success: true,
        targets: controls.map(item => {
          const { x, y, width, height } = guestRect(preview.view, item)
          return {
            selector: item.selector,
            label: item.label,
            role: item.role,
            stable: true,
            rect: [x, y, width, height].map(Math.round),
          }
        }),
      }
    }
    if (!latest() || tutorial.get() !== current) throw new Error('The active guide changed.')
    if (action === 'show') {
      const step = custom(args, controls)
      if (tip && (!step.target || !step.text)) throw new Error('A tip needs a named target and text.')
      const id = tip && step.target ? agentTipId(selector(step.target), step.text) : null
      if (!id || !retiredTips(prefs.get()[RETIRED_KEY]).includes(id))
        tutorial.set({ tab, tip: id, steps: [step], index: 0, preview })
      return { success: true, action }
    }
    if (action !== 'start') throw new Error('Unknown tour action.')
    const raw = args['steps']
    if (raw !== undefined && (!isJsonArray(raw) || raw.length > 100))
      throw new Error('Choose at most 100 tour steps.')
    if (guest && !raw) throw new Error('Choose steps for the Preview tour.')
    const steps = raw?.map(value => custom(value, controls)) ?? tour(services, args['preset'] === 'quick')
    const index = args['step_index'] ?? 0
    if (typeof index !== 'number' || !Number.isInteger(index) || index < 0 || index >= steps.length)
      throw new Error('No matching step to start the tour.')
    tutorial.set({ tab, steps, index, tip: null, preview })
    return { success: true, action, steps: steps.length, activeStep: index }
  } catch (error) {
    return { success: false, error: error instanceof Error ? error.message : String(error) }
  }
}
