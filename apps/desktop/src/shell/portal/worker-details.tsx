import type { SessionId } from '@hermes/wire'
import { Tooltip } from 'radix-ui'
import { type KeyboardEvent, type ReactElement, useRef, useState } from 'react'
import { active } from '../../agents/tree'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { NONE } from '../../core/store'
import type { LiveState } from '../../sessions/view'
import { Codicon } from '../../ui/icon'
import { usePortalContainer } from '../../ui/portal-container'
import './worker-details.css'

/** Keep the same trigger mounted when the last worker finishes. A focused
 * sidebar button should not drop keyboard focus into the document body. */
export const WorkerDetails = ({
  children,
  profile,
  session,
  state,
}: {
  readonly children: ReactElement
  readonly profile: string
  readonly session: SessionId
  readonly state: LiveState
}) => {
  const { conversations, look, t } = useServices()
  const simple = useStore(look, view => view.simple)
  const trees = useStore(conversations.delegations(profile), all => all.get(session) ?? NONE)
  // Keep finished siblings only while their delegation still has work.
  const tasks = trees.flatMap(tree =>
    tree.children.some(child => active(child.state)) ? tree.children : NONE,
  )
  const count = tasks.filter(task => active(task.state)).length
  const eligible = count > 0 && (state === 'working' || state === 'running')
  const [position, setPosition] = useState<{ side: 'left' | 'right'; gap: number } | null>(null)
  const container = usePortalContainer()
  const trigger = useRef<HTMLButtonElement>(null)
  const list = useRef<HTMLUListElement>(null)
  if (position && !eligible) setPosition(null)
  const show = (open: boolean) => {
    const button = trigger.current
    if (!open || !eligible || !button) return setPosition(null)
    // Clear the whole sidebar, including live labels and row actions.
    const row = button.getBoundingClientRect()
    const panel = button.closest('.portal-chats-panel')?.getBoundingClientRect() ?? row
    const rtl = getComputedStyle(button).direction === 'rtl'
    const edge = rtl ? row.left - panel.left : panel.right - row.right
    setPosition({ side: rtl ? 'left' : 'right', gap: 8 + Math.max(0, edge) })
  }
  const page = (event: KeyboardEvent) => {
    const node = list.current
    if (
      !node ||
      node.scrollHeight <= node.clientHeight ||
      event.defaultPrevented ||
      event.nativeEvent.isComposing ||
      event.metaKey ||
      event.altKey ||
      event.ctrlKey ||
      event.shiftKey
    )
      return
    if (event.key !== 'PageUp' && event.key !== 'PageDown') return
    event.preventDefault()
    event.stopPropagation()
    // Leave one task in view on the next page.
    node.scrollTop += (event.key === 'PageUp' ? -1 : 1) * Math.max(1, node.clientHeight - 44)
  }
  const heading =
    state === 'working'
      ? simple
        ? 'sidebar.row.popoverWorkingSimple'
        : 'sidebar.row.popoverWorkingAdvanced'
      : simple
        ? 'sidebar.row.popoverDelegatingSimple'
        : 'sidebar.row.popoverDelegatingAdvanced'
  return (
    <Tooltip.Provider delayDuration={280} skipDelayDuration={0}>
      <Tooltip.Root open={!!position} onOpenChange={show}>
        <Tooltip.Trigger asChild ref={trigger} onKeyDown={page}>
          {children}
        </Tooltip.Trigger>
        {position && (
          <Tooltip.Portal container={container}>
            <Tooltip.Content
              side={position.side}
              sideOffset={position.gap}
              collisionPadding={8}
              className="portal-worker-details"
            >
              <div>{t.t(heading, { count })}</div>
              <ul ref={list}>
                {tasks.map(task => {
                  const running = active(task.state)
                  const done = task.state.kind === 'succeeded'
                  const title = simple ? task.goal : task.subagent + ' · ' + task.goal
                  return (
                    <li key={task.subagent} data-worker={running ? 'running' : done ? 'done' : 'failed'}>
                      <Codicon name={running ? 'loading' : done ? 'pass' : 'error'} />
                      <span title={title}>{title}</span>
                      <small>
                        {t.t(
                          running
                            ? 'sidebar.row.taskStatusRunning'
                            : done
                              ? 'sidebar.row.taskStatusDone'
                              : 'common.failed',
                        )}
                      </small>
                    </li>
                  )
                })}
              </ul>
            </Tooltip.Content>
          </Tooltip.Portal>
        )}
      </Tooltip.Root>
    </Tooltip.Provider>
  )
}
