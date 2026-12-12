import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useServices, type Services } from '../app/services'
import { Codicon } from '../ui/icon'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { FilePreview } from '../workspace/preview'
import { unwrap } from '../workspace/watch'
import { useAvailable } from './use-outputs'
import { available, isUpload, localPath, type LibraryItem } from './library'
import { served, readRemote, remoteUrl } from './remote'
import { DeliveredPreview } from './remote-preview'
import { ImageSteps, ImageZoom } from './gallery'

export const openChat = (services: Services, item: LibraryItem) => {
  const { owner, sessionId } = item.chat
  if (owner.connection !== services.backends.connection) {
    services.toasts.show({ kind: 'error', message: services.t.t('artifacts.openFailed') })
    return
  }
  services.navigate({
    kind: 'session',
    session: sessionId,
    owner: owner.profile === services.backends.home() ? null : owner,
  })
}

const web = (item: LibraryItem) => /^https?:\/\//i.test(item.value)

export const openWeb = async ({ bridge, t, toasts }: Services, item: LibraryItem) => {
  try {
    if (web(item) && (await bridge.invoke('shell.openExternal', { url: item.value }))) return
    throw new Error(item.label)
  } catch (error) {
    toasts.show({
      kind: 'error',
      title: t.t('artifacts.openFailed'),
      message: error instanceof Error ? error.message : String(error),
    })
  }
}

export const Copy = ({ item }: { readonly item: LibraryItem }) => {
  const { t, bridge } = useServices()
  const label = t.t(web(item) ? 'artifacts.copyUrl' : 'artifacts.copyPath')
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={() => bridge.send('clipboard.writeText', { text: item.value })}
    >
      <Codicon name="copy" />
    </button>
  )
}

interface PictureProps {
  readonly item: LibraryItem
  readonly full?: boolean
  readonly wrap?: (image: ReactNode) => ReactNode
}

/** Never turn imported or remote file paths into a browser URL. Network
 * images are requested only when the user explicitly opens one. */
export const Picture = (props: PictureProps) => {
  const { t } = useServices()
  return useAvailable(props.item) ? (
    <LoadedPicture {...props} />
  ) : (
    <span>{t.t('features.library.imageUnavailable')}</span>
  )
}

const LoadedPicture = ({ item, full = false, wrap }: PictureProps) => {
  const { bridge, backends, t } = useServices()
  const [failed, setFailed] = useState(false)
  const [image, setImage] = useState<string | null>(null)
  const path = localPath(item)
  const target = served(item)
  const { chat, identity, message, value, source, reader } = item
  useEffect(() => {
    if (!target && !path) return
    let current = true
    setFailed(false)
    setImage(null)
    const load = async () => {
      if (path) return unwrap(await bridge.invoke('fs.readDataUrl', { path }))
      if (!target) return null
      const file = await readRemote(backends, { chat, identity, message, value, source, reader }, !full)
      return { mime: file.mime, dataUrl: remoteUrl(file) }
    }
    void load().then(
      file => {
        if (!current) return undefined
        if (file?.mime.startsWith('image/')) setImage(file.dataUrl)
        else setFailed(true)
        return undefined
      },
      () => {
        if (current) setFailed(true)
      },
    )
    return () => {
      current = false
    }
  }, [bridge, backends, path, target, full, chat, identity, message, value, source, reader])
  const src = item.value.startsWith('data:image/') || (full && web(item)) ? item.value : image
  if (failed || (src === null && full && path === null && !target))
    return <span>{t.t('features.library.imageUnavailable')}</span>
  if (!src) return <Codicon name="file-media" size="24px" />
  const imageElement = (
    <img
      src={src}
      alt={item.label}
      decoding="async"
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
    />
  )
  return wrap ? wrap(imageElement) : imageElement
}

