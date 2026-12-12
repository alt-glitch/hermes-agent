/** Desktop retains its own board selection. Switching here must not reroute CLI workers. */

import { isJsonArray, parseJson, type BoardInfo, type BoardList } from '@hermes/wire'
import { useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { usePageRead } from '../overlay/read'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu'
import { Codicon } from '../ui/icon'

const PINS = 'hermes.plugin.kanban.pinnedBoards'

type Action = { kind: 'create' } | { kind: 'rename' | 'settings' | 'archive'; before: BoardInfo }

interface SwitcherProps {
  readonly list: BoardList
  readonly slug: string
  readonly disabled: boolean
  readonly choose: (slug: string) => void
}

export const BoardSwitcher = ({ list, slug, disabled, choose }: SwitcherProps) => {
  const { t, kv } = useServices()
  const [action, setAction] = useState<Action | null>(null)
  const [pins, setPins] = useState<readonly string[]>(() => {
    const saved = parseJson(kv.get(PINS) ?? '')
    return saved !== undefined && isJsonArray(saved)
      ? [...new Set(saved.filter((v): v is string => typeof v === 'string'))]
      : []
  })
  const [dragging, setDragging] = useState<string | null>(null)
  const current = list.boards.find(board => board.slug === slug)
  const pinned = pins.includes(slug)
  const visible = pins.flatMap(pin => list.boards.filter(board => board.slug === pin))
  const persist = (next: readonly string[]) => {
    setPins(next)
    kv.set(PINS, JSON.stringify(next))
  }
  const reorder = (from: string, to: string) => {
    if (from === to || !pins.includes(from) || !pins.includes(to)) return
    const next = pins.filter(pin => pin !== from)
    next.splice(pins.indexOf(to), 0, from)
    persist(next)
  }
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            className="kanban-switch"
            disabled={disabled}
            type="button"
            aria-label={t.t('plugins.kanban.switchBoard')}
          >
            <Codicon name="project" />
            {current?.name ?? slug}
            <Codicon name="chevron-down" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          {list.boards.map(entry => (
            <DropdownMenuItem key={entry.slug} onSelect={() => choose(entry.slug)}>
              <Codicon name={entry.slug === slug ? 'check' : 'project'} />
              {entry.name}
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          {current !== undefined && (
            <>
              <DropdownMenuItem onSelect={() => setAction({ kind: 'rename', before: current })}>
                <Codicon name="edit" />
                {t.t('plugins.kanban.renameDots')}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setAction({ kind: 'settings', before: current })}>
                <Codicon name="settings-gear" />
                {t.t('plugins.kanban.settingsDots')}
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => persist(pinned ? pins.filter(pin => pin !== slug) : [...pins, slug])}
              >
                <Codicon name={pinned ? 'pinned' : 'pin'} />
                {t.t(pinned ? 'plugins.kanban.unpinBoard' : 'plugins.kanban.pinBoard')}
              </DropdownMenuItem>
            </>
          )}
          <DropdownMenuItem onSelect={() => setAction({ kind: 'create' })}>
            <Codicon name="add" />
            {t.t('plugins.kanban.newBoardDots')}
          </DropdownMenuItem>
          {current !== undefined && current.slug !== 'default' && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                variant="destructive"
                onSelect={() => setAction({ kind: 'archive', before: current })}
              >
                <Codicon name="trash" />
                {t.t('common.delete')}
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {visible.length > 0 && (
        <div className="kanban-pins" role="group" aria-label={t.t('plugins.kanban.pinnedBoards')}>
          {visible.map((entry, index) => (
            <button
              type="button"
              key={entry.slug}
              aria-pressed={entry.slug === slug}
              disabled={disabled}
              title={t.t('plugins.kanban.pinnedBoardsHint')}
              onClick={() => choose(entry.slug)}
              draggable={!disabled}
              onDragStart={event => {
                event.dataTransfer.effectAllowed = 'move'
                setDragging(entry.slug)
              }}
              onDragEnd={() => setDragging(null)}
              onDragOver={event => {
                if (dragging) event.preventDefault()
              }}
              onDrop={event => {
                if (!dragging) return
                event.preventDefault()
                reorder(dragging, entry.slug)
                setDragging(null)
              }}
              onKeyDown={event => {
                const direction = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0
                const other = visible[index + direction]
                if (event.altKey && direction && other) {
                  event.preventDefault()
                  reorder(entry.slug, other.slug)
                }
              }}
            >
              {entry.name}
            </button>
          ))}
        </div>
      )}
      {action !== null && (
        <BoardDialog
          action={action}
          close={() => setAction(null)}
          saved={next => {
            if (action.kind === 'archive') persist(pins.filter(pin => pin !== action.before.slug))
            setAction(null)
            choose(next)
          }}
        />
      )}
    </>
  )
}

const BoardDialog = ({
  action,
  close,
  saved,
}: {
  readonly action: Action
  readonly close: () => void
  readonly saved: (slug: string) => void
}) => {
  const { t, backends, toasts } = useServices()
  const hasProject = action.kind === 'create' || action.kind === 'settings'
  const { state } = usePageRead(async () =>
    hasProject ? (await backends.client()).call('projects.list') : { projects: [] },
  )
  const [name, setName] = useState(action.kind === 'create' ? '' : action.before.name)
  const [project, setProject] = useState(action.kind === 'create' ? '' : (action.before.project ?? ''))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const slug = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
  const title =
    action.kind === 'create'
      ? t.t('plugins.kanban.newBoard')
      : action.kind === 'archive'
        ? t.t('plugins.kanban.deleteBoardTitle', { name })
        : action.kind === 'rename'
          ? t.t('plugins.kanban.renameBoardTitle')
          : t.t('plugins.kanban.boardSettingsFor', { name })
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const client = await backends.client()
      if (action.kind === 'archive') {
        const result = await client.call('kanban.archive_board', { before: action.before })
        toasts.show({
          kind: 'success',
          message: t.t('plugins.kanban.boardArchived', { path: result.destination }),
        })
        saved('')
      } else {
        const fields = { name: name.trim(), project: project || null }
        const result =
          action.kind === 'create'
            ? await client.call('kanban.create_board', { ...fields, slug })
            : await client.call('kanban.update_board', { ...fields, before: action.before })
        saved(result.slug)
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }
  return (
    <DialogFrame title={title} open onOpenChange={open => !open && !busy && close()}>
      <form className="kanban-board-editor" onSubmit={event => void submit(event)}>
        {action.kind === 'archive' && <p>{t.t('plugins.kanban.deleteBoardConfirm')}</p>}
        {(action.kind === 'create' || action.kind === 'rename') && (
          <label>
            {t.t('plugins.kanban.name')}
            <input
              className="app-dialog-input"
              required
              placeholder={t.t('plugins.kanban.boardNamePlaceholder')}
              value={name}
              disabled={busy}
              onChange={event => setName(event.currentTarget.value)}
            />
            {action.kind === 'create' && <small>{t.t('plugins.kanban.slug', { slug })}</small>}
          </label>
        )}
        {hasProject && (
          <label>
            {t.t('plugins.kanban.project')}
            <select
              className="app-dialog-input"
              value={project}
              disabled={busy || state.value === null}
              onChange={event => setProject(event.currentTarget.value)}
            >
              <option value="">{t.t('plugins.kanban.noProject')}</option>
              {state.value?.projects.map(item => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {state.status === 'failed' && state.error instanceof Error && (
          <p role="alert" className="app-dialog-error">
            {state.error.message}
          </p>
        )}
        {error && (
          <p role="alert" className="app-dialog-error">
            {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button type="button" className="app-dialog-button" disabled={busy} onClick={close}>
            {t.t('plugins.kanban.cancel')}
          </button>
          <button
            className="app-dialog-button"
            disabled={busy || !name.trim() || (action.kind === 'create' && !slug)}
            type="submit"
            data-variant={action.kind === 'archive' ? 'danger' : 'primary'}
          >
            {action.kind === 'archive'
              ? t.t('common.delete')
              : action.kind === 'create'
                ? t.t('plugins.kanban.createBoard')
                : t.t('plugins.kanban.save')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}
