/**
 * Files a prompt carries, in the order the user added them (T23): picked with the `+` menu
 * (main's `portal-attach-menu.tsx`: Files and photos, Link), dropped on the composer, or pasted.
 * Only a gateway on this device can use a local path. Remote gateways receive
 * the file's bytes, including for native picker selections and OS drops.
 */

import { Button } from '../ui/button'
import type { Attachment } from '@hermes/wire'
import { Dialog, DropdownMenu } from 'radix-ui'
import { useCallback, useState } from 'react'

import { useStore } from '../core/react'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { leaf } from '../workspace/state'
import { FILE_DRAG } from '../workspace/file-refs'
import { unwrap } from '../workspace/watch'
import { Codicon } from '../ui/icon'
import { AttachmentTile } from './attachment-preview'
import { pastedContentName, pasteSizeLabel } from './large-paste'
import './attachments.css'

const randomHex = (bytes: number): string =>
  Array.from(crypto.getRandomValues(new Uint8Array(bytes)), byte => byte.toString(16).padStart(2, '0')).join(
    '',
  )

export type Attachments = ReturnType<typeof useAttachments>

export const useAttachments = () => {
  const tab = useChatTab()
  const { buffer, profile } = tab
  const { backends, bridge, workspace, toasts, t } = useServices()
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
  const unsaved = useStore(buffer.unsaved)
  const pending = useStore(buffer.uploads.state)
  const enqueue = useCallback(
    (path: string, file: File | null): void => {
      buffer.uploads.add(file?.name || leaf(path) || 'pasted', async signal => {
        const client = await backends.client(profile)
        signal.throwIfAborted()
        let added: Attachment
        if (path && backends.connection === 'local') {
          added = await client.call('attachments.add_path', { path })
        } else if (file) {
          checkSize(file.size, file.name)
          const bytes = await file.arrayBuffer()
          signal.throwIfAborted()
          added = await client.call('attachments.put', {
            name: file.name || 'pasted',
            mime: file.type || 'application/octet-stream',
            data: new Uint8Array(bytes).toBase64(),
          })
        } else {
          const { name, mime, dataUrl, size } = unwrap(
            await bridge.invoke('fs.readDataUrl', { path, attach: true }),
          )
          signal.throwIfAborted()
          checkSize(size, name)
          added = await client.call('attachments.put', {
            name,
            mime,
            data: dataUrl.slice(dataUrl.indexOf(',') + 1),
          })
        }
        return () => buffer.files(current => [...current, added])
      })
    },
    [backends, bridge, buffer, profile, checkSize],
  )
  const add = useCallback(
    (files: readonly File[]): void => {
      for (const file of files) enqueue(bridge.pathForFile(file), file)
    },
    [bridge, enqueue],
  )
  /**
   * A paste that arrived with neither files nor text: under WSL2 a Windows screenshot pastes as
   * nothing (WSLg bridges text, not images), so main reads the clipboard's image (main's
   * pasteClipboardImage({ silent: true }): no warning when there is truly nothing).
   */
  const pasteClipboardImage = useCallback(async (): Promise<void> => {
    try {
      const png = await bridge.invoke('clipboard.readImage')
      if (png !== null) add([new File([png], 'clipboard.png', { type: 'image/png' })])
    } catch (error) {
      report(error)
    }
  }, [bridge, add, report])
  /**
   * A large paste as a `.txt` file (main's attachPastedText). Over what one upload can carry it is
   * dropped after an error toast, as main drops one over its save cap: inline it would flood the box.
   */
  const pasteText = useCallback(
    (text: string): boolean => {
      const file = new File([text], pastedContentName(new Date(), randomHex(3)), { type: 'text/plain' })
      try {
        checkSize(file.size, file.name)
      } catch {
        toasts.show({
          kind: 'error',
          title: t.t('desktop.pasteAttachFailed'),
          message: `Pasted text is too large (${pasteSizeLabel(file.size)})`,
        })
        return true
      }
      enqueue('', file)
      return true
    },
    [checkSize, enqueue, toasts, t],
  )
  const pick = useCallback(async (): Promise<void> => {
    try {
      const picked = await bridge.invoke('dialog.open', { mode: 'files', multiple: true, filters: [] })
      for (const file of picked) enqueue(file.path, null)
    } catch (error) {
      report(error)
    }
  }, [bridge, enqueue, report])
  return {
    owner: tab.key,
    profile,
    list,
    unsaved,
    retrySave: buffer.retrySave,
    reload: () => {
      if (unsaved && buffer.unsaved.get() === unsaved) buffer.discardUnsaved(buffer.state.get())
    },
    pending,
    uploads: buffer.uploads,
    reference: (token: string) => workspace.fileDrag.take(token, tab),
    add,
    pasteClipboardImage,
    pasteText,
    pick,
    remove: (id: Attachment['id']) => {
      try {
        buffer.files(current => current.filter(a => a.id !== id))
      } catch (error) {
        report(error)
      }
    },
    clear: () => buffer.clearFiles(list),
  }
}

