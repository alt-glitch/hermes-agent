import type { MouseEventHandler } from 'react'
import { Tooltip } from 'radix-ui'
import { PlatformIcon } from '../../messaging/platform-icon'
import { usePortalContainer } from '../../ui/portal-container'

/** An independent keyboard target next to the time, outside the chat button. */
export const SourceBadge = ({
  source,
  open,
}: {
  readonly source: { id: string; label: string }
  readonly open: MouseEventHandler<HTMLButtonElement>
}) => {
  const container = usePortalContainer()
  return (
    <Tooltip.Provider delayDuration={240}>
      <Tooltip.Root>
        <Tooltip.Trigger
          type="button"
          aria-label={source.label}
          className="portal-session-source-badge"
          data-messaging-source={source.id}
          onClick={open}
        >
          <PlatformIcon platform={source.id} size={14} />
        </Tooltip.Trigger>
        <Tooltip.Portal container={container}>
          <Tooltip.Content side="top" sideOffset={5} className="portal-source-tooltip">
            {source.label}
          </Tooltip.Content>
        </Tooltip.Portal>
      </Tooltip.Root>
    </Tooltip.Provider>
  )
}
