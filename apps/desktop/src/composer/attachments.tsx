/**
 * Files a prompt carries, in the order the user added them (T23): picked with the `+` menu
 * (main's `portal-attach-menu.tsx`: Files and photos, Link), dropped on the composer, or pasted.
 * Only a gateway on this device can use a local path. Remote gateways receive
 * the file's bytes, including for native picker selections and OS drops.
 */

import type { Attachment } from '@hermes/wire'
import { Dialog, DropdownMenu } from 'radix-ui'
import { useCallback, useRef, useState } from 'react'

import { useStore } from '../core/react'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { FILE_DRAG } from '../workspace/file-refs'
import { unwrap } from '../workspace/watch'
import { Codicon } from '../ui/icon'
import './attachments.css'

export interface Attachments {
  readonly list: readonly Attachment[]
  /** Files the user dropped or pasted, attached in order. */
  add(files: readonly File[]): Promise<void>
  reference(token: string): boolean
  pick(): Promise<void>
  remove(id: Attachment['id']): void
  clear(): void
}

/** A URL the window can draw an attached image from: its file on this machine, or its bytes. */
const previewOf = (path: string, file: File | null): string =>
  path !== ''
    ? `hermes-media://stream/${encodeURIComponent(path)}`
    : file === null
      ? ''
      : URL.createObjectURL(file)

export const useAttachments = (owner: string | null): Attachments => {
  const tab = useChatTab()
  const { buffer, profile: active } = tab
  const profile = owner ?? active
  const { backends, bridge, previews, workspace, toasts, t } = useServices()
  // The gateway accepts one 64 MiB WebSocket frame. Base64 expands the
  // bytes by a third and the envelope also carries the filename and MIME.
  const checkSize = useCallback(
    (size: number, name: string) => {
      if (size > 48 * 1024 * 1024 - 4096)
        throw new Error(t.t('rightSidebar.terminalDropTooLarge', { limit: '<48 MiB', names: name }))
    },
    [t],
  )
  const report = useCallback(
    (error: unknown) => {
      toasts.show({
        kind: 'error',
        title: t.t('desktop.attachFailed'),
        message: error instanceof Error ? error.message : String(error),
      })
    },
    [toasts, t],
  )
  const list = useStore(buffer.state, s => s.files)
  // Adds run one after another so the tiles keep the order the files came in.
  const queue = useRef<Promise<void>>(Promise.resolve())
  const enqueue = useCallback(
    (path: string, file: File | null): void => {
      queue.current = queue.current
        .then(async () => {
          const client = await backends.client(profile)
          let added: Attachment
          if (path && backends.connection === 'local') {
            added = await client.call('attachments.add_path', { path })
          } else if (file) {
            checkSize(file.size, file.name)
            added = await client.call('attachments.put', {
              name: file.name || 'pasted',
              mime: file.type || 'application/octet-stream',
              data: new Uint8Array(await file.arrayBuffer()).toBase64(),
            })
          } else {
            const { name, mime, dataUrl, size } = unwrap(await bridge.invoke('fs.readDataUrl', { path }))
            checkSize(size, name)
            added = await client.call('attachments.put', {
              name,
              mime,
              data: dataUrl.slice(dataUrl.indexOf(',') + 1),
            })
          }
          buffer.files(current => [...current, added])
          const url = added.mime.startsWith('image/') ? previewOf(path, file) : ''
          if (url !== '') previews.update(held => new Map(held).set(added.id, url))
          return undefined
        })
        .catch(report)
    },
    [backends, bridge, buffer, previews, profile, report, checkSize],
  )
  const add = useCallback(
    async (files: readonly File[]): Promise<void> => {
      for (const file of files) enqueue(bridge.pathForFile(file), file)
      await queue.current
    },
    [bridge, enqueue],
  )
  const pick = useCallback(async (): Promise<void> => {
    try {
      const picked = await bridge.invoke('dialog.open', { mode: 'files', multiple: true, filters: [] })
      for (const file of picked) enqueue(file.path, null)
      await queue.current
    } catch (error) {
      report(error)
    }
  }, [bridge, enqueue, report])
  return {
    list,
    reference: token => workspace.fileDrag.take(token, tab),
    add,
    pick,
    remove: id => buffer.files(current => current.filter(a => a.id !== id)),
    clear: () => buffer.files(() => []),
  }
}

const iconFor = (mime: string): string =>
  mime.startsWith('image/') ? 'file-media' : mime.startsWith('text/') ? 'file-text' : 'file'

