import type { Session } from '@hermes/wire'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import type { ActiveState, Statuses } from '../../session/statuses'

const priority = ['needs-input', 'working', 'running'] as const
const labels = {
  'needs-input': 'sidebar.row.rollupNeedsYou',
  working: 'sidebar.row.rollupWorking',
  running: 'sidebar.row.rollupRunning',
} as const

/** Count conversations, even when a child and its parent task are both active. */
export const liveCounts = (statuses: Statuses, rows: readonly Session[]) => {
  const counts: Record<ActiveState, number> = { 'needs-input': 0, working: 0, running: 0 }
  for (const row of rows) {
    const state = statuses.get(row.id)
    if (state) counts[state]++
  }
  return priority.filter(state => counts[state]).map(state => ({ state, count: counts[state] }))
}

export const useLiveSummary = (profile: string, name: string, rows: readonly Session[] | null) => {
  const { conversations, t } = useServices()
  const statuses = useStore(conversations.statuses(profile), states => (rows ? states : null))
  if (!rows || !statuses?.size) return null
  const parts = liveCounts(statuses, rows).map(({ state, count }) => ({
    state,
    text: t.t(labels[state], { count }),
  }))
  if (!parts.length) return null
  const labelsInOrder = parts.map(part => part.text)
  const label = [name, ...labelsInOrder].join(', ')
  return {
    label,
    content: (
      <span aria-hidden className="portal-live-summary" data-state={parts[0]?.state} title={label}>
        {parts.map(({ state, text }, i) => (
          <span key={state} className="portal-chat-row-state" data-state={state}>
            {i > 0 && ' · '}
            {text}
          </span>
        ))}
      </span>
    ),
  }
}