export const AttachmentStrip = ({ attachments }: { readonly attachments: Attachments }) => {
  const { t } = useServices()
  const { unsaved } = attachments
  const updated = unsaved?.conflict?.reviewedFiles
  if (!unsaved && !attachments.list.length && !attachments.pending.length) return null
  return (
    <div className="composer-attachments">
      {unsaved && (
        <div className="composer-unsaved" role="alert" title={unsaved.error}>
          {updated ? (
            <span title={updated.map(file => file.name).join('\n')}>
              {unsaved.error} {t.t('composer.attachments', { count: updated.length })}
            </span>
          ) : (
            t.t('profiles.unsavedChanges')
          )}
          <button type="button" onClick={() => attachments.retrySave(unsaved)}>
            {t.t(unsaved.conflict ? 'connectorsPage.tools.conflictSave' : 'common.retry')}
          </button>
          {updated && (
            <button type="button" onClick={attachments.reload}>
              {t.t('connectorsPage.tools.conflictReload')}
            </button>
          )}
        </div>
      )}
      {(updated ?? attachments.list).map(attachment => (
        <div
          className="composer-attachment"
          key={JSON.stringify([
            attachments.owner,
            attachments.profile,
            attachment.id,
            attachment.name,
            attachment.size,
            attachment.mime,
          ])}
        >
          <AttachmentTile file={attachment} profile={attachments.profile} />
          {!updated && (
            <button
              aria-label={t.t('composer.removeAttachment', { label: attachment.name })}
              className="composer-attachment-remove"
              onClick={() => attachments.remove(attachment.id)}
              type="button"
            >
              <Codicon name="close" />
            </button>
          )}
        </div>
      ))}
      {attachments.pending.map(file => (
        <div
          className="composer-upload composer-attachment-tile"
          key={file.id}
          title={file.error ?? file.name}
        >
          {file.error === undefined ? (
            <Codicon name="loading" />
          ) : file.retryable ? (
            <button type="button" onClick={() => attachments.uploads.retry(file)}>
              {t.t('common.retry')}
            </button>
          ) : null}
          <span className="composer-attachment-label" role={file.error === undefined ? 'status' : 'alert'}>
            {file.error === undefined ? t.t('common.loading') : t.t('desktop.attachFailed')} {file.name}
          </span>
          <button
            type="button"
            aria-label={t.t('composer.removeAttachment', { label: file.name })}
            onClick={() => attachments.uploads.remove(file)}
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
          <Button
            aria-label={t.t('composer.addFilesOrLinks')}
            className={className}
            size="icon"
            type="button"
            variant="ghost"
          >
            <Codicon name="add" size="1rem" />
          </Button>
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
    attachments.add([...event.dataTransfer.files])
  },
  onPaste: (event: React.ClipboardEvent) => {
    if (event.clipboardData.files.length === 0) {
      if (event.clipboardData.getData('text/plain').trim() === '') void attachments.pasteClipboardImage()
      return
    }
    event.preventDefault()
    attachments.add([...event.clipboardData.files])
  },
})
