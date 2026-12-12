/** react-arborist owns selection, keyboard navigation and row virtualization.
 * Only expanded folders have child reads or host watches. */
import type { DirEntry } from '@hermes/desktop-ipc'
import { ContextMenu } from 'radix-ui'
import { useEffect, useState, useRef, useMemo, createContext, useContext } from 'react'
import { Tree, type TreeApi, type NodeRendererProps } from 'react-arborist'
import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { Codicon } from '../ui/icon'
import { DialogFrame, ConfirmDialog } from '../menus/dialogs'
import { watchPath, unwrap } from './watch'
import { leaf } from './state'
import { addReference, FILE_DRAG, relativePath } from './file-refs'
import { FilePreviews } from './file-previews'
import { directoryKey } from './project'
import { useStore } from '../core/react'

interface FileAction {
  readonly kind: 'rename' | 'trash'
  readonly entry: DirEntry
}

const ActionContext = createContext<{ cwd: string; act: (action: FileAction) => void }>({
  cwd: '',
  act: () => undefined,
})

const Row = ({ node, style }: NodeRendererProps<DirEntry>) => {
  const { bridge, t, workspace, backends } = useServices()
  const { act, cwd } = useContext(ActionContext)
  const added = useRef(false)
  const entry = node.data
  const relative = relativePath(cwd, entry.path)
  const reveal =
    bridge.boot.platform === 'darwin'
      ? 'fileMenu.revealFinder'
      : bridge.boot.platform === 'win32'
        ? 'fileMenu.revealExplorer'
        : 'fileMenu.revealFileManager'
  const icon = node.isLeaf ? 'file' : node.isOpen ? 'folder-opened' : 'folder'
  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger asChild>
        <button
          className="workspace-entry"
          style={style}
          title={entry.path}
          type="button"
          tabIndex={-1}
          draggable={entry.kind !== 'other'}
          onDragStart={event => {
            const token = workspace.fileDrag.begin(workspace.tabs.active.get(), cwd, entry)
            if (!token) return event.preventDefault()
            event.dataTransfer.effectAllowed = 'copy'
            event.dataTransfer.setData(FILE_DRAG, token)
          }}
          onDragEnd={workspace.fileDrag.clear}
        >
          {node.isInternal && <Codicon name={node.isOpen ? 'chevron-down' : 'chevron-right'} />}
          <Codicon name={icon} />
          <span>{entry.name}</span>
        </button>
      </ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content
          className="menu menu-panel"
          onClick={event => event.stopPropagation()}
          onCloseAutoFocus={event => {
            if (!added.current) return
            added.current = false
            event.preventDefault()
            document.querySelector<HTMLElement>('[data-pane-active="true"] [data-composer-input]')?.focus()
          }}
        >
          {entry.kind !== 'other' && backends.connection === 'local' && (
            <ContextMenu.Item
              className="menu-item"
              onSelect={() => {
                added.current = addReference(workspace.tabs.active.get(), entry, cwd)
              }}
            >
              {t.t('rightSidebar.addToChat')}
            </ContextMenu.Item>
          )}
          <ContextMenu.Item
            className="menu-item"
            onSelect={() => bridge.send('clipboard.writeText', { text: entry.path })}
          >
            {t.t('fileMenu.copyPath')}
          </ContextMenu.Item>
          {relative !== entry.path && (
            <ContextMenu.Item
              className="menu-item"
              onSelect={() => bridge.send('clipboard.writeText', { text: relative })}
            >
              {t.t('fileMenu.copyRelativePath')}
            </ContextMenu.Item>
          )}
          <ContextMenu.Item
            className="menu-item"
            onSelect={() => bridge.send('shell.reveal', { path: entry.path })}
          >
            {t.t(reveal)}
          </ContextMenu.Item>
          <ContextMenu.Item className="menu-item" onSelect={() => act({ kind: 'rename', entry })}>
            {t.t('fileMenu.rename')}
          </ContextMenu.Item>
          <ContextMenu.Item
            className="menu-item"
            onSelect={() => act({ kind: 'trash', entry })}
            data-tone="danger"
          >
            {t.t('fileMenu.delete')}
          </ContextMenu.Item>
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  )
}

