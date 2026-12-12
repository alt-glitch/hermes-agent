import type { ArtifactFile, Attachment } from '@hermes/wire'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { saveFile, saveWithFeedback } from '../artifacts/download'
import { ImageZoom } from '../artifacts/gallery'
import { remotePreview, remoteUrl } from '../artifacts/remote'
import { RemoteFileContent } from '../artifacts/remote-preview'
import { useStore } from '../core/react'
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from '../ui/dialog'
import { Codicon } from '../ui/icon'

type Upload = { readonly profile: string; readonly file: Attachment }

// The server owns the staged copy. A local path may already contain something else.
// Keep bytes only for this mounted receipt, and drop the full file on dialog close.
const useStagedFile = (
  { profile, file: { id, name, mime, size } }: Upload,
  thumbnail: boolean,
  available?: (ready: boolean) => void,
) => {
  const { backends } = useServices()
  const [result, setResult] = useState<ArtifactFile | null | 'missing'>(null)
  useEffect(() => {
    let active = true
    const read = async () => {
      try {
        const client = await backends.client(profile)
        if (!active) return
        const reply = await client.call('attachments.preview', {
          attachment: { id, name, mime, size },
          thumbnail,
        })
        if (active) {
          available?.(true)
          setResult(reply)
        }
      } catch {
        if (active) {
          available?.(false)
          setResult('missing')
        }
      }
    }
    void read()
    return () => {
      active = false
    }
  }, [backends, profile, id, name, mime, size, thumbnail, available])
  return result
}

const Thumbnail = (upload: Upload) => {
  const file = useStagedFile(upload, true)
  return file && file !== 'missing' && file.mime.startsWith('image/') ? (
    <img alt="" src={remoteUrl(file)} />
  ) : (
    <Codicon name="file-media" />
  )
}

const Preview = (upload: Upload & { readonly available: (ready: boolean) => void }) => {
  const services = useServices()
  const { t } = services
  const {
    profile,
    file: { name },
  } = upload
  const file = useStagedFile(upload, false, upload.available)
  const [scale, setScale] = useState(1)
  if (file === 'missing') return <p role="alert">{t.t('rightSidebar.couldNotPreview', { path: name })}</p>
  if (!file) return <p>{t.t('preview.loading')}</p>
  const view = remotePreview(file)
  const dimension = scale * 100 + '%'
  return (
    <>
      {view.kind === 'image' ? (
        <div className="library-image-view">
          <div style={{ width: dimension, height: dimension }}>
            <img src={view.src} alt={name} />
          </div>
        </div>
      ) : (
        <div className="workspace-source">
          <RemoteFileContent file={view} name={name} />
        </div>
      )}
      <div className="library-actions">
        {view.kind === 'image' && <ImageZoom scale={scale} setScale={setScale} />}
        <button
          aria-label={t.t('features.library.download')}
          type="button"
          onClick={() =>
            void saveWithFeedback(services, name, () => {
              if (!services.backends.attached(profile).get())
                throw new Error(t.t('fileMenu.revealUnavailable'))
              return saveFile(services, profile, name, { inline: file.data })
            })
          }
        >
          <Codicon name="desktop-download" />
        </button>
      </div>
    </>
  )
}

export const AttachmentTile = (upload: Upload) => {
  const { backends, t } = useServices()
  const { profile, file } = upload
  const attached = useStore(backends.attached(profile))
  const [available, setAvailable] = useState(true)
  const [open, setOpen] = useState(false)
  const image = file.mime.startsWith('image/')
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <button
          aria-label={t.t('composer.previewLabel', { label: file.name })}
          className="composer-attachment-tile"
          type="button"
        >
          <span aria-hidden className="composer-attachment-icon">
            {image && available && attached ? (
              <Thumbnail {...upload} />
            ) : (
              <Codicon name={image ? 'file-media' : file.mime.startsWith('text/') ? 'file-text' : 'file'} />
            )}
          </span>
          <span className="composer-attachment-label">{file.name}</span>
        </button>
      </DialogTrigger>
      <DialogContent
        closeLabel={t.t('common.close')}
        className="max-w-[min(92vw,65rem)]"
        bodyClassName="library-preview composer-attachment-preview"
      >
        <div className="library-heading">
          <DialogTitle className="truncate">{file.name}</DialogTitle>
          <DialogDescription className="truncate">{file.mime}</DialogDescription>
        </div>
        {open &&
          (attached ? (
            <Preview {...upload} available={setAvailable} />
          ) : (
            <p role="alert">{t.t('fileMenu.revealUnavailable')}</p>
          ))}
      </DialogContent>
    </Dialog>
  )
}
