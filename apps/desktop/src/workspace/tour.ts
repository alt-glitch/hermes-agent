/** A guide is ephemeral and belongs to the selected chat. Only named Portal controls are
 * addressable. Resolve only these markers. Never run an agent selector against the document. */
import { isJsonArray, isJsonObject, type Json, type JsonObject } from '@hermes/wire'
import type { Services } from '../app/services'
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
  readonly title: string
  readonly text: string
  readonly side: 'top' | 'bottom' | 'left' | 'right'
}
export interface Tutorial {
  readonly tab: string
  readonly tip: string | null
  readonly steps: readonly Step[]
  readonly index: number
}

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
const custom = (value: Json): Step => {
  if (!isJsonObject(value)) throw new Error('Expected a tour step.')
  const requested = value['selector']
  const target = requested ? list.find(id => selector(id) === requested) : null
  if (target === undefined || (target && !anchor(target)))
    throw new Error('No element matches this selector. Request targets again.')
  const title = copy(value['title'])
  const text = copy(value['text'])
  if (!target && !text && !title) throw new Error('A step needs a title, text or target.')
  const side = value['side']
  return {
    target,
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

export const guide = (services: Services, method: 'tour' | 'tip.show', args: JsonObject): JsonObject => {
  const { tutorial, workspace, prefs, t } = services
  const tab = workspace.tabs.active.get().key
  const tip = method === 'tip.show'
  if (prefs.get()[tip ? TIPS_KEY : TOURS_KEY] === 'false')
    return { success: false, error: 'Guidance disabled in Appearance.' }
  const action = tip ? 'show' : args['action']
  if (!tip && args['surface'] === 'preview')
    return { success: false, error: 'The preview has no tour targets.' }
  if (action === 'targets') return { success: true, targets: targets(t) }
  if (action === 'stop') {
    if (tutorial.get()?.tab === tab) tutorial.set(null)
    return { success: true, action }
  }
  if (action === 'next' || action === 'prev') return advance(services, action)
  try {
    if (action === 'show') {
      const step = custom(args)
      if (tip && (!step.target || !step.text)) throw new Error('A tip needs a named target and text.')
      const id = tip && step.target ? agentTipId(selector(step.target), step.text) : null
      if (!id || !retiredTips(prefs.get()[RETIRED_KEY]).includes(id))
        tutorial.set({ tab, tip: id, steps: [step], index: 0 })
      return { success: true, action }
    }
    if (action !== 'start') throw new Error('Unknown tour action.')
    const raw = args['steps']
    if (raw !== undefined && (!isJsonArray(raw) || raw.length > 100))
      throw new Error('Choose at most 100 tour steps.')
    const steps = raw?.map(custom) ?? tour(services, args['preset'] === 'quick')
    const index = args['step_index'] ?? 0
    if (typeof index !== 'number' || !Number.isInteger(index) || index < 0 || index >= steps.length)
      throw new Error('No matching step to start the tour.')
    tutorial.set({ tab, steps, index, tip: null })
    return { success: true, action, steps: steps.length, activeStep: index }
  } catch (error) {
    return { success: false, error: error instanceof Error ? error.message : String(error) }
  }
}
