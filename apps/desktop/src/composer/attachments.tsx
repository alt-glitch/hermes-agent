/**
 * Files a prompt carries, in the order the user added them (T23): picked with the `+` menu
 * (main's `portal-attach-menu.tsx`: Files and photos, Link), dropped on the composer, or pasted.
 * A file on this machine is attached by its path (`attachments.add_path`); one without a path
 * (a pasted image) by its bytes (`attachments.put`). Each shows as a tile above the input until
 * it is sent or removed.
 */

import type { Attachment } from '@hermes/wire'
import { Dialog, DropdownMenu } from 'radix-ui'
import { useCallback, useRef, useState } from 'react'

import { useStore } from '../core/react'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { FILE_DRAG } from '../workspace/file-refs'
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

const base64 = async (file: File): Promise<string> => {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000)
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(binary)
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
  const { backends, bridge, previews, workspace } = useServices()
  const list = useStore(buffer.state, s => s.files)
  // Adds run one after another so the tiles keep the order the files came in.
  const queue = useRef<Promise<void>>(Promise.resolve())
  const enqueue = useCallback(
    (work: () => Promise<Attachment | null>, preview: () => string): Promise<void> => {
      queue.current = queue.current.then(async () => {
        const added = await work().catch(() => null)
        if (added === null) return undefined
        buffer.files(current => [...current, added])
        const url = added.mime.startsWith('image/') ? preview() : ''
        if (url !== '') previews.update(held => new Map(held).set(added.id, url))
        return undefined
      })
      return queue.current
    },
    [buffer, previews],
  )
  const add = useCallback(
    async (files: readonly File[]): Promise<void> => {
      const client = await backends.client(profile)
      for (const file of files) {
        const path = bridge.pathForFile(file)
        void enqueue(
          () =>
            path !== ''
              ? client.call('attachments.add_path', { path })
              : base64(file).then(data =>
                  client.call('attachments.put', {
                    name: file.name || 'pasted',
                    mime: file.type || 'application/octet-stream',
                    data,
                  }),
                ),
          () => previewOf(path, file),
        )
      }
      await queue.current
    },
    [backends, bridge, enqueue, profile],
  )
  const pick = useCallback(async (): Promise<void> => {
    const picked = await bridge.invoke('dialog.open', { mode: 'files', multiple: true, filters: [] })
    const client = await backends.client(profile)
    for (const file of picked)
      void enqueue(
        () => client.call('attachments.add_path', { path: file.path }),
        () => previewOf(file.path, null),
      )
    await queue.current
  }, [backends, bridge, enqueue, profile])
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
