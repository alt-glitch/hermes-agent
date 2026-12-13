import { ContextMenu } from 'radix-ui'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { buttonVariants } from '../ui/button'
import { cn } from '../ui/cn'
import { useServices } from '../app/services'
import { startAgentChat } from '../commands/actions'
import { useCommands } from '../commands/commands'
import { dragNewChat } from '../panes/new-chat-drag'
import { edges, type Edge } from '../panes/split'
import { Codicon } from '../ui/icon'

/** Right click opens a directional split menu. A drag pins the agent at
 * pointer down. A plain click uses the same command as the keyboard. */
export const NewChatSource = ({
  children,
  profile,
}: {
  readonly children: ReactNode
  readonly profile: string
}) => {
  const { t, workspace, route } = useServices()
  const { tabs } = workspace
  const { context } = useCommands()
  const stop = useRef<(() => void) | null>(null)
  const dragged = useRef(false)
  const [menu, setMenu] = useState(0)
  useEffect(() => () => stop.current?.(), [profile, tabs])
  const label = t.t('sidebar.nav.new-session')
  const split = (side: Edge) => {
    tabs.placeDraft(profile, tabs.state.get().active, side)
    requestAnimationFrame(context.focusComposer)
  }
  return (
    <ContextMenu.Root key={profile + '!' + menu}>
      <ContextMenu.Trigger asChild>
        <button
          aria-label={label}
          data-tour="sidebar-nav-new-session"
          className={cn(buttonVariants({ variant: 'ghost' }), 'portal-new-session-main')}
          type="button"
          onPointerDown={event => {
            if (!event.isPrimary || event.button !== 0) return
            stop.current?.()
            dragged.current = false
            const initial = route.get()
            if (initial.kind !== 'session' && initial.kind !== 'new-chat') return
            const deck = tabs.state.get()
            stop.current = dragNewChat(
              event,
              deck,
              label,
              consumeClick => {
                stop.current = null
                dragged.current = consumeClick
              },
              target => {
                if (route.get() !== initial || tabs.state.get() !== deck) return
                tabs.placeDraft(profile, target.group, target.side, target.index)
                requestAnimationFrame(context.focusComposer)
              },
            )
          }}
          onClick={event => {
            if (dragged.current && event.detail !== 0) {
              event.preventDefault()
              event.stopPropagation()
              return
            }
            startAgentChat(context, profile, event)
          }}
        >
          {children}
        </button>
      </ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content className="menu" aria-label={label}>
          <ContextMenu.Sub>
            <ContextMenu.SubTrigger
              className="menu-item"
              onClick={event => {
                event.preventDefault()
                split('right')
                setMenu(value => value + 1)
              }}
            >
              <Codicon name="split-horizontal" />
              <span>{t.t('sidebar.row.openInSplit')}</span>
              <Codicon name="chevron-right" className="menu-more" />
            </ContextMenu.SubTrigger>
            <ContextMenu.Portal>
              <ContextMenu.SubContent className="menu" collisionPadding={8} sideOffset={4}>
                {edges.map(({ side, icon, label: direction }) => (
                  <ContextMenu.Item className="menu-item" key={side} onSelect={() => split(side)}>
                    <Codicon name={icon} />
                    {direction}
                  </ContextMenu.Item>
                ))}
              </ContextMenu.SubContent>
            </ContextMenu.Portal>
          </ContextMenu.Sub>
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  )
}
