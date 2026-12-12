import { createContext, useContext, useMemo, useRef, useState, type ReactNode } from 'react'
import { createStore } from '../core/store'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { usePortalContainer } from '../ui/portal-container'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import './library.css'

export const ImageSteps = ({
  count,
  index,
  change,
  wrap = false,
}: {
  readonly count: number
  readonly index: number
  readonly change: (by: number) => void
  readonly wrap?: boolean
}) => {
  const { t } = useServices()
  if (count <= 1) return null
  return (
    <>
      <button
        type="button"
        aria-label={t.t('features.library.previousImage')}
        disabled={!wrap && index === 0}
        onClick={() => change(-1)}
      >
        <Codicon name="chevron-left" />
      </button>
      <span>{t.t('features.library.position', { index: index + 1, total: count })}</span>
      <button
        type="button"
        aria-label={t.t('features.library.nextImage')}
        disabled={!wrap && index === count - 1}
        onClick={() => change(1)}
      >
        <Codicon name="chevron-right" />
      </button>
    </>
  )
}

const librarySteps = [0.5, 0.75, 1, 1.5, 2, 3]

export const ImageZoom = ({
  scale,
  setScale,
  fit,
}: {
  readonly scale: number | null
  readonly setScale: (scale: number) => void
  readonly fit?: () => void
}) => {
  const { t } = useServices()
  const current = scale ?? 1
  const smaller = fit
    ? librarySteps.findLast(step => step < current)
    : current > 0.25
      ? current - 0.25
      : undefined
  const larger = fit ? librarySteps.find(step => step > current) : current < 5 ? current + 0.25 : undefined
  return (
    <>
      <button
        type="button"
        aria-label={t.t('features.library.zoomOut')}
        disabled={smaller === undefined}
        onClick={() => smaller !== undefined && setScale(smaller)}
      >
        <Codicon name="zoom-out" />
      </button>
      <button
        type="button"
        aria-label={t.t('features.library.fit')}
        aria-pressed={fit ? scale === null : undefined}
        onClick={fit ?? (() => setScale(1))}
      >
        {fit && scale === null ? t.t('features.library.fit') : Math.round(current * 100) + '%'}
      </button>
      <button
        type="button"
        aria-label={t.t('features.library.zoomIn')}
        disabled={larger === undefined}
        onClick={() => larger !== undefined && setScale(larger)}
      >
        <Codicon name="zoom-in" />
      </button>
    </>
  )
}

/** Rasterize only the inert image. SVG elements and scripts never enter
 * the renderer DOM, the clipboard or the downloaded PNG. */
export const png = (img: HTMLImageElement): string => {
  const canvas = document.createElement('canvas')
  const scale = Math.min(2, 4096 / Math.max(img.naturalWidth, img.naturalHeight))
  canvas.width = Math.ceil(img.naturalWidth * scale)
  canvas.height = Math.ceil(img.naturalHeight * scale)
  const context = canvas.getContext('2d')
  if (!context || !canvas.width || !canvas.height) throw new Error(img.alt)
  context.drawImage(img, 0, 0, canvas.width, canvas.height)
  return canvas.toDataURL('image/png')
}

interface Preview {
  readonly images: readonly string[]
  readonly index: number
  readonly title: string
  readonly returnTo: () => HTMLButtonElement | null
}

const ShowImages = createContext<((preview: Preview) => void) | null>(null)

/** The dialog belongs to this pane's conversation, not a Markdown leaf that
 * a diagram redraw or a reparse can unmount. No state crosses live owners. */
export const ThreadGallery = ({
  live,
  children,
}: {
  readonly live: LiveSession
  readonly children: ReactNode
}) => {
  const previews = useMemo(() => createStore<Preview | null>(null), [live])
  const current = useStore(previews)
  return (
    <ShowImages value={previews.set}>
      {children}
      {current && (
        <Gallery
          preview={current}
          close={() => {
            if (previews.get() === current) previews.set(null)
          }}
        />
      )}
    </ShowImages>
  )
}

