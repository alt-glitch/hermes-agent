/**
 * A chat row's actions menu (main's session actions): open, open in a window, rename, pin, copy
 * the id, branch, export, archive, delete. Rename and delete open a dialog; the menu does not
 * hand focus back to the row then, so typing goes to the dialog.
 */

import type { Session } from '@hermes/wire'
import { Copy } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useRef, useState, type ReactNode } from 'react'

import { useServices, type Services } from '../app/services'
import { edges, type Edge } from '../panes/split'
import { Codicon } from '../ui/icon'
import { useStore } from '../core/react'
import type { Translator } from '../i18n/load'
import { SessionColors, SessionProjects } from './session-options'
import { ProjectDialog } from './project-dialog'
import { ConfirmDialog, RenameDialog } from './dialogs'
import { MenuEntries, MenuSurface, type MenuEntry, type useRowMenu } from './menu'
import {
  archiveChat,
  branchChat,
  copyChatId,
  deleteChat,
  exportChat,
  markChat,
  openChatTab,
  openChatWindow,
  pinChat,
  renameChat,
  resumeTerminal,
  type ChatRef,
} from './session-actions'

type Dialog = 'rename' | 'delete' | 'project' | null

/** The menu's rows, in main's groups: open, identity, work, danger. */
export const sessionMenuEntries = (
  t: Translator,
  services: Services,
  chat: ChatRef,
  row: Session,
  alreadyOpen: boolean,
  open: (dialog: Exclude<Dialog, null>) => void,
  split: (side: Edge) => void,
): readonly MenuEntry[] => [
  {
    kind: 'item',
    key: 'tab',
    icon: 'browser',
    label: t.t('sidebar.row.openInNewTab'),
    disabled: alreadyOpen,
    onSelect: () => {
      openChatTab(services, chat)
      if (row.unread) void markChat(services, chat, false)
    },
  },
  {
    kind: 'submenu',
    key: 'split',
    icon: 'split-horizontal',
    label: t.t('sidebar.row.openInSplit'),
    onSelect: () => split('right'),
    children: edges.map(({ side, icon, label }) => (
      <DropdownMenu.Item className="menu-item" key={side} onSelect={() => split(side)}>
        <Codicon name={icon} />
        {label}
      </DropdownMenu.Item>
    )),
  },
  {
    kind: 'item',
    key: 'window',
    icon: 'link-external',
    label: t.t('sidebar.row.newWindow'),
    onSelect: () => void openChatWindow(services, chat),
  },
  ...(services.backends.connection === 'local'
    ? [
        {
          kind: 'item' as const,
          key: 'terminal',
          icon: 'terminal',
          label: t.t('sidebar.row.openInTerminal'),
          onSelect: () => void resumeTerminal(services, chat, row.cwd),
        },
      ]
    : []),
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
    label: row.pinned ? t.t('sidebar.row.unpin') : t.t('sidebar.row.pin'),
    onSelect: () => void pinChat(services, chat, !row.pinned),
  },
  {
    kind: 'item',
    key: 'unread',
    icon: row.unread ? 'mail-read' : 'mail',
    label: t.t(row.unread ? 'sidebar.row.markRead' : 'sidebar.row.markUnread'),
    onSelect: () => void markChat(services, chat, !row.unread),
  },
  {
    kind: 'submenu',
    key: 'appearance',
    icon: 'symbol-color',
    label: t.t('sidebar.projects.menuAppearance'),
    children: <SessionColors chat={chat} />,
  },
  {
    kind: 'item',
    key: 'copy',
    // Classic exposes this one drawing to assistive tech as an image; the portal hides it.
    icon: <Copy aria-hidden="true" className="menu-icon menu-icon-drawn" />,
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
  {
    kind: 'item',
    key: 'markdown',
    icon: 'markdown',
    label: t.t('sidebar.row.export') + ' Markdown',
    onSelect: () => void exportChat(services, chat, 'markdown'),
  },
  {
    kind: 'submenu',
    key: 'project',
    icon: 'folder',
    label: t.t('sidebar.projects.moveToProject'),
    children: <SessionProjects chat={chat} row={row} create={() => open('project')} />,
  },
  { kind: 'separator', key: 's3' },
  {
    kind: 'item',
    key: 'archive',
    icon: 'archive',
    label: t.t(row.archived ? 'sidebar.row.unarchive' : 'sidebar.row.archive'),
    onSelect: () => void archiveChat(services, chat, !row.archived),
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
  menu,
  chat,
  title,
  row,
  label,
  className,
  children,
}: {
  readonly menu: ReturnType<typeof useRowMenu>['menu']
  readonly chat: ChatRef
  readonly title: string
  readonly row: Session
  /** The trigger's accessible name; the menu is named by it. */
  readonly label: string
  readonly className: string
  readonly children: ReactNode
}) => {
  const services = useServices()
  const { t } = services
  const [dialog, setDialog] = useState<Dialog>(null)
  const opening = useRef(false)
  const tabs = services.workspace.tabs
  const alreadyOpen = useStore(tabs.state, () => !!tabs.find(chat.profile, chat.session))
  const entries = sessionMenuEntries(
    t,
    services,
    chat,
    row,
    alreadyOpen,
    which => {
      opening.current = true
      setDialog(which)
    },
    side => {
      menu.onOpenChange(false)
      openChatTab(services, chat, side)
      if (row.unread) void markChat(services, chat, false)
    },
  )
  const close = (open: boolean) => {
    if (!open) setDialog(null)
  }
  return (
    <>
      <DropdownMenu.Root {...menu}>
        <DropdownMenu.Trigger aria-label={label} className={className} type="button">
          {children}
        </DropdownMenu.Trigger>
        <MenuSurface
          align="start"
          className="session-menu"
          onCloseAutoFocus={event => {
            if (!opening.current) return
            opening.current = false
            event.preventDefault()
          }}
          side="right"
        >
          <MenuEntries entries={entries} />
        </MenuSurface>
      </DropdownMenu.Root>
      {dialog === 'project' && (
        <ProjectDialog
          profile={chat.profile}
          chat={{ ...chat, previous: row.project, title }}
          close={() => setDialog(null)}
        />
      )}
      {/* Mounted only while open: a long list (a search at the operator's sizes) mounts a menu per
          row, and two closed dialogs per row were most of a row's cost (they have no exit animation). */}
      {dialog === 'rename' && (
        <RenameDialog
          current={title}
          onOpenChange={close}
          onRename={next => renameChat(services, chat, next)}
          open
        />
      )}
      {dialog === 'delete' && (
        <ConfirmDialog
          busyLabel={t.t('sidebar.row.deleting')}
          confirmLabel={t.t('common.delete')}
          description={t.t('sidebar.row.deleteDesc', { title })}
          failedLabel={t.t('settings.sessions.deleteFailed')}
          onConfirm={() => deleteChat(services, chat)}
          onOpenChange={close}
          open
          title={t.t('sidebar.row.deleteTitle')}
        />
      )}
    </>
  )
}
