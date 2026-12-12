import { parseId } from '@hermes/wire'
import { useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { ThreadSession } from '../conversation/thread-session'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { Codicon } from '../ui/icon'
import { unwrap } from '../workspace/watch'
import { AssistantMessage } from './card'
import { download, ItemPreview, openWeb, Picture } from './item-preview'
import { localPath, type LibraryItem } from './library'
import { mediaPath, widgetHeight } from './media'
import { readRemote, remote, remoteUrl } from './remote'
import { useOutputs } from './use-outputs'
import { Widget } from './widget'
import './inline-delivery.css'

const playable = /\.(?:mp3|m4a|ogg|wav|flac|opus|mp4|m4v|webm|mov|mkv|avi)$/i

const Player = ({ item }: { readonly item: LibraryItem }) => {
  const { bridge, backends } = useServices()
  const content = useMemo(
    () =>
      createResource(async () => {
        const path = localPath(item)
        if (path) {
          const file = unwrap(await bridge.invoke('fs.readDataUrl', { path }))
          return { mime: file.mime, src: file.dataUrl }
        }
        if (!remote(item)) return null
        const file = await readRemote(backends, item)
        return { mime: file.mime, src: remoteUrl(file) }
      }),
    [backends, bridge, item],
  )
  useEffect(() => {
    void content.load(item.key)
  }, [content, item.key])
  const file = useStore(content.state).value
  if (file?.mime.startsWith('audio/')) return <audio controls preload="metadata" src={file.src} />
  if (file?.mime.startsWith('video/')) return <video controls preload="metadata" src={file.src} />
  return null
}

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
  const [chosen, select] = useState<string | null>(null)
  const item = state.value?.find(entry => entry.value === path || entry.identity === path)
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

/** A Markdown target can only select a delivered item. No arbitrary href
 * reaches the filesystem, including when another pane owns the keyboard. */
export const InlineDelivery = ({
  href,
  children,
}: {
  readonly href: string | undefined
  readonly children?: ReactNode
}) => {
  const live = useContext(ThreadSession)
  const message = useContext(AssistantMessage)
  const path = mediaPath(href)
  if (!live || !message || !path || !href) return <span>{children}</span>
  return (
    <Delivery live={live} message={message} path={path} height={widgetHeight(href)}>
      {children}
    </Delivery>
  )
}
