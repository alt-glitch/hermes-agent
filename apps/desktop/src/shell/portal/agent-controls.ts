import type { Project } from '@hermes/wire'
import { useEffect, useMemo, useRef } from 'react'

import { useCommands } from '../../commands/commands'
import { startAgentChat } from '../../commands/actions'
import { useStore } from '../../core/react'

export type ChatClick = Pick<MouseEvent, 'ctrlKey' | 'metaKey'>

/** The agent and project plus buttons share the same owner and placement
 * rules. A modified click explicitly requests a separate tab. */
export const useNewAgentChat = (profile: string, project?: Project) => {
  const { context } = useCommands()
  return (event?: ChatClick) => startAgentChat(context, profile, event, project)
}

export function useTouchActions() {
  const store = useMemo(() => {
    const query = window.matchMedia('(hover: none), (pointer: coarse)')
    return {
      get: () => query.matches,
      subscribe(listener: () => void) {
        query.addEventListener('change', listener)
        return () => query.removeEventListener('change', listener)
      },
    }
  }, [])
  return useStore(store)
}

/** Follow a newly selected agent while its rows load, without moving the
 * transcript or pulling the user back after an intentional scroll. */
export function useRevealAgent(selected: boolean) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const card = ref.current
    // The sidebar's scroller (main's agents portal-section-scroll), not the panel around it.
    const panel = card?.closest<HTMLElement>('[data-slot=sidebar-scroll]')
    if (!selected || !card || !panel) return undefined
    const reveal = () => {
      const row = card.getBoundingClientRect()
      const view = panel.getBoundingClientRect()
      if (row.top < view.top || row.bottom > view.bottom)
        panel.scrollTop += row.top - view.top - (view.height - row.height) / 2
    }
    reveal()
    const follow = new ResizeObserver(reveal)
    follow.observe(panel)
    const section = card.closest('.portal-chats-section')
    if (section) follow.observe(section)
    const stop = () => follow.disconnect()
    const timer = window.setTimeout(stop, 2000)
    panel.addEventListener('wheel', stop, { passive: true, once: true })
    panel.addEventListener('pointerdown', stop, { once: true })
    return () => {
      stop()
      window.clearTimeout(timer)
      panel.removeEventListener('wheel', stop)
      panel.removeEventListener('pointerdown', stop)
    }
  }, [selected])
  return ref
}
