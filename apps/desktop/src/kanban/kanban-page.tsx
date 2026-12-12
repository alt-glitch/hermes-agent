/** The Kanban board. Collapsed rails accept drops just like expanded columns. */

import type { KanbanBoard, KanbanTask } from '@hermes/wire'
import { Fragment, useMemo, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuTrigger } from '../ui/context-menu'
import {
  BatchBar,
  Filters,
  Intro,
  groupRunning,
  tenantOf,
  useColumns,
  type BatchAction,
} from './board-controls'
import { BoardSwitcher } from './board-switcher'
import { createBoardReader } from './events'
import { Orchestration } from './orchestration'
import { TaskEditor, type Target } from './task-editor'
import { useBoard } from './use-board'
import { Codicon } from '../ui/icon'
import type { MessageKey } from '../i18n/types'
import './kanban.css'

const COLUMN_LABEL: Readonly<Record<string, MessageKey>> = {
  triage: 'plugins.kanban.col.triage.label',
  todo: 'plugins.kanban.col.todo.label',
  scheduled: 'plugins.kanban.col.scheduled.label',
  ready: 'plugins.kanban.col.ready.label',
  running: 'plugins.kanban.col.running.label',
  blocked: 'plugins.kanban.col.blocked.label',
  review: 'plugins.kanban.col.review.label',
  done: 'plugins.kanban.col.done.label',
  archived: 'plugins.kanban.col.archived.label',
}

const COLUMN_HELP: Readonly<Record<string, MessageKey>> = {
  triage: 'plugins.kanban.col.triage.help',
  todo: 'plugins.kanban.col.todo.help',
  scheduled: 'plugins.kanban.col.scheduled.help',
  ready: 'plugins.kanban.col.ready.help',
  running: 'plugins.kanban.col.running.help',
  blocked: 'plugins.kanban.col.blocked.help',
  review: 'plugins.kanban.col.review.help',
  done: 'plugins.kanban.col.done.help',
  archived: 'plugins.kanban.col.archived.help',
}

const CARD_TYPE = 'application/x-hermes-kanban-card'
const LOCKED = new Set(['running', 'scheduled', 'review'])

interface Drag {
  readonly board: string
  readonly task: KanbanTask
  readonly over?: string
}

export const KanbanPage = () => {
  const { backends } = useServices()
  const profile = useChatProfile()
  const watch = useMemo(createBoardReader, [])
  return <ProfileBoard key={JSON.stringify([backends.connection, profile])} watch={watch} />
}