/** Documents in a separate pane or nested dialog own their preview locally. */
export const useGallery = () => {
  const show = useContext(ShowImages)
  const nested = usePortalContainer()
  const [local, setLocal] = useState<Preview | null>(null)
  return {
    open: show && !nested ? show : setLocal,
    dialog: local && <Gallery preview={local} close={() => setLocal(null)} />,
  }
}

const Gallery = ({ preview, close }: { readonly preview: Preview; readonly close: () => void }) => {
  const { images, title } = preview
  const [index, select] = useState(preview.index)
  const { t, bridge, toasts } = useServices()
  const [scale, setScale] = useState(1)
  const image = useRef<HTMLImageElement>(null)
  const [ready, setReady] = useState(false)
  const src = images[index]
  if (!src) return null
  const change = (by: number) => {
    if (images.length <= 1) return
    setScale(1)
    setReady(false)
    select((images.length + index + by) % images.length)
  }
  const network = /^https?:\/\//i.test(src)
  const action = async (kind: 'copy' | 'open' | 'download') => {
    try {
      if (kind === 'open') {
        if (await bridge.invoke('shell.openExternal', { url: src })) return
        throw new Error(title)
      }
      if (network) {
        await bridge.invoke('image.save', { url: src })
        return
      }
      if (!image.current) return
      const dataUrl = png(image.current)
      if (kind === 'copy') {
        await bridge.invoke('clipboard.writeImage', { dataUrl })
        toasts.show({ kind: 'success', message: t.t('common.copied') })
      } else {
        const a = document.createElement('a')
        a.href = dataUrl
        a.download = 'image.png'
        a.click()
      }
    } catch (error) {
      toasts.show({
        kind: 'error',
        title: t.t(kind === 'download' ? 'fileMenu.downloadFailed' : 'artifacts.openFailed'),
        message: error instanceof Error ? error.message : String(error),
      })
    }
  }
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open) close()
      }}
    >
      <DialogContent
        closeLabel={t.t('common.close')}
        className="max-w-[min(92vw,65rem)]"
        bodyClassName="library-preview"
        onCloseAutoFocus={event => {
          const opener = preview.returnTo()
          if (opener?.isConnected) {
            event.preventDefault()
            opener.focus({ preventScroll: true })
          }
        }}
        onKeyDown={event => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          event.preventDefault()
          const by = event.key === 'ArrowLeft' ? -1 : 1
          change(getComputedStyle(event.currentTarget).direction === 'rtl' ? -by : by)
        }}
      >
        <div className="library-heading">
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription className="truncate">
            {network ? src : t.t('features.library.position', { index: index + 1, total: images.length })}
          </DialogDescription>
        </div>
        <div className="library-image-view">
          <div style={{ width: scale * 100 + '%', height: scale * 100 + '%' }}>
            <img
              key={src}
              src={src}
              ref={image}
              alt={title}
              referrerPolicy="no-referrer"
              onLoad={() => setReady(true)}
            />
          </div>
        </div>
        <div className="library-tools">
          <ImageSteps count={images.length} index={index} change={change} wrap />
          <ImageZoom scale={scale} setScale={setScale} />
          {!network && (
            <button
              type="button"
              disabled={!ready}
              aria-label={t.t('common.copy')}
              onClick={() => void action('copy')}
            >
              <Codicon name="copy" />
            </button>
          )}
          {network && (
            <button
              type="button"
              aria-label={t.t('preview.openInBrowser')}
              onClick={() => void action('open')}
            >
              <Codicon name="link-external" />
            </button>
          )}
          <button
            type="button"
            disabled={!ready}
            aria-label={t.t('features.library.download')}
            onClick={() => void action('download')}
          >
            <Codicon name="desktop-download" />
          </button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
