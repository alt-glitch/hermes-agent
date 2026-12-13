import { ContextMenu } from 'radix-ui'
import { AnimatedInt } from '../ui/animated-int'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { PathMenu } from './file-menu'
import { relativePath } from './file-refs'
import { workingFile, type ReviewRow } from './review-files'

/** A historical path is useful for inspecting a diff or copying its name.
 * Only a current working file can be opened, revealed or dragged. */
export const ReviewEntry = ({
  row,
  repo,
  cwd,
  mutable,
  busy,
  selected,
  select,
  preview,
  stage,
  revert,
}: {
  readonly row: Extract<ReviewRow, { kind: 'file' }>
  readonly repo: string
  readonly cwd: string
  readonly mutable: boolean
  readonly busy: boolean
  readonly selected: boolean
  readonly select: (open: boolean) => void
  readonly preview: (path: string) => void
  readonly stage: (version: string) => void
  readonly revert: (version: string) => void
}) => {
  const { workspace, t } = useServices()
  const { change } = row
  const path = workingFile(repo, change.path)
  const working = mutable && change.status !== 'D' ? path : null
  const version = mutable && change.version
  const open = working ? () => preview(working) : null
  const toggleStage = version ? () => stage(version) : null
  const askRevert = version ? () => revert(version) : null
  const stageLabel = t.t(change.staged ? 'statusStack.coding.unstage' : 'statusStack.coding.stage')
  const reveal =
    working && relativePath(cwd, working) !== working
      ? () => {
          workspace.filePreferences.reveal.set({ tab: workspace.tabs.active.get(), cwd, path: working })
          workspace.sidebar.set('files')
        }
      : null
  return (
    <div
      style={{ paddingInlineStart: Math.min(row.depth, 6) * 12 }}
      className="review-file"
      data-staged={change.staged}
    >
      <ContextMenu.Root>
        <ContextMenu.Trigger asChild>
          <button
            type="button"
            aria-expanded={selected}
            title={change.path}
            onClick={() => select(!selected)}
            onDoubleClick={() => {
              if (!busy) open?.()
            }}
            draggable={!!working}
            onDragStart={event => {
              if (!working) return event.preventDefault()
              const name = change.path.slice(change.path.lastIndexOf('/') + 1)
              if (
                !workspace.fileDrag.start(event.dataTransfer, workspace.tabs.active.get(), cwd, {
                  path: working,
                  name,
                  kind: 'file',
                })
              )
                event.preventDefault()
            }}
            onDragEnd={workspace.fileDrag.clear}
          >
            {change.staged ? <Codicon name="check" /> : change.status}
            <span>{row.name}</span>
            <b>
              +<AnimatedInt value={change.added} />
            </b>
            <b>
              −<AnimatedInt value={change.removed} />
            </b>
          </button>
        </ContextMenu.Trigger>
        <ContextMenu.Portal>
          <ContextMenu.Content className="menu menu-panel">
            <ContextMenu.Item className="menu-item" onSelect={() => select(true)}>
              {t.t('statusStack.coding.openChanges')}
            </ContextMenu.Item>
            {open && (
              <ContextMenu.Item className="menu-item" disabled={busy} onSelect={open}>
                {t.t('statusStack.coding.openFile')}
              </ContextMenu.Item>
            )}
            {toggleStage && (
              <ContextMenu.Item className="menu-item" disabled={busy} onSelect={toggleStage}>
                {stageLabel}
              </ContextMenu.Item>
            )}
            {askRevert && (
              <ContextMenu.Item className="menu-item" disabled={busy} data-tone="danger" onSelect={askRevert}>
                {t.t('statusStack.coding.revert')}
              </ContextMenu.Item>
            )}
            {reveal && (
              <ContextMenu.Item className="menu-item" disabled={busy} onSelect={reveal}>
                {t.t('fileMenu.revealInSidebar')}
              </ContextMenu.Item>
            )}
            {path && <PathMenu cwd={repo} path={path} present={!!working} />}
          </ContextMenu.Content>
        </ContextMenu.Portal>
      </ContextMenu.Root>
      {open && (
        <button
          type="button"
          disabled={busy}
          aria-label={t.t('statusStack.coding.openFile')}
          title={t.t('statusStack.coding.openFile')}
          onClick={open}
        >
          <Codicon name="go-to-file" />
        </button>
      )}
      {toggleStage && (
        <button type="button" disabled={busy} aria-label={stageLabel} onClick={toggleStage}>
          <Codicon name={change.staged ? 'remove' : 'add'} />
        </button>
      )}
      {askRevert && (
        <button
          type="button"
          disabled={busy}
          aria-label={t.t('statusStack.coding.revert')}
          onClick={askRevert}
        >
          <Codicon name="discard" />
        </button>
      )}
    </div>
  )
}