const ProfileBoard = ({ watch }: { readonly watch: ReturnType<typeof createBoardReader> }) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const { board, moving, move, error, archived, setArchived, reload, list, select } = useBoard(watch)
  const [editor, setEditor] = useState<{ board: KanbanBoard; target: Target } | null>(null)
  const open = (target: Target) => {
    if (board !== null) setEditor({ board, target })
  }
  const [drag, setDrag] = useState<Drag | null>(null)
  const [settings, setSettings] = useState(false)
  const [search, setSearch] = useState('')
  const [assignee, setAssignee] = useState('')
  const [tenant, setTenant] = useState('')
  const [selection, setSelection] = useState<ReadonlySet<string>>(new Set())
  const [changing, setChanging] = useState(false)
  const [batchError, setBatchError] = useState<string | null>(null)
  const disabled = moving !== null || changing
  const needle = search.trim().toLowerCase()
  const tasks = board?.tasks ?? NONE
  const shown = tasks.filter(
    task =>
      (!assignee || task.assignee === assignee) &&
      (!tenant || tenantOf(task) === tenant) &&
      (needle === '' ||
        `${task.title} ${task.body} ${task.id} ${task.assignee ?? ''} ${tenantOf(task)}`
          .toLowerCase()
          .includes(needle)),
  )
  const label = (name: string): string => {
    const key = COLUMN_LABEL[name]
    return key === undefined ? name : t.t(key)
  }
  const help = (name: string): string => {
    const key = COLUMN_HELP[name]
    return key === undefined ? '' : t.t(key)
  }
  const lanes = useColumns(board, shown)
  const selected = shown.filter(task => selection.has(task.id))
  const clear = () => {
    setSelection(new Set())
    setBatchError(null)
  }
  const toggleSelected = (key: string) => {
    const next = new Set(selection)
    if (!next.delete(key)) next.add(key)
    setSelection(next)
    setBatchError(null)
  }
  const change = async (action: BatchAction) => {
    if (board === null || disabled) return
    setChanging(true)
    setBatchError(null)
    const failed = new Map<string, string>()
    try {
      const client = await backends.client(activeProfile)
      await Promise.all(
        selected.map(async card => {
          const ref = { board: board.board, task: card.id }
          try {
            if (action.kind === 'delete') await client.call('kanban.delete', ref)
            else if (action.kind === 'move')
              await client.call('kanban.move', { ...ref, status: action.status })
            else {
              await client.call('kanban.reassign', {
                ...ref,
                run: card.run ?? null,
                assignee: action.profile,
              })
            }
          } catch (failure) {
            failed.set(card.id, failure instanceof Error ? failure.message : String(failure))
          }
        }),
      )
      setSelection(new Set(failed.keys()))
      if (failed.size > 0) {
        setBatchError(
          t.t('plugins.kanban.bulkFailed', {
            failed: failed.size,
            total: selected.length,
            err: [...failed.values()][0] ?? t.t('plugins.kanban.refused'),
          }),
        )
      }
    } catch (failure) {
      setBatchError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setChanging(false)
      await reload()
    }
  }

  return (
    <div className="kanban-page">
      <header className="kanban-header">
        <h1>{t.t('plugins.kanban.title')}</h1>
        <span className="kanban-count">{shown.length}</span>
        {board !== null && list !== null && (
          <BoardSwitcher
            list={list}
            slug={board.board}
            disabled={disabled}
            choose={slug => {
              setSearch('')
              setAssignee('')
              setTenant('')
              clear()
              select(slug)
            }}
          />
        )}
        <div className="kanban-search">
          <Codicon name="search" />
          <input
            aria-label={t.t('plugins.kanban.filterCards')}
            onChange={event => setSearch(event.currentTarget.value)}
            placeholder={t.t('plugins.kanban.filterCards')}
            value={search}
          />
        </div>
        <Filters
          tasks={tasks}
          assignee={assignee}
          tenant={tenant}
          setAssignee={setAssignee}
          setTenant={setTenant}
          byProfile={lanes.byProfile}
          toggleProfiles={lanes.toggleProfiles}
        />
        <div className="kanban-tools">
          <label className="kanban-check">
            <input
              type="checkbox"
              checked={archived}
              disabled={disabled}
              onChange={event => setArchived(event.currentTarget.checked)}
            />
            {t.t('plugins.kanban.showArchived')}
          </label>
          <button
            aria-label={t.t('plugins.kanban.orchestrationSettings')}
            className="kanban-icon-button"
            aria-expanded={settings}
            onClick={() => setSettings(current => !current)}
            type="button"
          >
            <Codicon name="organization" />
          </button>
          <button
            className="kanban-button"
            disabled={board === null}
            onClick={() => open({ kind: 'create', start: 'queue' })}
            type="button"
          >
            <Codicon name="add" />
            {t.t('plugins.kanban.newTask')}
          </button>
        </div>
      </header>
      {settings && <Orchestration />}
      <Intro />
      {batchError !== null && (
        <p role="alert" className="kanban-error">
          {batchError}
        </p>
      )}
      {board !== null && selected.length > 0 && editor === null && (
        <BatchBar
          key={board.board}
          board={board}
          selected={selected}
          disabled={disabled}
          targets={board.columns.filter(column => !LOCKED.has(column) && column !== 'archived')}
          label={label}
          apply={action => void change(action)}
          clear={clear}
        />
      )}
      {editor !== null && (
        <TaskEditor
          {...editor}
          close={() => setEditor(null)}
          saved={() => {
            setEditor(null)
            setSearch('')
            void reload()
          }}
        />
      )}
      {error !== null && (
        <p className="kanban-error" role="alert">
          {error}
        </p>
      )}
      {board === null ? (
        <div className="kanban-center">
          {error === null && <Codicon className="kanban-loading" name="loading" />}
        </div>
      ) : shown.length === 0 ? (
        <div className="kanban-center">
          <div className="kanban-empty">
            <Codicon className="kanban-empty-icon" name="project" />
            <p>{needle === '' ? t.t('plugins.kanban.noTasks') : t.t('plugins.kanban.noMatch')}</p>
          </div>
        </div>
      ) : (
        <div className="kanban-lanes">
          {board.columns.map(column => {
            const cards = shown.filter(task => task.status === column)
            const source =
              drag?.board === board.board &&
              !LOCKED.has(column) &&
              drag.task.status !== column &&
              tasks.some(task => task.id === drag.task.id && task.status === drag.task.status)
                ? drag.task
                : null
            const folded = lanes.folded(column)
            const groups = groupRunning(
              cards,
              column === 'running' && lanes.byProfile,
              t.t('plugins.kanban.unassigned'),
            )
            return (
              <section
                aria-label={label(column)}
                className="kanban-lane"
                data-folded={folded}
                data-column={column}
                data-over={source !== null && drag?.over === column}
                onDragOver={event => {
                  if (source === null || !event.dataTransfer.types.includes(CARD_TYPE)) return
                  event.preventDefault()
                  event.dataTransfer.dropEffect = 'move'
                  if (drag?.over !== column) setDrag({ board: board.board, task: source, over: column })
                }}
                onDragLeave={event => {
                  if (
                    event.relatedTarget instanceof Node &&
                    event.currentTarget.contains(event.relatedTarget)
                  )
                    return
                  if (source !== null && drag?.over === column) setDrag({ board: board.board, task: source })
                }}
                onDrop={event => {
                  if (source === null || event.dataTransfer.getData(CARD_TYPE) !== source.id) return
                  event.preventDefault()
                  setDrag(null)
                  void move(source.id, column)
                }}
                key={column}
                title={help(column)}
              >
                <div className="kanban-lane-heading">
                  <button
                    aria-expanded={!folded}
                    aria-label={
                      folded
                        ? t.t('plugins.kanban.expand', { label: label(column) })
                        : t.t('plugins.kanban.collapse', { label: label(column) })
                    }
                    className="kanban-lane-head"
                    onClick={() => lanes.toggle(column)}
                    type="button"
                  >
                    <span className="kanban-lane-name">{label(column)}</span>
                    <span className="kanban-lane-count">{cards.length}</span>
                  </button>
                  {['triage', 'todo', 'ready', 'blocked'].includes(column) && (
                    <button
                      type="button"
                      className="kanban-icon-button kanban-add"
                      aria-label={t.t('plugins.kanban.newTaskIn', { label: label(column) })}
                      onClick={() =>
                        open({
                          kind: 'create',
                          start: column === 'triage' || column === 'blocked' ? column : 'queue',
                        })
                      }
                    >
                      <Codicon name="add" />
                    </button>
                  )}
                </div>
                {!folded && (
                  <div className="kanban-lane-cards">
                    {cards.length === 0 && <p className="kanban-lane-empty">{t.t('plugins.kanban.empty')}</p>}
                    {groups.map(group => (
                      <Fragment key={group.name}>
                        {group.name !== null && (
                          <div className="kanban-team">
                            <span>{group.name}</span>
                            <span>{group.cards.length}</span>
                          </div>
                        )}
                        {group.cards.map(task => (
                          <Card
                            key={task.id}
                            task={task}
                            selected={selection.has(task.id)}
                            onSelect={() => toggleSelected(task.id)}
                            disabled={disabled}
                            dragging={drag?.task.id === task.id && drag.board === board.board}
                            onDrag={active => setDrag(active ? { board: board.board, task } : null)}
                            onOpen={() => open({ kind: 'edit', task: task.id })}
                            onMove={target => void move(task.id, target)}
                            targets={board.columns.filter(
                              name => name !== column && !LOCKED.has(name) && name !== 'archived',
                            )}
                            label={label}
                          />
                        ))}
                      </Fragment>
                    ))}
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}

interface CardProps {
  readonly task: KanbanTask
  readonly disabled: boolean
  readonly selected: boolean
  readonly onSelect: () => void
  readonly dragging: boolean
  readonly onDrag: (active: boolean) => void
  readonly onOpen: () => void
  readonly onMove: (target: string) => void
  readonly targets: readonly string[]
  readonly label: (target: string) => string
}

const Card = ({
  task,
  disabled,
  selected,
  onSelect,
  dragging,
  onDrag,
  onOpen,
  onMove,
  targets,
  label,
}: CardProps) => {
  const { t } = useServices()
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild disabled={disabled}>
        <button
          type="button"
          onClick={event => (event.metaKey || event.ctrlKey ? onSelect() : onOpen())}
          aria-pressed={selected}
          disabled={disabled}
          aria-label={task.title}
          className="kanban-card"
          draggable={!disabled}
          data-dragging={dragging}
          onDragStart={event => {
            event.dataTransfer.setData(CARD_TYPE, task.id)
            event.dataTransfer.effectAllowed = 'move'
            onDrag(true)
          }}
          onDragEnd={() => onDrag(false)}
        >
          <span className="kanban-card-title">
            {selected && <Codicon name="check" />}
            {task.title}
          </span>
          {task.body.trim() !== '' && <span className="kanban-card-body">{task.body}</span>}
          <CardEvidence task={task} />
          <span className="kanban-card-meta">
            <span className="kanban-card-id">{task.id}</span>
            <span>{task.assignee ?? t.t('plugins.kanban.unassigned')}</span>
          </span>
        </button>
      </ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem onSelect={onOpen}>{t.t('plugins.kanban.open')}</ContextMenuItem>
        <ContextMenuItem onSelect={onSelect}>
          {selected ? t.t('plugins.kanban.deselect') : t.t('plugins.kanban.select', { modifier: 'Ctrl/⌘' })}
        </ContextMenuItem>
        {targets.map(target => (
          <ContextMenuItem key={target} disabled={disabled} onSelect={() => onMove(target)}>
            {t.t('plugins.kanban.moveTo', { label: label(target) })}
          </ContextMenuItem>
        ))}
        {task.status !== 'archived' && (
          <ContextMenuItem onSelect={() => onMove('archived')}>
            {t.t('plugins.kanban.archive')}
          </ContextMenuItem>
        )}
      </ContextMenuContent>
    </ContextMenu>
  )
}

const CardEvidence = ({ task }: { readonly task: KanbanTask }) => {
  const { t } = useServices()
  const stalled =
    task.status === 'running' && (!task.last_heartbeat_at || Date.now() / 1000 - task.last_heartbeat_at > 120)
  return (
    <>
      {task.latest_summary && (
        <span className="kanban-card-body" title={t.t('plugins.kanban.latestSummary')}>
          {task.latest_summary}
        </span>
      )}
      <span className="kanban-badges">
        {!!task.priority && <span title={t.t('plugins.kanban.metaPriority')}>↑ {task.priority}</span>}
        {!!task.children && (
          <span title={t.t('plugins.kanban.blocks')}>
            <Codicon name="list-tree" />
            {task.finished_children ?? 0}/{task.children}
          </span>
        )}
        {!!task.parents && (
          <span title={t.t('plugins.kanban.blockedBy')}>
            <Codicon name="link" />
            {task.parents}
          </span>
        )}
        {!!task.comments && (
          <span>
            <Codicon name="comment" />
            {task.comments}
          </span>
        )}
        {!!task.files && (
          <span>
            <Codicon name="attach" />
            {task.files}
          </span>
        )}
        {task.tenant && <span title={t.t('plugins.kanban.metaTenant')}>{task.tenant}</span>}
        {task.model && <span title={t.t('plugins.kanban.model')}>{task.model}</span>}
        {task.goal && (
          <span title={t.t('plugins.kanban.goalMode')}>
            <Codicon name="target" />
          </span>
        )}
        {task.scheduled_until && (
          <span>
            <Codicon name="clock" />
            {new Date(task.scheduled_until * 1000).toLocaleString(t.locale)}
          </span>
        )}
        {stalled && (
          <span className="kanban-alert" title={t.t('plugins.kanban.arcStale')}>
            {t.t('plugins.kanban.noHeartbeat')}
          </span>
        )}
        {task.status === 'ready' && !task.assignee && (
          <span className="kanban-alert" title={t.t('plugins.kanban.wontRunTip')}>
            {t.t('plugins.kanban.wontRun')}
          </span>
        )}
        {task.diagnostic && (
          <span className="kanban-alert">
            <Codicon name="warning" />
            {task.diagnostic}
          </span>
        )}
      </span>
    </>
  )
}
