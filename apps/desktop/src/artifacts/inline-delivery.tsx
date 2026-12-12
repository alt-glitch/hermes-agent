import { parseId, type MessageId } from '@hermes/wire'
import { useContext, useMemo, useState, type ReactNode } from 'react'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { ThreadSession } from '../conversation/thread-session'
import { owner } from '../core/ids'
import type { LiveSession } from '../session/live'
import { sessionTitle } from '../sessions/title'
import { Codicon } from '../ui/icon'
import { AssistantMessage } from './card'
import { download, ItemPreview, openWeb, Picture } from './item-preview'
import { Player, playable } from './player'
import type { LibraryItem } from './library'
import { fileReference, mediaPath, widgetHeight } from './media'
import { useAvailable, useOutputs } from './use-outputs'
import { Widget } from './widget'
import './inline-delivery.css'

const Delivery = ({
  live,
  path,
  message,
  height,
  children,
}: {
  readonly live: LiveSession
  readonly path: string
  readonly message: string
  readonly height: number | null
  readonly children?: ReactNode
}) => {
  const services = useServices()
  const { t } = services
  const profile = useChatProfile()
  const { state, retry } = useOutputs(live, profile)
  const item = state.value?.find(entry => entry.value === path || entry.identity === path)
  const ready = useAvailable(item)
  const [chosen, select] = useState<string | null>(null)
  const selected = chosen && state.value?.find(entry => entry.key === chosen)
  if (!item)
    return (
      <span>
        {children}
        {state.status === 'failed' && (
          <button type="button" onClick={retry}>
            {t.t('common.retry')}
          </button>
        )}
      </span>
    )
  const origin = parseId('MessageId', message)
  if (!ready) return <span title={t.t('fileMenu.revealUnavailable')}>{item.label}</span>
  if (height !== null && origin && item.kind === 'file' && /\.(?:html?|xhtml)$/i.test(item.label))
    return (
      <Widget
        key={item.key + '/' + message}
        live={live}
        item={item}
        message={origin}
        initialHeight={height}
      />
    )
  const image = item.kind === 'image'
  const link = item.kind === 'link'
  const open = () => (link ? void openWeb(services, item) : select(item.key))
  return (
    <span className="inline-delivery">
      {playable.test(item.label) && !link && <Player item={item} />}
      <span>
        <button type="button" onClick={open} title={item.label}>
          {image ? <Picture item={item} /> : <Codicon name={link ? 'link-external' : 'file-text'} />}
          <strong>{item.label}</strong>
        </button>
        {!link && (
          <button
            type="button"
            aria-label={t.t('features.library.download')}
            onClick={() => void download(services, item)}
          >
            <Codicon name="desktop-download" />
          </button>
        )}
      </span>
      {selected && (
        <ItemPreview
          item={selected}
          images={state.value?.filter(entry => entry.kind === 'image') ?? []}
          select={select}
        />
      )}
    </span>
  )
}

const LinkedFile = ({
  live,
  message,
  path,
  identity,
  children,
}: {
  readonly live: LiveSession
  readonly message: MessageId
  readonly path: string
  readonly identity: string
  readonly children: ReactNode
}) => {
  const { backends } = useServices()
  const profile = useChatProfile()
  const [open, setOpen] = useState(false)
  const item = useMemo((): LibraryItem => {
    const header = live.transcript.get().header
    const label = path.split(/[\\/]/).at(-1) || path
    return {
      chat: { owner: owner(backends.connection, profile), sessionId: live.id },
      identity,
      message,
      label,
      value: path,
      kind: 'file',
      key: identity,
      source: null,
      cwd: null,
      at: 0,
      title: header ? sessionTitle(header) : label,
    }
  }, [live, profile, backends, identity, path, message])
  return (
    <>
      <button
        type="button"
        title={path}
        className="chat-file-link text-primary underline-offset-2 hover:underline"
        onClick={() => setOpen(true)}
      >
        {children} <Codicon name="file-text" />
      </button>
      {open && <ItemPreview item={item} images={[]} select={() => setOpen(false)} />}
    </>
  )
}

/** No arbitrary href reaches a filesystem. A link outside the delivery
 * index also needs a user click and a check against the exact stored row. */
export const InlineDelivery = ({
  href,
  children,
}: {
  readonly href: string | undefined
  readonly children?: ReactNode
}) => {
  const live = useContext(ThreadSession)
  const message = useContext(AssistantMessage)
  if (!live || !message || !href) return <span>{children}</span>
  const reference = fileReference(href)
  const origin = parseId('MessageId', message)
  if (reference && origin)
    return (
      <LinkedFile live={live} message={origin} {...reference}>
        {children}
      </LinkedFile>
    )
  const path = mediaPath(href)
  if (!path) return <span>{children}</span>
  return (
    <Delivery live={live} message={message} path={path} height={widgetHeight(href)}>
      {children}
    </Delivery>
  )
}
