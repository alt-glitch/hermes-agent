/** Durable per-conversation colors. Older Desktop homes keyed the default profile by lineage id. */
import { isJsonObject, parseJson, type JsonObject, type Session } from '@hermes/wire'
import { useServices } from '../app/services'
import { owner, refKey, type SessionRef } from '../core/ids'
import { useStore } from '../core/react'
import { projectAt } from '../workspace/state'

const COLORS = 'hermes.desktop.sessionColors'
export const SWATCHES = Array.from({ length: 12 }, (_, i) => `hsl(${i * 30} 68% 58%)`)
type Prefs = Readonly<Record<string, string>>
const cached = new WeakMap<Prefs, JsonObject>()

const colors = (prefs: Prefs): JsonObject => {
  const saved = cached.get(prefs)
  if (saved) return saved
  const parsed = parseJson(prefs[COLORS] ?? '')
  const value = isJsonObject(parsed) ? parsed : {}
  cached.set(prefs, value)
  return value
}

const legacy = (ref: SessionRef) => ref.owner.connection === 'local' && ref.owner.profile === 'default'

export const override = (prefs: Prefs, ref: SessionRef): string | undefined => {
  const record = colors(prefs)
  const value = record[refKey(ref)] ?? (legacy(ref) ? record[ref.sessionId] : null)
  return typeof value === 'string' && value ? value : undefined
}

export const changeColor = (prefs: Prefs, ref: SessionRef, color: string | null) => {
  const record = { ...colors(prefs) }
  if (legacy(ref)) delete record[ref.sessionId]
  if (color) record[refKey(ref)] = color
  else delete record[refKey(ref)]
  return { [COLORS]: JSON.stringify(record) }
}

export const useSessionColor = (profile: string, row: Session) => {
  const { prefs, backends, workspace } = useServices()
  const selected = useStore(prefs, values =>
    override(values, { owner: owner(backends.connection, profile), sessionId: row.id }),
  )
  const inherited = useStore(workspace.projects.state, state => {
    if (state.scope !== profile || !state.value) return null
    const { projects } = state.value
    if (row.project !== null) return projects.find(project => project.id === row.project)?.color
    return row.cwd ? projectAt(projects, row.cwd)?.color : null
  })
  return selected ?? inherited ?? undefined
}