export const download = async (services: Services, item: LibraryItem) => {
  const { bridge, t, toasts } = services
  const path = localPath(item)
  try {
    if (web(item)) {
      if (item.kind !== 'image') return openWeb(services, item)
      await bridge.invoke('image.save', { url: item.value })
      return
    }
    if (!available(item, services.backends)) throw new Error(t.t('fileMenu.revealUnavailable'))
    const link = document.createElement('a')
    link.download = item.label
    if (path !== null) link.href = unwrap(await bridge.invoke('fs.readDataUrl', { path })).dataUrl
    else if (item.value.startsWith('data:image/')) link.href = item.value
    else if (served(item)) link.href = remoteUrl(await readRemote(services.backends, item))
    else throw new Error(t.t('fileMenu.revealUnavailable'))
    if (!available(item, services.backends)) throw new Error(t.t('fileMenu.revealUnavailable'))
    link.click()
  } catch (error) {
    toasts.show({
      kind: 'error',
      title: t.t('fileMenu.downloadFailed'),
      message: error instanceof Error ? error.message : String(error),
    })
  }
}

export const ItemPreview = ({
  item,
  images,
  select,
  inline = false,
  restore,
}: {
  readonly item: LibraryItem
  readonly inline?: boolean
  readonly restore?: () => void
  readonly images: readonly LibraryItem[]
  readonly select: (key: string | null) => void
}) => {
  const services = useServices()
  const { t, bridge } = services
  const [scale, setScale] = useState<number | null>(null)
  const [source, setSource] = useState(false)
  const [expanded, expand] = useState(false)
  const title = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    title.current?.focus({ preventScroll: true })
  }, [])
  useEffect(() => setScale(null), [item.key])
  const close = () => select(null)
  const ready = useAvailable(item)
  const path = ready ? localPath(item) : null
  const image = item.kind === 'image'
  const index = images.findIndex(row => row.key === item.key)
  const change = (by: number) => {
    const next = images[index + by]
    if (next) select(next.key)
  }
  const keys = (event: KeyboardEvent<HTMLElement>) => {
    if (expanded || event.defaultPrevented) return
    if (event.key === 'Escape' && inline) {
      event.preventDefault()
      close()
    }
    if (!image || (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft')) return
    event.preventDefault()
    const step = event.key === 'ArrowRight' ? 1 : -1
    change(getComputedStyle(event.currentTarget).direction === 'rtl' ? -step : step)
  }
  const description = isUpload(item) || item.value.startsWith('data:') ? item.title : item.value
  const dimension = (scale ?? 1) * 100 + '%'
  const size = { width: dimension, height: dimension }
  const steps = <ImageSteps count={images.length} index={index} change={change} />
  const zoom = (
    <ImageZoom scale={scale} setScale={setScale} {...(inline ? { fit: () => setScale(null) } : {})} />
  )
  const body = (
    <>
      {image ? (
        inline ? (
          <div className="library-stage">
            <div className="library-image-view">
              <Picture
                key={item.key}
                item={item}
                full
                wrap={photo => (
                  <button
                    ref={trigger}
                    type="button"
                    aria-label={t.t('features.library.enlarge')}
                    style={size}
                    onClick={() => expand(true)}
                  >
                    {photo}
                  </button>
                )}
              />
            </div>
            <div className="library-zoom">{zoom}</div>
          </div>
        ) : (
          <div className="library-image-view">
            <div style={size}>
              <Picture key={item.key} item={item} full />
            </div>
          </div>
        )
      ) : ready && inline ? (
        <DeliveredPreview item={item} markdownSource={source} />
      ) : path ? (
        <FilePreview key={path} path={path} profile={item.chat.owner.profile} close={close} />
      ) : ready && served(item) ? (
        <DeliveredPreview item={item} />
      ) : (
        <p>{t.t('fileMenu.revealUnavailable')}</p>
      )}
      <div className={inline ? 'library-meta' : 'library-tools'}>
        {inline ? (
          <dl>
            <div>
              <dt>{t.t('features.library.meta.chat')}</dt>
              <dd title={item.title}>{item.title}</dd>
            </div>
            <div>
              <dt>{t.t('features.library.meta.created')}</dt>
              <dd>{new Date(item.at * 1000).toLocaleString(t.locale)}</dd>
            </div>
            <div>
              <dt>{t.t('features.library.meta.path')}</dt>
              <dd title={description}>{item.value.startsWith('data:') ? item.label : description}</dd>
            </div>
          </dl>
        ) : (
          image && (
            <>
              {steps}
              {zoom}
            </>
          )
        )}
        <div className="library-actions">
          {!isUpload(item) && !item.value.startsWith('data:') && <Copy item={item} />}
          {path && (
            <button
              type="button"
              aria-label={t.t('sidebar.projects.reveal')}
              onClick={() => bridge.send('shell.reveal', { path })}
            >
              <Codicon name="folder-opened" />
            </button>
          )}
          {ready && web(item) && (
            <button
              type="button"
              aria-label={t.t('preview.openInBrowser')}
              onClick={() => void openWeb(services, item)}
            >
              <Codicon name="link-external" />
            </button>
          )}
          {ready && (path || item.value.startsWith('data:') || (web(item) && image) || served(item)) && (
            <button
              type="button"
              aria-label={t.t('features.library.download')}
              onClick={() => void download(services, item)}
            >
              <Codicon name="desktop-download" />
            </button>
          )}
          {inline && !image && path && (
            <button type="button" ref={trigger} onClick={() => expand(true)}>
              {t.t('statusStack.coding.openFile')}
            </button>
          )}
          <button
            className="library-chat"
            type="button"
            aria-label={t.t('features.library.openChat')}
            onClick={() => {
              close()
              openChat(services, item)
            }}
          >
            <Codicon name="comment" />
            <span>{inline ? t.t('features.library.openChat') : item.title}</span>
          </button>
        </div>
      </div>
    </>
  )
  if (inline) {
    return (
      <div className="library-preview library-detail" onKeyDown={keys}>
        <header>
          <button type="button" onClick={close}>
            <Codicon name="chevron-left" />
            {t.t('common.back')}
          </button>
          <div className="library-heading">
            <h1 ref={title} tabIndex={-1}>
              {item.label}
            </h1>
            {!image && <small>Markdown</small>}
          </div>
          {image ? (
            <div className="library-tools">{steps}</div>
          ) : (
            <div className="library-mode">
              <button type="button" aria-pressed={!source} onClick={() => setSource(false)}>
                {t.t('preview.tab')}
              </button>
              <button type="button" aria-pressed={source} onClick={() => setSource(true)}>
                {t.t('catalog.source')}
              </button>
            </div>
          )}
        </header>
        {body}
        {image && images.length > 1 && (
          <div className="library-strip" role="group" aria-label={t.t('features.library.thumbnails')}>
            {images.slice(Math.max(index - 5, 0), index + 6).map(row => (
              <button
                type="button"
                key={row.key}
                aria-label={row.label}
                aria-current={row.key === item.key ? 'true' : undefined}
                onClick={() => select(row.key)}
              >
                <Picture item={row} />
              </button>
            ))}
          </div>
        )}
        {expanded && (
          <ItemPreview
            item={item}
            images={images}
            select={key => (key === null ? expand(false) : select(key))}
            restore={() => (trigger.current ?? title.current)?.focus()}
          />
        )}
      </div>
    )
  }
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open) close()
      }}
    >
      <DialogContent
        closeLabel={image || !path ? t.t('common.close') : null}
        className="max-w-[min(92vw,65rem)]"
        bodyClassName="library-preview"
        onKeyDown={keys}
        onCloseAutoFocus={event => {
          if (restore) {
            event.preventDefault()
            restore()
          }
        }}
      >
        <div className="library-heading">
          <DialogTitle>{item.label}</DialogTitle>
          <DialogDescription className="truncate">{description}</DialogDescription>
        </div>
        {body}
      </DialogContent>
    </Dialog>
  )
}
