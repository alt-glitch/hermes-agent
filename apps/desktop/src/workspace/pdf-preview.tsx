import { useEffect, useState } from 'react'
import { useServices } from '../app/services'

interface OpenedPdf {
  readonly input: string
  readonly target: { readonly name: string; readonly url: string } | null
}

/** Only the main process supplies this frame's URL and name. The viewer
 * must never navigate directly to a path or URL from an artifact. */
export const PdfPreview = ({ dataUrl, name }: { readonly dataUrl: string; readonly name: string }) => {
  const { bridge, t } = useServices()
  const [opened, setOpened] = useState<OpenedPdf | null>(null)
  useEffect(() => {
    let active = true
    let release: string | undefined
    const dispose = () => {
      active = false
      if (release) void bridge.invoke('fs.previewPdf', { release }).catch(() => undefined)
    }
    if (!navigator.pdfViewerEnabled) return undefined
    const open = async () => {
      const target = await bridge.invoke('fs.previewPdf', { dataUrl }).catch(() => null)
      release = target?.url
      if (active) setOpened({ input: dataUrl, target })
      else dispose()
    }
    void open()
    return dispose
  }, [bridge, dataUrl])

  if (navigator.pdfViewerEnabled && opened?.input !== dataUrl) return t.t('preview.loading')
  if (!opened?.target) return <p role="alert">{t.t('rightSidebar.couldNotPreview', { path: name })}</p>
  const { target } = opened
  return (
    <iframe
      className="workspace-pdf"
      key={target.url}
      title={name}
      name={target.name}
      referrerPolicy="no-referrer"
      src={target.url}
    />
  )
}
