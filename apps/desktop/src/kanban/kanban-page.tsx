/** The Kanban board. Collapsed rails accept drops just like expanded columns. */

import type { KanbanTask } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuTrigger } from '../ui/context-menu'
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
  const { t } = useServices()
  const { board, moving, move, error } = useBoard()
  const [drag, setDrag] = useState<Drag | null>(null)
  const [search, setSearch] = useState('')
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set())
  const needle = search.trim().toLowerCase()
  const tasks = board?.tasks ?? NONE
  const shown = tasks.filter(
    task => needle === '' || `${task.title} ${task.body} ${task.id}`.toLowerCase().includes(needle),
  )
  const label = (name: string): string => {
    const key = COLUMN_LABEL[name]
    return key === undefined ? name : t.t(key)
  }
  const help = (name: string): string => {
    const key = COLUMN_HELP[name]
    return key === undefined ? '' : t.t(key)
  }
  const hasWork = tasks.length > 0
  const toggle = (name: string): void =>
    setUnfolded(current => {
      const next = new Set(current)
      if (!next.delete(name)) next.add(name)
      return next
    })

  return (
    <div className="kanban-page">
      <header className="kanban-header">
        <h1>{t.t('plugins.kanban.title')}</h1>
        <span className="kanban-count">{shown.length}</span>
        {board !== null && <span className="kanban-board-name">{board.board}</span>}
        <div className="kanban-search">
          <Codicon name="search" />
          <input
            aria-label={t.t('plugins.kanban.filterCards')}
            onChange={event => setSearch(event.currentTarget.value)}
            placeholder={t.t('plugins.kanban.filterCards')}
            value={search}
          />
        </div>
        <div className="kanban-tools">
          <button
            aria-label={t.t('plugins.kanban.orchestrationSettings')}
            className="kanban-icon-button"
            disabled
            type="button"
          >
            <Codicon name="organization" />
          </button>
          <button className="kanban-button" disabled type="button">
            <Codicon name="add" />
            {t.t('plugins.kanban.newTask')}
          </button>
        </div>
      </header>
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
            const folded = hasWork && cards.length === 0 && !unfolded.has(column)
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
                <button
                  aria-expanded={!folded}
                  aria-label={
                    folded
                      ? t.t('plugins.kanban.expand', { label: label(column) })
                      : t.t('plugins.kanban.collapse', { label: label(column) })
                  }
                  className="kanban-lane-head"
                  onClick={() => toggle(column)}
                  type="button"
                >
                  <span className="kanban-lane-name">{label(column)}</span>
                  <span className="kanban-lane-count">{cards.length}</span>
                </button>
                {!folded && (
                  <div className="kanban-lane-cards">
                    {cards.length === 0 && <p className="kanban-lane-empty">{t.t('plugins.kanban.empty')}</p>}
                    {cards.map(task => (
                      <Card
                        key={task.id}
                        task={task}
                        disabled={moving !== null}
                        dragging={drag?.task.id === task.id && drag.board === board.board}
                        onDrag={active => setDrag(active ? { board: board.board, task } : null)}
                        onMove={target => void move(task.id, target)}
                        targets={board.columns.filter(name => name !== column && !LOCKED.has(name))}
                        label={label}
                      />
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
  readonly dragging: boolean
  readonly onDrag: (active: boolean) => void
  readonly onMove: (target: string) => void
  readonly targets: readonly string[]
  readonly label: (target: string) => string
}

const Card = ({ task, disabled, dragging, onDrag, onMove, targets, label }: CardProps) => {
  const { t } = useServices()
  return (
    <ContextMenu>
      <ContextMenuTrigger asChild disabled={disabled}>
        <article
          aria-label={task.title}
          className="kanban-card"
          draggable={!disabled}
          tabIndex={0}
          data-dragging={dragging}
          onDragStart={event => {
            event.dataTransfer.setData(CARD_TYPE, task.id)
            event.dataTransfer.effectAllowed = 'move'
            onDrag(true)
          }}
          onDragEnd={() => onDrag(false)}
        >
          <p className="kanban-card-title">{task.title}</p>
          {task.body.trim() !== '' && <p className="kanban-card-body">{task.body}</p>}
          <div className="kanban-card-meta">
            <span className="kanban-card-id">{task.id}</span>
            <span>{task.assignee ?? t.t('plugins.kanban.unassigned')}</span>
          </div>
        </article>
      </ContextMenuTrigger>
      <ContextMenuContent>
        {targets.map(target => (
          <ContextMenuItem key={target} disabled={disabled} onSelect={() => onMove(target)}>
            {t.t('plugins.kanban.moveTo', { label: label(target) })}
          </ContextMenuItem>
        ))}
      </ContextMenuContent>
    </ContextMenu>
  )
}
