/** A task draft belongs to the board that opened it. Preserve edits while
 * comments arrive, and let the store reject a stale save without overwriting it. */

import {
  newRequestId,
  type BoardOptions,
  type CreateTask,
  type KanbanBoard,
  type TaskDetail,
  type TaskFields,
} from '@hermes/wire'
import { useState, type FormEvent } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { usePageRead } from '../overlay/read'
import { Codicon } from '../ui/icon'
import { Estimate, Operations } from './task-operations'

export type Target =
  | { readonly kind: 'create'; readonly start: NonNullable<CreateTask['start']> }
  | { readonly kind: 'edit'; readonly task: string }

interface EditorProps {
  readonly board: KanbanBoard
  readonly target: Target
  readonly close: () => void
  readonly saved: () => void
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const TaskEditor = (props: EditorProps) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const { target, board } = props
  const { state } = usePageRead(async () => {
    const client = await backends.client(activeProfile)
    const [options, detail] = await Promise.all([
      client.call('kanban.options', { board: board.board }),
      target.kind === 'edit' ? client.call('kanban.detail', { board: board.board, task: target.task }) : null,
    ])
    return { options, detail }
  })
  const [busy, setBusy] = useState(false)
  return (
    <DialogFrame
      open
      onOpenChange={open => !open && !busy && props.close()}
      title={
        target.kind === 'edit'
          ? (state.value?.detail?.card.title ?? target.task)
          : t.t('plugins.kanban.newTask')
      }
    >
      {state.status === 'failed' ? (
        <p role="alert" className="app-dialog-error">
          {message(state.error)}
        </p>
      ) : state.value === null ? (
        <Codicon name="loading" className="kanban-loading" />
      ) : (
        <TaskForm {...props} {...state.value} busy={busy} setBusy={setBusy} />
      )}
    </DialogFrame>
  )
}

interface FormProps extends EditorProps {
  readonly options: BoardOptions
  readonly detail: TaskDetail | null
  readonly busy: boolean
  readonly setBusy: (value: boolean) => void
}