type Folder = { kind: 'loaded'; entries: readonly DirEntry[] } | { kind: 'failed'; error: string }
const FolderRead = ({
  path,
  update,
  rev,
  showIgnored,
}: {
  readonly path: string
  readonly update: (path: string, value: Folder) => void
  readonly rev: number
  readonly showIgnored: boolean
}) => {
  const { bridge } = useServices()
  useEffect(() => {
    let revision = 0
    const load = async () => {
      const attempt = ++revision
      try {
        const entries = unwrap(await bridge.invoke('fs.list', { path, showIgnored }))
        if (attempt === revision) update(path, { kind: 'loaded', entries })
      } catch (error) {
        if (attempt === revision)
          update(path, { kind: 'failed', error: error instanceof Error ? error.message : String(error) })
      }
    }
    const stop = watchPath(bridge, path, () => void load())
    return () => {
      revision++
      stop()
    }
  }, [bridge, path, update, rev, showIgnored])
  return null
}

const FileDialog = ({
  action,
  profile,
  close,
  moved,
}: {
  readonly action: FileAction
  readonly profile: string
  readonly close: () => void
  readonly moved: (target: string | null) => void
}) => {
  const {
    bridge,
    t,
    workspace: { edits },
  } = useServices()
  const [name, setName] = useState(action.entry.name)
  const [failure, setFailure] = useState('')
  const [pending, setPending] = useState(false)
  const path = action.entry.path
  if (action.kind === 'trash')
    return (
      <ConfirmDialog
        open
        onOpenChange={() => {
          if (!pending) close()
        }}
        title={t.t('fileMenu.deleteTitle', { name })}
        description={t.t('fileMenu.deleteBody')}
        confirmLabel={t.t('fileMenu.delete')}
        busyLabel={t.t('sidebar.row.deleting')}
        failedLabel={failure || t.t('common.error')}
        onConfirm={async () => {
          setPending(true)
          try {
            const ok = await edits.move(profile, path, null, async () => {
              unwrap(await bridge.invoke('fs.trash', { path, edits: edits.paths() }))
            })
            if (!ok) throw new Error(t.t('preview.unsavedChanges'))
            moved(null)
          } catch (error) {
            setPending(false)
            setFailure(error instanceof Error ? error.message : String(error))
            throw error
          }
        }}
      />
    )
  const submit = async () => {
    if (pending || !name.trim()) return
    setPending(true)
    try {
      const target = path.slice(0, -action.entry.name.length) + name
      const ok = await edits.move(profile, path, target, async () => {
        unwrap(await bridge.invoke('fs.rename', { path, name, edits: edits.paths(edits.key(profile, path)) }))
      })
      if (!ok) throw new Error(t.t('preview.unsavedChanges'))
      moved(target)
      close()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
      setPending(false)
    }
  }
  return (
    <DialogFrame
      open
      title={t.t('fileMenu.renameTitle')}
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
    >
      <form
        onSubmit={event => {
          event.preventDefault()
          void submit()
        }}
      >
        <input
          aria-label={t.t('fileMenu.renameLabel')}
          value={name}
          onChange={event => setName(event.currentTarget.value)}
          disabled={pending}
          className="app-dialog-input"
        />
        {failure && <p role="alert">{failure}</p>}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" disabled={pending} onClick={close}>
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            type="submit"
            disabled={pending || !name.trim()}
          >
            {t.t('common.save')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

export const FileTree = ({ cwd, profile }: { readonly cwd: string; readonly profile: string }) => {
  const {
    t,
    workspace: { edits, filePreferences, tabs },
    toasts,
  } = useServices()
  const showIgnored = useStore(filePreferences.roots, roots => roots.has(directoryKey(cwd)))
  const visibilityLabel = t.t(showIgnored ? 'rightSidebar.hideIgnored' : 'rightSidebar.showIgnored')
  const [contents, setContents] = useState<ReadonlyMap<string, Folder>>(new Map())
  const [rev, refresh] = useState(0)
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())
  const chat = useStore(tabs.active)
  const [action, setAction] = useState<FileAction | null>(null)
  const tree = useRef<TreeApi<DirEntry>>(null)
  const box = useRef<HTMLDivElement>(null)
  const [height, setHeight] = useState(0)
  useEffect(() => {
    const element = box.current
    if (!element) return undefined
    const observer = new ResizeObserver(() => setHeight(element.clientHeight))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const update = useMemo(
    () => (path: string, value: Folder) => setContents(old => new Map(old).set(path, value)),
    [],
  )
  const entries = (path: string) => {
    const folder = contents.get(path)
    return folder?.kind === 'loaded' ? folder.entries : NONE
  }
  const choose = (next: FileAction) => {
    const key = edits.key(profile, next.entry.path)
    // A rename moves drafts with their files. Trash must never discard them.
    const draft = next.kind === 'trash' && edits.under(key)
    if (draft) {
      tabs.files.open(chat, draft.slice(profile.length + 1))
      toasts.show({ kind: 'warning', message: t.t('preview.unsavedChanges') })
      return
    }
    setAction(next)
  }
  // Expansion survives a collapse. Child watches and errors only belong to
  // folders still reachable from the root, including after external renames.
  const watching = [cwd]
  for (const path of watching) {
    for (const child of entries(path)) {
      if (child.kind === 'directory' && opened.has(child.path)) watching.push(child.path)
    }
  }
  const failures = watching.flatMap(path => {
    const folder = contents.get(path)
    return folder?.kind === 'failed' ? [folder.error] : []
  })
  const visible = entries(cwd)
  return (
    <>
      <header className="workspace-heading">
        <span title={cwd}>{leaf(cwd)}</span>
        <button
          type="button"
          aria-label={visibilityLabel}
          title={visibilityLabel}
          aria-pressed={showIgnored}
          onClick={() => filePreferences.set(cwd, !showIgnored)}
        >
          <Codicon name={showIgnored ? 'eye' : 'eye-closed'} />
        </button>
        <button
          type="button"
          aria-label={t.t('rightSidebar.collapseAll')}
          onClick={() => tree.current?.closeAll()}
        >
          <Codicon name="collapse-all" />
        </button>
        <button
          type="button"
          aria-label={t.t('rightSidebar.refreshTree')}
          onClick={() => refresh(n => n + 1)}
        >
          <Codicon name="refresh" />
        </button>
      </header>
      {watching.map(path => (
        <FolderRead key={path} path={path} rev={rev} showIgnored={showIgnored} update={update} />
      ))}
      {failures.map((error, index) => (
        <p key={index} role="alert">
          {t.t('rightSidebar.unreadableBody', { error })}
        </p>
      ))}
      {!visible.length && !failures.length && (
        <p>{contents.has(cwd) ? t.t('rightSidebar.emptyBody') : t.t('rightSidebar.loadingTree')}</p>
      )}
      <div
        ref={box}
        className="workspace-tree"
        onKeyDownCapture={event => {
          const focused = tree.current?.focusedNode
          if (
            !focused ||
            event.nativeEvent.isComposing ||
            !(event.target instanceof Node) ||
            !event.currentTarget.contains(event.target) ||
            event.target instanceof HTMLInputElement
          )
            return
          if (event.key === 'F2' || event.key === 'Delete') {
            event.preventDefault()
            event.stopPropagation()
            choose({ kind: event.key === 'F2' ? 'rename' : 'trash', entry: focused.data })
          }
        }}
        onKeyDown={event => {
          const focused = tree.current?.focusedNode
          if (focused && event.key === 'Enter') {
            event.preventDefault()
            focused.activate()
          }
        }}
      >
        <ActionContext value={{ act: choose, cwd }}>
          {height > 0 && (
            <Tree<DirEntry>
              data={visible}
              idAccessor="path"
              aria-label={t.t('rightSidebar.files')}
              ref={tree}
              openByDefault={false}
              disableMultiSelection
              disableEdit
              disableDrag
              disableDrop
              rowHeight={t.shell === 'portal' ? 28 : 22}
              width="100%"
              height={height}
              indent={10}
              childrenAccessor={entry => (entry.kind === 'directory' ? entries(entry.path) : null)}
              onToggle={id => {
                const expanded = tree.current?.get(id)?.isOpen
                setOpened(current => {
                  const next = new Set(current)
                  if (expanded) next.add(id)
                  else next.delete(id)
                  return next
                })
              }}
              onActivate={node => {
                if (node.isInternal) node.toggle()
                else tabs.files.open(chat, node.id)
              }}
            >
              {Row}
            </Tree>
          )}
        </ActionContext>
      </div>
      <FilePreviews />
      {action && (
        <FileDialog
          action={action}
          profile={profile}
          close={() => setAction(null)}
          moved={target => {
            tabs.files.moved(profile, action.entry.path, target)
            refresh(n => n + 1)
          }}
        />
      )}
    </>
  )
}
