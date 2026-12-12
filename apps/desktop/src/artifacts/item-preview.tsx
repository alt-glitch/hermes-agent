import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useServices, type Services } from '../app/services'
import { Codicon } from '../ui/icon'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { FilePreview } from '../workspace/preview'
import { unwrap } from '../workspace/watch'
import { localPath, type LibraryItem } from './library'
import { remote, readRemote, remoteUrl } from './remote'
import { RemotePreview } from './remote-preview'

export const openChat = (services: Services, item: LibraryItem) => {
  const { owner, sessionId } = item.chat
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

/** Never turn imported or remote file paths into a browser URL. Network
 * images are requested only when the user explicitly opens one. */
export const Picture = ({ item, full = false }: { readonly item: LibraryItem; readonly full?: boolean }) => {
  const { bridge, backends, t } = useServices()
  const [failed, setFailed] = useState(false)
  const [image, setImage] = useState<string | null>(null)
  const path = localPath(item)
  const target = remote(item)
  const { chat, identity, message, value } = item
  useEffect(() => {
    if (!target && !path) return
    let current = true
    setFailed(false)
    setImage(null)
    const load = async () => {
      if (path) return unwrap(await bridge.invoke('fs.readDataUrl', { path }))
      if (!target) return null
      const file = await readRemote(backends, { chat, identity, message, value }, !full)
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
  }, [bridge, backends, path, target, full, chat, identity, message, value])
  const src = item.value.startsWith('data:image/') || (full && web(item)) ? item.value : image
  if (failed || (src === null && full && path === null && !target))
    return <span>{t.t('features.library.imageUnavailable')}</span>
  if (!src) return <Codicon name="file-media" size="24px" />
  return (
    <img
      src={src}
      alt={item.label}
      decoding="async"
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
    />
  )
}

export const download = async (services: Services, item: LibraryItem) => {
  const { bridge, t, toasts } = services
  const path = localPath(item)
  if (web(item)) return openWeb(services, item)
  try {
    const link = document.createElement('a')
    link.download = item.label
    if (path !== null) link.href = unwrap(await bridge.invoke('fs.readDataUrl', { path })).dataUrl
    else if (item.value.startsWith('data:image/')) link.href = item.value
    else if (remote(item)) link.href = remoteUrl(await readRemote(services.backends, item))
    else throw new Error(t.t('fileMenu.revealUnavailable'))
    link.click()
  } catch (error) {
    toasts.show({
      kind: 'error',
      title: t.t('artifacts.openFailed'),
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
  const [scale, setScale] = useState(1)
  const [enlarged, enlarge] = useState(false)
  const title = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    title.current?.focus({ preventScroll: true })
  }, [])
  useEffect(() => setScale(1), [item.key])
  const close = () => select(null)
  const path = localPath(item)
  const image = item.kind === 'image'
  const index = images.findIndex(row => row.key === item.key)
  const change = (by: number) => {
    const next = images[index + by]
    if (next) select(next.key)
  }
  const keys = (event: KeyboardEvent<HTMLElement>) => {
    if (enlarged || event.defaultPrevented) return
    if (event.key === 'Escape' && inline) {
      event.preventDefault()
      close()
    }
    if (!image || (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft')) return
    event.preventDefault()
    const step = event.key === 'ArrowRight' ? 1 : -1
    change(getComputedStyle(event.currentTarget).direction === 'rtl' ? -step : step)
  }
  const description = item.value.startsWith('data:') ? item.title : item.value
  const size = { width: scale * 100 + '%', height: scale * 100 + '%' }
  const body = (
    <>
      {image ? (
        <div className="library-image-view">
          {inline ? (
            <button
              ref={trigger}
              type="button"
              aria-label={t.t('features.library.enlarge')}
              style={size}
              onClick={() => enlarge(true)}
            >
              <Picture key={item.key} item={item} full />
            </button>
          ) : (
            <div style={size}>
              <Picture key={item.key} item={item} full />
            </div>
          )}
        </div>
      ) : path ? (
        <FilePreview key={path} path={path} profile={item.chat.owner.profile} close={close} />
      ) : remote(item) ? (
        <RemotePreview item={item} />
      ) : (
        <p>{t.t('fileMenu.revealUnavailable')}</p>
      )}
      <div className="library-tools">
        {image && (
          <>
            {images.length > 1 && (
              <>
                <button
                  type="button"
                  aria-label={t.t('features.library.previousImage')}
                  disabled={index === 0}
                  onClick={() => change(-1)}
                >
                  <Codicon name="chevron-left" />
                </button>
                <span>{t.t('features.library.position', { index: index + 1, total: images.length })}</span>
                <button
                  type="button"
                  aria-label={t.t('features.library.nextImage')}
                  disabled={index === images.length - 1}
                  onClick={() => change(1)}
                >
                  <Codicon name="chevron-right" />
                </button>
              </>
            )}
            <button
              type="button"
              aria-label={t.t('features.library.zoomOut')}
              disabled={scale <= 0.25}
              onClick={() => setScale(scale - 0.25)}
            >
              <Codicon name="zoom-out" />
            </button>
            <button type="button" aria-label={t.t('features.library.fit')} onClick={() => setScale(1)}>
              {Math.round(scale * 100)}%
            </button>
            <button
              type="button"
              aria-label={t.t('features.library.zoomIn')}
              disabled={scale >= 5}
              onClick={() => setScale(scale + 0.25)}
            >
              <Codicon name="zoom-in" />
            </button>
          </>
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
          <span>{item.title}</span>
        </button>
        {!item.value.startsWith('data:') && <Copy item={item} />}
        {path && (
          <button
            type="button"
            aria-label={t.t('sidebar.projects.reveal')}
            onClick={() => bridge.send('shell.reveal', { path })}
          >
            <Codicon name="folder-opened" />
          </button>
        )}
        {(path || item.value.startsWith('data:') || web(item) || remote(item)) && (
          <button
            type="button"
            aria-label={t.t(web(item) ? 'preview.openInBrowser' : 'features.library.download')}
            onClick={() => void download(services, item)}
          >
            <Codicon name={web(item) ? 'link-external' : 'desktop-download'} />
          </button>
        )}
      </div>
    </>
  )
  if (inline) {
    const when = new Date(item.at * 1000).toLocaleString(t.locale)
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
            <small title={description}>
              {description} · {when}
            </small>
          </div>
        </header>
        {body}
        {image && images.length > 1 && (
          <div className="library-strip" role="group" aria-label={t.t('features.library.thumbnails')}>
            {images.slice(Math.max(index - 5, 0), index + 6).map(row => (
              <button
                type="button"
                key={row.key}
                aria-label={row.label}
                aria-pressed={row.key === item.key}
                onClick={() => select(row.key)}
              >
                <Picture item={row} />
              </button>
            ))}
          </div>
        )}
        {image && enlarged && (
          <ItemPreview
            item={item}
            images={images}
            select={key => (key === null ? enlarge(false) : select(key))}
            restore={() => trigger.current?.focus()}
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
