import type { DisplayStatus, WireClient } from '@hermes/wire'
import { Popover } from 'radix-ui'
import { useEffect, useState } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Codicon } from '../../ui/icon'
import { usePortalContainer } from '../../ui/portal-container'
import { openScreen } from '../../workspace/screen'
import './agent-screen.css'

/** Observe an existing secure transport only. No peer startup, viewer registration
 * or pictures while listing agents. An open viewer already knows the live status. */
/** `alone`: the agent has nothing else under its card, so the row brings the agent's body with it. */
export const AgentScreen = ({
  profile,
  alone = false,
}: {
  readonly profile: string
  readonly alone?: boolean
}) => {
  const { backends, workspace } = useServices()
  const attachment = useStore(backends.attached(profile), () => backends.screenAttachment(profile))
  const view = useStore(workspace.screen.view, current => (current?.profile === profile ? current : null))
  if (!attachment) return null
  const { client, sequence } = attachment
  if (!view) return <ObservedScreen key={sequence} profile={profile} client={client} alone={alone} />
  const status = view.frame?.status
  return status?.running ? (
    <ScreenRow key={status.generation} profile={profile} client={client} status={status} alone={alone} />
  ) : null
}

type Props = { readonly profile: string; readonly client: WireClient; readonly alone: boolean }

const ObservedScreen = ({ profile, client, alone }: Props) => {
  const { conversations } = useServices()
  const working = useStore(conversations.statuses(profile), states => states.size > 0)
  const [status, setStatus] = useState<DisplayStatus | null>(null)
  useEffect(() => {
    const socket = client.hello
    let disposed = false
    let timer: ReturnType<typeof setTimeout>
    const inspect = async () => {
      if (disposed || client.hello !== socket) return
      const next = await client.call('display.status').catch(() => null)
      if (disposed || client.hello !== socket) return
      setStatus(next)
      if (next && (working || next.running)) timer = setTimeout(() => void inspect(), 3000)
    }
    void inspect()
    return () => {
      disposed = true
      clearTimeout(timer)
    }
  }, [client, working])
  return status?.running ? (
    <ScreenRow key={status.generation} profile={profile} client={client} status={status} alone={alone} />
  ) : null
}

const ScreenRow = ({ profile, client, status, alone }: Props & { readonly status: DisplayStatus }) => {
  const services = useServices()
  const { t } = services
  const container = usePortalContainer()
  const held = status.control !== 'agent'
  const title = t.t('plugins.hermesBots.screen.portalTitle')
  const holder = t.t(
    status.control === 'self'
      ? 'plugins.hermesBots.screen.holderYou'
      : held
        ? 'plugins.hermesBots.screen.holderViewer'
        : 'plugins.hermesBots.screen.holderAgent',
  )
  const label = `${title} · ${holder}`
  const [preview, setPreview] = useState(false)
  const open = () => {
    setPreview(false)
    openScreen(services, profile)
  }
  const list = (
    // main's screen list (portal-agent-screen.tsx): a list of its own before the agent's chats.
    <div className="portal-agent-sessions portal-agent-screen">
      <div className="portal-agent-screen-row">
        <button type="button" onClick={open} aria-label={label}>
          <Codicon name="device-desktop" />
          <span>{title}</span>
          <small>{holder}</small>
        </button>
        {!held && (
          <Popover.Root open={preview} onOpenChange={setPreview}>
            <Popover.Trigger type="button" aria-label={`${t.t('sidebar.filter.preview')} · ${title}`}>
              <Codicon name="eye" />
            </Popover.Trigger>
            <Popover.Portal container={container}>
              <Popover.Content
                className="portal-screen-preview"
                side="right"
                sideOffset={8}
                collisionPadding={8}
                aria-label={label}
              >
                <Preview client={client} generation={status.generation} open={open} dismiss={setPreview} />
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
        )}
      </div>
    </div>
  )
  return alone ? <div className="portal-agent-body-clip portal-agent-chats">{list}</div> : list
}

const Preview = ({
  client,
  generation,
  open,
  dismiss,
}: {
  readonly client: WireClient
  readonly generation: string
  readonly open: () => void
  readonly dismiss: (shown: false) => void
}) => {
  const { t } = useServices()
  const [jpeg, setJpeg] = useState<string | null>(null)
  useEffect(() => {
    const socket = client.hello
    let disposed = false
    let timer: ReturnType<typeof setTimeout>
    const close = () => dismiss(false)
    const refresh = async () => {
      if (disposed || client.hello !== socket || document.hidden || !document.hasFocus()) return close()
      const frame = await client.call('display.thumbnail', { generation }).catch(() => null)
      if (disposed) return
      if (
        client.hello !== socket ||
        !frame?.jpeg ||
        frame.status.generation !== generation ||
        frame.status.control !== 'agent'
      )
        return close()
      setJpeg(frame.jpeg)
      timer = setTimeout(() => void refresh(), 3000)
    }
    window.addEventListener('blur', close)
    document.addEventListener('visibilitychange', close)
    void refresh()
    return () => {
      disposed = true
      window.removeEventListener('blur', close)
      document.removeEventListener('visibilitychange', close)
      clearTimeout(timer)
    }
  }, [client, generation, dismiss])
  return (
    <button type="button" onClick={open}>
      {jpeg ? (
        <img
          alt={t.t('plugins.hermesBots.screen.menu')}
          draggable={false}
          src={'data:image/jpeg;base64,' + jpeg}
        />
      ) : (
        t.t('plugins.hermesBots.screen.heroConnecting')
      )}
    </button>
  )
}