const TaskForm = ({ board, target, options, detail, busy, setBusy, close, saved }: FormProps) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const [request] = useState(newRequestId)
  const initial = detail?.fields
  const [workspace, setWorkspace] = useState(options.workspace)
  const [error, setError] = useState<string | null>(null)
  const [edited, setEdited] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const archived = detail?.card.status === 'archived'
  const directory = options.directory
  const profiles = new Set(options.profiles)
  if (initial?.assignee) profiles.add(initial.assignee)

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy || (archived && !deleting)) return
    const data = new FormData(event.currentTarget)
    const text = (key: string) => String(data.get(key) ?? '').trim()
    const fields: TaskFields = {
      title: text('title'),
      body: String(data.get('body') ?? ''),
      assignee: text('assignee') || null,
      priority: Number(text('priority')),
      model: text('model') ? { model: text('model'), provider: text('provider') || null } : null,
      effort: text('effort'),
    }
    setBusy(true)
    setError(null)
    try {
      const client = await backends.client(activeProfile)
      if (target.kind === 'create') {
        await client.call('kanban.create', {
          board: board.board,
          request,
          fields,
          workspace,
          directory: workspace === 'scratch' ? null : text('directory') || null,
          parents: text('parent') ? [text('parent')] : [],
          skills: text('skills')
            .split(',')
            .map(skill => skill.trim())
            .filter(Boolean),
          goal: data.has('goal'),
          start: target.start,
        })
      } else if (deleting) {
        await client.call('kanban.delete', { board: board.board, task: target.task })
      } else if (detail !== null) {
        await client.call('kanban.edit', {
          board: board.board,
          task: target.task,
          before: detail.fields,
          fields,
        })
      }
      saved()
    } catch (failure) {
      setError(message(failure))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="kanban-editor">
      <form onSubmit={event => void submit(event)} onChange={() => setEdited(true)}>
        <fieldset className="kanban-fields" disabled={busy || archived}>
          <input
            name="title"
            aria-label={t.t('plugins.kanban.titlePlaceholder')}
            className="app-dialog-input"
            required
            defaultValue={initial?.title ?? ''}
            placeholder={
              target.kind === 'create' && target.start === 'triage'
                ? t.t('plugins.kanban.titlePlaceholderTriage')
                : t.t('plugins.kanban.titlePlaceholder')
            }
          />
          <textarea
            name="body"
            aria-label={t.t('plugins.kanban.description')}
            className="app-dialog-input"
            defaultValue={initial?.body ?? ''}
            placeholder={t.t('plugins.kanban.descPlaceholder')}
          />
          <div className="kanban-grid">
            <label>
              {t.t('plugins.kanban.assignee')}
              <select
                className="app-dialog-input"
                name="assignee"
                defaultValue={initial === undefined ? options.assignee : (initial.assignee ?? '')}
              >
                <option value="">{t.t('plugins.kanban.parkedOption')}</option>
                {[...profiles].map(profile => (
                  <option key={profile} value={profile}>
                    {profile === options.assignee
                      ? t.t('plugins.kanban.defaultOption', { name: profile })
                      : profile}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t.t('plugins.kanban.priority')}
              <input
                className="app-dialog-input"
                type="number"
                name="priority"
                defaultValue={initial?.priority ?? 0}
              />
            </label>
          </div>
          {target.kind === 'create' && (
            <>
              <div className="kanban-grid">
                <label>
                  {t.t('plugins.kanban.workspace')}
                  <select
                    className="app-dialog-input"
                    value={workspace}
                    onChange={event => {
                      const kind = event.currentTarget.value
                      if (kind === 'scratch' || kind === 'dir' || kind === 'worktree') setWorkspace(kind)
                    }}
                  >
                    {['scratch', 'dir', 'worktree'].map(kind => (
                      <option key={kind} value={kind}>
                        {kind}
                        {kind === options.workspace ? t.t('plugins.kanban.boardDefaultSuffix') : ''}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  {t.t('plugins.kanban.parent')}
                  <select name="parent" className="app-dialog-input">
                    <option value="">{t.t('plugins.kanban.noParent')}</option>
                    {board.tasks
                      .filter(task => task.status !== 'archived')
                      .map(task => (
                        <option key={task.id} value={task.id}>
                          {task.title || task.id}
                        </option>
                      ))}
                  </select>
                </label>
              </div>
              {workspace !== 'scratch' && (
                <label>
                  {t.t('plugins.kanban.workspaceOverride')}
                  <input
                    className="app-dialog-input"
                    name="directory"
                    required={workspace === 'dir' && !directory}
                    placeholder={
                      directory
                        ? t.t('plugins.kanban.workspaceInheritDir', { dir: directory })
                        : t.t('plugins.kanban.workspaceInheritGeneric')
                    }
                  />
                </label>
              )}
              <label>
                {t.t('plugins.kanban.skills')}
                <input
                  className="app-dialog-input"
                  name="skills"
                  placeholder={t.t('plugins.kanban.skillsPlaceholder')}
                />
              </label>
              <label className="kanban-check">
                <input type="checkbox" name="goal" />
                {t.t('plugins.kanban.goalMode')}
              </label>
            </>
          )}
          <ModelFields initial={initial} options={options} />
          <Estimate board={board.board} />
        </fieldset>
        {error && (
          <p className="app-dialog-error" role="alert">
            {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" onClick={close} disabled={busy}>
            {t.t('plugins.kanban.cancel')}
          </button>
          {archived ? (
            deleting ? (
              <button className="app-dialog-button" type="submit" disabled={busy} data-variant="danger">
                {t.t('settings.sessions.deletePermanently')}
              </button>
            ) : (
              <button
                className="app-dialog-button"
                type="button"
                disabled={busy}
                onClick={() => setDeleting(true)}
              >
                {t.t('plugins.kanban.delete')}
              </button>
            )
          ) : (
            <button className="app-dialog-button" type="submit" disabled={busy} data-variant="primary">
              {target.kind === 'edit' ? t.t('plugins.kanban.save') : t.t('plugins.kanban.createTask')}
            </button>
          )}
        </div>
      </form>
      {detail !== null && (
        <>
          <TaskHistory board={board} detail={detail} busy={busy} setBusy={setBusy} saved={saved} />
          <Operations
            board={board}
            detail={detail}
            busy={busy}
            setBusy={setBusy}
            saved={saved}
            edited={edited}
          />
        </>
      )}
    </div>
  )
}

const ModelFields = ({
  initial,
  options,
}: {
  readonly initial: TaskFields | undefined
  readonly options: BoardOptions
}) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const catalog = usePageRead(async () => (await backends.client(activeProfile)).call('models.list'))
  const providers = catalog.state.value?.providers ?? []
  const [provider, setProvider] = useState(initial?.model?.provider ?? '')
  const models = providers.find(entry => entry.id === provider)?.models ?? []
  return (
    <details
      open={
        (initial !== undefined && initial.model !== null) ||
        (initial !== undefined && initial.effort !== 'inherit')
      }
    >
      <summary>
        {t.t('plugins.kanban.model')} · {initial?.model?.model ?? t.t('plugins.kanban.modelInherit')}
      </summary>
      <div className="kanban-grid">
        <label>
          {t.t('settings.model.provider')}
          <input
            list="task-providers"
            className="app-dialog-input"
            name="provider"
            value={provider}
            onChange={event => setProvider(event.currentTarget.value)}
          />
          <datalist id="task-providers">
            {providers.map(item => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </datalist>
        </label>
        <label>
          {t.t('plugins.kanban.model')}
          <input
            list="task-models"
            className="app-dialog-input"
            name="model"
            required={provider.trim() !== ''}
            defaultValue={initial?.model?.model ?? ''}
          />
          <datalist id="task-models">
            {models.map(item => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </datalist>
        </label>
      </div>
      <label>
        {t.t('settings.model.reasoning')}
        <select className="app-dialog-input" name="effort" defaultValue={initial?.effort ?? 'inherit'}>
          {options.efforts.map(effort => (
            <option key={effort} value={effort}>
              {effort === 'inherit' ? t.t('plugins.kanban.modelInherit') : effort}
            </option>
          ))}
        </select>
      </label>
    </details>
  )
}

const TaskHistory = ({
  board,
  detail,
  busy,
  setBusy,
  saved,
}: Pick<FormProps, 'board' | 'busy' | 'setBusy' | 'saved'> & { readonly detail: TaskDetail }) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const [comments, setComments] = useState(detail.comments)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const post = async (requeue: boolean) => {
    if (!text.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      const note = await (
        await backends.client(activeProfile)
      ).call('kanban.comment', { board: board.board, task: detail.card.id, body: text.trim() })
      setComments(current => [...current, note])
      setText('')
      if (requeue) {
        await (
          await backends.client(activeProfile)
        ).call('kanban.reclaim', { board: board.board, task: detail.card.id, run: detail.card.run ?? null })
        saved()
      }
    } catch (failure) {
      setError(message(failure))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="kanban-history">
      <p>
        {t.t('plugins.kanban.workspace')} · {detail.workspace}
      </p>
      {detail.goal && <p>{t.t('plugins.kanban.goalMode')}</p>}
      {detail.skills.length > 0 && (
        <p>
          {t.t('plugins.kanban.skills')} · {detail.skills.join(', ')}
        </p>
      )}
      {detail.result && (
        <section>
          <strong>{t.t('plugins.kanban.result')}</strong>
          <p>{detail.result}</p>
        </section>
      )}
      <section>
        <strong>{t.t('plugins.kanban.comments', { n: comments.length })}</strong>
        {comments.map(comment => (
          <p key={comment.id}>
            <b>{comment.author}</b> · {comment.body}
          </p>
        ))}
        {detail.card.status !== 'archived' && (
          <form
            className="kanban-comment"
            onSubmit={event => {
              event.preventDefault()
              void post(false)
            }}
          >
            <textarea
              className="app-dialog-input"
              aria-label={t.t('plugins.kanban.comment')}
              placeholder={t.t('plugins.kanban.addComment')}
              value={text}
              disabled={busy}
              onChange={event => setText(event.currentTarget.value)}
            />
            <button className="app-dialog-button" type="submit" disabled={busy || !text.trim()}>
              {t.t('plugins.kanban.comment')}
            </button>
            {detail.card.status === 'running' && (
              <button
                className="app-dialog-button"
                type="button"
                disabled={busy || !text.trim()}
                onClick={() => void post(true)}
              >
                {t.t('plugins.kanban.requeueWithNote')}
              </button>
            )}
          </form>
        )}
        {error && (
          <p className="app-dialog-error" role="alert">
            {error}
          </p>
        )}
      </section>
      <details>
        <summary>{t.t('plugins.kanban.runs', { n: detail.runs.length })}</summary>
        {detail.runs.map((run, index) => (
          <div key={run.id ?? index}>
            <p>
              #{run.id} · {run.profile} · {run.outcome ?? run.status} ·{' '}
              {new Date(run.started_at * 1000).toLocaleString(t.locale)}
              {run.ended_at && ' – ' + new Date(run.ended_at * 1000).toLocaleString(t.locale)}
              {run.summary && ' · ' + run.summary}
              {run.error && ' · ' + run.error}
            </p>
            {run.metadata && <pre>{run.metadata}</pre>}
          </div>
        ))}
      </details>
      <details>
        <summary>{t.t('plugins.kanban.activity', { n: detail.activity.length })}</summary>
        {detail.activity.map((event, index) => (
          <div key={index}>
            <p>
              {event.kind} · {new Date(event.created_at * 1000).toLocaleString(t.locale)}
            </p>
            {event.detail && <pre>{event.detail}</pre>}
          </div>
        ))}
      </details>
    </div>
  )
}
