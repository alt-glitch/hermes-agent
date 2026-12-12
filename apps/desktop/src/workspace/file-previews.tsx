import { ContextMenu } from 'radix-ui'
import { useEffect, useRef } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { fileStrip } from './file-tabs'
import { FilePreview } from './preview'
import { leaf } from './state'

export const FilePreviews = () => {
  const { workspace, t, toasts } = useServices()
  const { edits, tabs: chats } = workspace
  const { files } = chats
  const chat = useStore(chats.active)
  const { tabs, active } = fileStrip(useStore(files.state), chat)
  const drafts = useStore(edits.drafts)
  if (!active) return null
  const close = (paths: readonly string[]) => {
    const closing = new Set<string>()
    for (const path of paths) {
      const key = edits.key(chat.profile, path)
      const edit = edits.drafts.get().get(key)
      if (edit && (edit.state === 'saving' || edit.original !== edit.text)) continue
      if (edit) edits.write(key, null)
      closing.add(path)
    }
    files.close(chat, closing)
    const dirty = paths.find(path => !closing.has(path))
    if (dirty) {
      files.open(chat, dirty)
      toasts.show({ kind: 'warning', message: t.t('preview.unsavedChanges') })
    }
  }
  return (
    <>
      <FileTabList
        tabs={tabs}
        active={active}
        open={path => files.open(chat, path)}
        pin={path => files.pin(chat, path)}
        dirty={path => {
          const draft = drafts.get(edits.key(chat.profile, path))
          return !!draft && draft.text !== draft.original
        }}
        close={close}
      />
      <FilePreview
        key={active.path}
        profile={chat.profile}
        path={active.path}
        close={() => close([active.path])}
      />
    </>
  )
}

type Tab = ReturnType<typeof fileStrip>['tabs'][number]

export const FileTabList = ({
  tabs,
  active,
  open,
  close,
  pin,
  dirty,
}: {
  readonly tabs: readonly Tab[]
  readonly active: Tab
  readonly open: (path: string) => void
  readonly close: (paths: readonly string[]) => void
  readonly pin?: (path: string) => void
  readonly dirty?: (path: string) => boolean
}) => {
  const { t } = useServices()
  const strip = useRef<HTMLDivElement>(null)
  useEffect(() => {
    strip.current
      ?.querySelector('[aria-selected="true"]')
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [active])
  const unpinned = tabs.filter(tab => !tab.pinned).map(tab => tab.path)
  const lastUnpinned = tabs.findLastIndex(tab => !tab.pinned)
  return (
    <div className="workspace-file-tabs" ref={strip} role="tablist" aria-label={t.t('preview.tab')}>
      {tabs.map((tab, index) => {
        const { path, pinned } = tab
        const label = t.t(pinned ? 'preview.unpin' : 'preview.pin')
        return (
          <div className="workspace-file-tab" key={path}>
            {pin && (
              <button
                className="workspace-file-pin"
                type="button"
                aria-label={label}
                aria-pressed={pinned}
                title={label}
                onClick={() => pin(path)}
              >
                <Codicon name={pinned ? 'pinned' : 'pin'} />
              </button>
            )}
            <ContextMenu.Root>
              <ContextMenu.Trigger asChild>
                <button
                  role="tab"
                  aria-selected={tab === active}
                  type="button"
                  title={path}
                  tabIndex={tab === active ? 0 : -1}
                  onClick={() => open(path)}
                  onAuxClick={event => {
                    if (event.button === 1) close([path])
                  }}
                  onKeyDown={event => {
                    if (event.key === 'Delete') return close([path])
                    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
                    event.preventDefault()
                    const next = (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length
                    const target = tabs[next]
                    if (target) {
                      open(target.path)
                      strip.current?.querySelectorAll<HTMLButtonElement>('[role=tab]')[next]?.focus()
                    }
                  }}
                >
                  {dirty?.(path) && <span aria-label={t.t('preview.unsavedChanges')}>•</span>}
                  <span>{leaf(path)}</span>
                </button>
              </ContextMenu.Trigger>
              <ContextMenu.Portal>
                <ContextMenu.Content className="menu menu-panel">
                  {pin && (
                    <ContextMenu.Item className="menu-item" onSelect={() => pin(path)}>
                      {label}
                    </ContextMenu.Item>
                  )}
                  <ContextMenu.Item className="menu-item" onSelect={() => close([path])}>
                    {t.t('common.close')}
                  </ContextMenu.Item>
                  <ContextMenu.Item
                    className="menu-item"
                    disabled={unpinned.length <= (pinned ? 0 : 1)}
                    onSelect={() => close(unpinned.filter(other => other !== path))}
                  >
                    {t.t('zones.closeOthers')}
                  </ContextMenu.Item>
                  <ContextMenu.Item
                    className="menu-item"
                    disabled={index >= lastUnpinned}
                    onSelect={() =>
                      close(
                        tabs
                          .slice(index + 1)
                          .filter(item => !item.pinned)
                          .map(item => item.path),
                      )
                    }
                  >
                    {t.t('zones.closeToRight')}
                  </ContextMenu.Item>
                  <ContextMenu.Item
                    className="menu-item"
                    disabled={!unpinned.length}
                    onSelect={() => close(unpinned)}
                  >
                    {t.t('zones.closeAll')}
                  </ContextMenu.Item>
                </ContextMenu.Content>
              </ContextMenu.Portal>
            </ContextMenu.Root>
            <button
              type="button"
              aria-label={t.t('common.close') + ' ' + leaf(path)}
              onClick={() => close([path])}
            >
              <Codicon name="close" />
            </button>
          </div>
        )
      })}
    </div>
  )
}