export const AttachmentStrip = ({ attachments }: { readonly attachments: Attachments }) => {
  const { t } = useServices()
  if (attachments.list.length === 0) return null
  return (
    <div className="composer-attachments">
      {attachments.list.map(attachment => (
        <div className="composer-attachment" key={attachment.id}>
          <button
            aria-label={t.t('composer.previewLabel', { label: attachment.name })}
            className="composer-attachment-tile"
            type="button"
          >
            <span aria-hidden className="composer-attachment-icon">
              <Codicon name={iconFor(attachment.mime)} />
            </span>
            <span className="composer-attachment-label">{attachment.name}</span>
          </button>
          <button
            aria-label={t.t('composer.removeAttachment', { label: attachment.name })}
            className="composer-attachment-remove"
            onClick={() => attachments.remove(attachment.id)}
            type="button"
          >
            <Codicon name="close" />
          </button>
        </div>
      ))}
    </div>
  )
}

/** The `+` menu: Files and photos, Link (a URL goes into the prompt), and the drag-or-paste tip. */
export const AttachMenu = ({
  attachments,
  onLink,
  className,
}: {
  readonly attachments: Attachments
  readonly onLink: (url: string) => void
  readonly className: string
}) => {
  const { t } = useServices()
  const [linkOpen, setLinkOpen] = useState(false)
  const [url, setUrl] = useState('')
  const paste = navigator.platform.startsWith('Mac') ? '⌘V' : 'Ctrl+V'
  return (
    <>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <button aria-label={t.t('composer.addFilesOrLinks')} className={className} type="button">
            <Codicon name="add" />
          </button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content align="start" className="attach-menu" side="top" sideOffset={6}>
            <DropdownMenu.Label className="attach-menu-label">
              {t.t('composer.attachLabel')}
            </DropdownMenu.Label>
            <DropdownMenu.Item className="attach-menu-item" onSelect={() => void attachments.pick()}>
              <Codicon name="file" />
              <span>{t.t('composer.filesAndPhotos')}</span>
            </DropdownMenu.Item>
            <DropdownMenu.Item className="attach-menu-item" onSelect={() => setLinkOpen(true)}>
              <Codicon name="link" />
              <span>{t.t('composer.link')}</span>
            </DropdownMenu.Item>
            <DropdownMenu.Separator className="attach-menu-separator" />
            <div className="attach-menu-tip">{t.t('composer.attachTipSimple', { paste })}</div>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      <Dialog.Root onOpenChange={setLinkOpen} open={linkOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="attach-dialog-overlay" />
          <Dialog.Content className="attach-dialog">
            <Dialog.Title className="attach-dialog-title">{t.t('composer.attachUrlTitle')}</Dialog.Title>
            <Dialog.Description className="attach-dialog-desc">
              {t.t('composer.attachUrlDesc')}
            </Dialog.Description>
            <form
              onSubmit={event => {
                event.preventDefault()
                if (url.trim() === '') return
                onLink(url.trim())
                setUrl('')
                setLinkOpen(false)
              }}
            >
              <input
                aria-label={t.t('composer.attachUrlTitle')}
                autoFocus
                className="attach-dialog-input"
                onChange={event => setUrl(event.currentTarget.value)}
                placeholder="https://"
                type="url"
                value={url}
              />
              <div className="attach-dialog-actions">
                <button className="attach-dialog-submit" disabled={url.trim() === ''} type="submit">
                  {t.t('composer.attach')}
                </button>
              </div>
            </form>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  )
}

/** Drop and paste handlers for a composer root. */
export const dropHandlers = (attachments: Attachments) => ({
  onDragOver: (event: React.DragEvent) => {
    if (event.dataTransfer.types.includes(FILE_DRAG)) {
      event.preventDefault()
      event.dataTransfer.dropEffect = 'copy'
    } else if (event.dataTransfer.types.includes('Files')) event.preventDefault()
  },
  onDrop: (event: React.DragEvent) => {
    if (event.dataTransfer.types.includes(FILE_DRAG)) {
      event.preventDefault()
      if (attachments.reference(event.dataTransfer.getData(FILE_DRAG)))
        event.currentTarget.querySelector<HTMLElement>('[data-composer-input]')?.focus()
      return
    }
    if (event.dataTransfer.files.length === 0) return
    event.preventDefault()
    void attachments.add([...event.dataTransfer.files])
  },
  onPaste: (event: React.ClipboardEvent) => {
    if (event.clipboardData.files.length === 0) return
    event.preventDefault()
    void attachments.add([...event.clipboardData.files])
  },
})
