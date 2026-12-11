/**
 * `#/kanban`: the task board (main's Kanban plugin page), read from `kanban.board`. A lane per
 * column in the board's order, a card per task (title, assignee, the start of its body), a filter
 * over title, body and id. Empty lanes fold to a rail while the board has work, as main's do.
 *
 * Waiting on the wire (drawn disabled): moving a card (`kanban.move` answers `unsupported`,
 * services lead), a new task and orchestration settings (no verbs), other boards (no list verb).
 */

import type { KanbanTask } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { NONE } from '../core/store'
import { usePageRead } from '../overlay/read'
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

export const KanbanPage = () => {
  const { t, backends } = useServices()
  const read = usePageRead(async () => (await backends.client()).call('kanban.board', {}))
  const board = read.state.value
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
      {board === null ? (
        <div className="kanban-center">
          {read.state.status === 'failed' ? (
            <p className="kanban-note" role="alert">
              {read.state.error instanceof Error ? read.state.error.message : ''}
            </p>
          ) : (
            <Codicon className="kanban-loading" name="loading" />
          )}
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
            const folded = hasWork && cards.length === 0 && !unfolded.has(column)
            return (
              <section
                aria-label={label(column)}
                className="kanban-lane"
                data-folded={folded}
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
                      <Card key={task.id} task={task} />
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

const Card = ({ task }: { readonly task: KanbanTask }) => {
  const { t } = useServices()
  return (
    <article aria-label={task.title} className="kanban-card">
      <p className="kanban-card-title">{task.title}</p>
      {task.body.trim() !== '' && <p className="kanban-card-body">{task.body}</p>}
      <div className="kanban-card-meta">
        <span className="kanban-card-id">{task.id}</span>
        <span>{task.assignee ?? t.t('plugins.kanban.unassigned')}</span>
      </div>
    </article>
  )
}
