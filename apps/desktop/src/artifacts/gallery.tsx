import { useRef, useState } from 'react'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import './library.css'

export const GalleryControls = ({
  count,
  index,
  scale,
  change,
  setScale,
  wrap = false,
}: {
  readonly count: number
  readonly index: number
  readonly scale: number
  readonly change: (by: number) => void
  readonly setScale: (scale: number) => void
  readonly wrap?: boolean
}) => {
  const { t } = useServices()
  return (
    <>
      {count > 1 && (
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

export const Gallery = ({
  images,
  index,
  title,
  select,
}: {
  readonly images: readonly string[]
  readonly index: number
  readonly title: string
  readonly select: (next: number | null) => void
}) => {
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
  const action = async (copy: boolean) => {
    try {
      if (network) {
        if (await bridge.invoke('shell.openExternal', { url: src })) return
        throw new Error(title)
      }
      if (!image.current) return
      const dataUrl = png(image.current)
      if (copy) {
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
        title: t.t('artifacts.openFailed'),
        message: error instanceof Error ? error.message : String(error),
      })
    }
  }
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open) select(null)
      }}
    >
      <DialogContent
        closeLabel={t.t('common.close')}
        className="max-w-[min(92vw,65rem)]"
        bodyClassName="library-preview"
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
          <GalleryControls
            wrap
            count={images.length}
            index={index}
            scale={scale}
            setScale={setScale}
            change={change}
          />
          {!network && (
            <button
              type="button"
              disabled={!ready}
              aria-label={t.t('common.copy')}
              onClick={() => void action(true)}
            >
              <Codicon name="copy" />
            </button>
          )}
          <button
            type="button"
            disabled={!network && !ready}
            aria-label={t.t(network ? 'preview.openInBrowser' : 'features.library.download')}
            onClick={() => void action(false)}
          >
            <Codicon name={network ? 'link-external' : 'desktop-download'} />
          </button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
