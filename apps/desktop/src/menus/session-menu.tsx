/**
 * A chat row's actions menu (main's session actions): open, open in a window, rename, pin, copy
 * the id, branch, export, archive, delete. Rename and delete open a dialog; the menu does not
 * hand focus back to the row then, so typing goes to the dialog.
 */

import { Copy } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useRef, useState, type ReactNode } from 'react'

import { useServices, type Services } from '../app/services'
import type { Translator } from '../i18n/load'
import { ConfirmDialog, RenameDialog } from './dialogs'
import { MenuEntries, MenuSurface, type MenuEntry } from './menu'
import {
  archiveChat,
  branchChat,
  copyChatId,
  deleteChat,
  exportChat,
  openChat,
  openChatWindow,
  pinChat,
  renameChat,
  type ChatRef,
} from './session-actions'

type Dialog = 'rename' | 'delete' | null

/** The menu's rows, in main's groups: open, identity, work, danger. */
export const sessionMenuEntries = (
  t: Translator,
  services: Services,
  chat: ChatRef & { readonly pinned: boolean },
  open: (dialog: Exclude<Dialog, null>) => void,
): readonly MenuEntry[] => [
  {
    kind: 'item',
    key: 'tab',
    icon: 'browser',
    label: t.t('sidebar.row.openInNewTab'),
    onSelect: () => openChat(services, chat),
  },
  {
    kind: 'item',
    key: 'window',
    icon: 'link-external',
    label: t.t('sidebar.row.newWindow'),
    onSelect: () => void openChatWindow(services, chat),
  },
  { kind: 'separator', key: 's1' },
  {
    kind: 'item',
    key: 'rename',
    icon: 'edit',
    label: t.t('sidebar.row.rename'),
    onSelect: () => open('rename'),
  },
  {
    kind: 'item',
    key: 'pin',
    icon: 'pin',
    label: chat.pinned ? t.t('sidebar.row.unpin') : t.t('sidebar.row.pin'),
    onSelect: () => void pinChat(services, chat, !chat.pinned),
  },
  // No unread marker on the wire yet: drawn as main draws it, it does nothing.
  { kind: 'item', key: 'unread', icon: 'mail', label: t.t('sidebar.row.markUnread') },
  {
    kind: 'item',
    key: 'appearance',
    icon: 'symbol-color',
    label: t.t('sidebar.projects.menuAppearance'),
    more: true,
  },
  {
    kind: 'item',
    key: 'copy',
    // Classic exposes this one drawing to assistive tech as an image; the portal hides it.
    icon: (
      <Copy aria-hidden={t.shell === 'classic' ? 'false' : 'true'} className="menu-icon menu-icon-drawn" />
    ),
    label: t.t('sidebar.row.copyId'),
    onSelect: () => copyChatId(services, chat),
  },
  { kind: 'separator', key: 's2' },
  {
    kind: 'item',
    key: 'branch',
    icon: 'repo-forked',
    label: t.t('sidebar.row.branchFrom'),
    onSelect: () => void branchChat(services, chat),
  },
  {
    kind: 'item',
    key: 'export',
    icon: 'cloud-download',
    label: t.t('sidebar.row.export'),
    onSelect: () => void exportChat(services, chat),
  },
  { kind: 'item', key: 'project', icon: 'folder', label: t.t('sidebar.projects.moveToProject'), more: true },
  { kind: 'separator', key: 's3' },
  {
    kind: 'item',
    key: 'archive',
    icon: 'archive',
    label: t.t('sidebar.row.archive'),
    onSelect: () => void archiveChat(services, chat),
  },
  {
    kind: 'item',
    key: 'delete',
    icon: 'trash',
    label: t.t('common.delete'),
    tone: 'danger',
    onSelect: () => open('delete'),
  },
]

export const SessionMenu = ({
  chat,
  title,
  pinned,
  label,
  className,
  children,
}: {
  readonly chat: ChatRef
  readonly title: string
  readonly pinned: boolean
  /** The trigger's accessible name; the menu is named by it. */
  readonly label: string
  readonly className: string
  readonly children: ReactNode
}) => {
  const services = useServices()
  const { t } = services
  const [dialog, setDialog] = useState<Dialog>(null)
  const opening = useRef(false)
  const entries = sessionMenuEntries(t, services, { ...chat, pinned }, which => {
    opening.current = true
    setDialog(which)
  })
  const close = (open: boolean) => {
    if (!open) setDialog(null)
  }
  return (
    <>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger aria-label={label} className={className} type="button">
          {children}
        </DropdownMenu.Trigger>
        <MenuSurface
          align={t.shell === 'portal' ? 'start' : 'end'}
          className="session-menu"
          onCloseAutoFocus={event => {
            if (!opening.current) return
            opening.current = false
            event.preventDefault()
          }}
          side={t.shell === 'portal' ? 'right' : 'bottom'}
        >
          <MenuEntries entries={entries} />
        </MenuSurface>
      </DropdownMenu.Root>
      <RenameDialog
        current={title}
        onOpenChange={close}
        onRename={next => renameChat(services, chat, next)}
        open={dialog === 'rename'}
      />
      <ConfirmDialog
        busyLabel={t.t('sidebar.row.deleting')}
        confirmLabel={t.t('common.delete')}
        description={t.t('sidebar.row.deleteDesc', { title })}
        failedLabel={t.t('settings.sessions.deleteFailed')}
        onConfirm={() => deleteChat(services, chat)}
        onOpenChange={close}
        open={dialog === 'delete'}
        title={t.t('sidebar.row.deleteTitle')}
      />
    </>
  )
}
