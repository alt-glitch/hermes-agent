import type { KanbanBoard, TaskDetail, TaskEstimate, TaskFile, WorkerLog } from '@hermes/wire'
import { useRef, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'

const message = (err: unknown) => (err instanceof Error ? err.message : String(err))

export const Estimate = ({ board }: { readonly board: string }) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const [estimate, setEstimate] = useState<TaskEstimate>()
  const [error, setError] = useState<string>()
  const [waiting, setWaiting] = useState(false)
  const run = async (form: HTMLFormElement | null) => {
    if (!form || waiting) return
    const data = new FormData(form)
    setWaiting(true)
    setError(undefined)
    try {
      const client = await backends.client(activeProfile)
      setEstimate(
        await client.call('kanban.estimate', {
          board,
          title: String(data.get('title') ?? ''),
          body: String(data.get('body') ?? ''),
        }),
      )
    } catch (failure) {
      setError(message(failure))
    } finally {
      setWaiting(false)
    }
  }
  return (
    <div className="kanban-estimate">
      <button
        type="button"
        className="app-dialog-button"
        disabled={waiting}
        title={t.t('plugins.kanban.estimateTipLong')}
        onClick={event => void run(event.currentTarget.form)}
      >
        {waiting
          ? t.t('plugins.kanban.estimating')
          : estimate
            ? t.t('plugins.kanban.reEstimate')
            : t.t('plugins.kanban.estimateEffort')}
      </button>
      <span>{t.t('plugins.kanban.makesModelCall')}</span>
      {estimate && (
        <p>
          <strong>
            {t.t('plugins.kanban.roughEstimate')} · {estimate.est_tokens.toLocaleString(t.locale)}{' '}
            {t.t('plugins.kanban.tokUnit')}
          </strong>
          {estimate.complexity && ' · ' + t.t(`plugins.kanban.complexity.${estimate.complexity}`)}
          {' · '}
          {estimate.rationale}
        </p>
      )}
      {error && (
        <p className="app-dialog-error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}

interface Props {
  readonly board: KanbanBoard
  readonly detail: TaskDetail
  readonly busy: boolean
  readonly setBusy: (value: boolean) => void
  readonly saved: () => void
  readonly edited: boolean
}

export const Operations = ({ board, detail, busy, setBusy, saved, edited }: Props) => {
  const { t, backends } = useServices()
  const activeProfile = useChatProfile()
  const { card } = detail
  const [files, setFiles] = useState(detail.attachments ?? [])
  const [parents, setParents] = useState(detail.parents)
  const [log, setLog] = useState<WorkerLog>()
  const [error, setError] = useState<string>()
  const input = useRef<HTMLInputElement>(null)
  const archived = card.status === 'archived'
  const target = { board: board.board, task: card.id }

  const run = async (work: (client: Awaited<ReturnType<typeof backends.client>>) => Promise<void>) => {
    if (busy) return
    setBusy(true)
    setError(undefined)
    try {
      await work(await backends.client(activeProfile))
    } catch (failure) {
      setError(message(failure))
    } finally {
      setBusy(false)
    }
  }

  const upload = (file: File) =>
    run(async client => {
      const item = await client.call('kanban.attach', {
        ...target,
        filename: file.name,
        content_type: file.type || null,
        content: new Uint8Array(await file.arrayBuffer()).toBase64(),
      })
      setFiles(current => [...current, item])
    })

  const download = (file: TaskFile) =>
    run(async client => {
      const { content } = await client.call('kanban.download', { ...target, id: file.id })
      const blob = new Blob([Uint8Array.fromBase64(content)], { type: 'application/octet-stream' })
      const anchor = document.createElement('a')
      anchor.href = URL.createObjectURL(blob)
      anchor.download = file.filename
      anchor.click()
      setTimeout(() => URL.revokeObjectURL(anchor.href), 1000)
    })

  const detach = (file: TaskFile) =>
    run(async client => {
      await client.call('kanban.detach', { ...target, id: file.id })
      setFiles(current => current.filter(item => item.id !== file.id))
    })

  const link = (parent: string, linked: boolean) =>
    run(async client => {
      await client.call('kanban.dependency', { board: board.board, parent, child: card.id, linked })
      setParents(current => (linked ? [...current, parent] : current.filter(id => id !== parent)))
    })
  const plan = (decompose: boolean) =>
    run(async client => {
      await client.call('kanban.plan', { ...target, decompose })
      saved()
    })
  const reclaim = () =>
    run(async client => {
      await client.call('kanban.reclaim', { ...target, run: card.run ?? null })
      saved()
    })

  return (
    <section className="kanban-operations">
      <div className="kanban-badges">
        {card.created_at && (
          <span>
            {t.t('plugins.kanban.metaCreated')} · {new Date(card.created_at * 1000).toLocaleString(t.locale)}
          </span>
        )}
        {card.created_by && (
          <span>
            {t.t('plugins.kanban.metaCreatedBy')} · {card.created_by}
          </span>
        )}
        {card.worker_pid && (
          <span>
            {t.t('plugins.kanban.metaWorkerPid')} · {card.worker_pid}
          </span>
        )}
        {card.block_kind && (
          <span title={t.t('plugins.kanban.blockKindTip', { kind: card.block_kind })}>
            {t.t('plugins.kanban.blockReason')} · {card.block_kind}
          </span>
        )}
        {!!card.block_recurrences && (
          <span>
            {t.t('plugins.kanban.blockRecurrences')} · {card.block_recurrences}
          </span>
        )}
        {!!card.consecutive_failures && (
          <span>
            {t.t('plugins.kanban.consecutiveFailures')} · {card.consecutive_failures}
          </span>
        )}
      </div>
      {card.last_failure_error && (
        <p>
          {t.t('plugins.kanban.lastFailureError')} · {card.last_failure_error}
        </p>
      )}
      {card.status === 'ready' && !card.assignee && (
        <p>
          <strong>{t.t('plugins.kanban.readyUnassignedTitle')}</strong>{' '}
          {t.t('plugins.kanban.readyUnassignedBody')}
        </p>
      )}
      {!!detail.diagnostics?.length && (
        <details open>
          <summary>{t.t('plugins.kanban.diagnosticsN', { n: detail.diagnostics.length })}</summary>
          {detail.diagnostics.map(item => (
            <div key={item.kind}>
              <strong>{item.title}</strong>
              <p>{item.detail}</p>
              {item.suggested.map(text => (
                <p key={text}>{text}</p>
              ))}
            </div>
          ))}
        </details>
      )}

      {card.status === 'running' && (
        <div>
          <button
            className="app-dialog-button"
            type="button"
            disabled={busy || edited}
            onClick={() => void reclaim()}
          >
            <Codicon name="debug-stop" />
            <code>kanban reclaim</code>
          </button>
        </div>
      )}
      {card.status === 'triage' && (
        <div className="kanban-plan">
          <button
            className="app-dialog-button"
            type="button"
            disabled={busy || edited}
            onClick={() => void plan(false)}
          >
            <code>kanban specify</code>
          </button>
          <button
            className="app-dialog-button"
            type="button"
            disabled={busy || edited}
            onClick={() => void plan(true)}
          >
            <code>kanban decompose</code>
          </button>
          <span>{t.t('plugins.kanban.makesModelCall')}</span>
        </div>
      )}
      <details className="kanban-links">
        <summary>
          {t.t('plugins.kanban.dependencies')} · {parents.length + detail.children.length}
        </summary>
        {parents.map(id => (
          <div key={id} className="kanban-row">
            <span>
              {t.t('plugins.kanban.blockedBy')} · {board.tasks.find(task => task.id === id)?.title || id}
            </span>
            {!archived && (
              <button
                type="button"
                aria-label={t.t('plugins.kanban.delete')}
                disabled={busy}
                onClick={() => void link(id, false)}
              >
                <Codicon name="close" />
              </button>
            )}
          </div>
        ))}
        {detail.children.map(id => (
          <p key={id}>
            {t.t('plugins.kanban.blocks')} · {board.tasks.find(task => task.id === id)?.title || id}
          </p>
        ))}
        {!archived && (
          <select
            aria-label={t.t('plugins.kanban.parent')}
            className="app-dialog-input"
            disabled={busy}
            value=""
            onChange={event => void link(event.currentTarget.value, true)}
          >
            <option value="" disabled>
              {t.t('plugins.kanban.parent')}
            </option>
            {board.tasks
              .filter(task => task.id !== card.id && !parents.includes(task.id) && task.status !== 'archived')
              .map(task => (
                <option key={task.id} value={task.id}>
                  {task.title}
                </option>
              ))}
          </select>
        )}
      </details>
      <details className="kanban-files">
        <summary>{t.t('plugins.kanban.attachments', { n: files.length })}</summary>
        {!files.length && <p>{t.t('plugins.kanban.noAttachments')}</p>}
        {files.map(file => (
          <div className="kanban-row" key={file.id}>
            <button type="button" disabled={busy} onClick={() => void download(file)}>
              <Codicon name="cloud-download" /> {file.filename} · {file.size.toLocaleString(t.locale)} B
            </button>
            {!archived && (
              <button
                type="button"
                aria-label={t.t('plugins.kanban.delete')}
                disabled={busy}
                onClick={() => void detach(file)}
              >
                <Codicon name="trash" />
              </button>
            )}
          </div>
        ))}
        {!archived && (
          <>
            <input
              type="file"
              hidden
              ref={input}
              onChange={event => {
                const file = event.currentTarget.files?.[0]
                if (file) void upload(file)
                event.currentTarget.value = ''
              }}
            />
            <button
              className="app-dialog-button"
              type="button"
              disabled={busy}
              onClick={() => input.current?.click()}
            >
              <Codicon name="attach" /> {t.t('plugins.kanban.uploadAttachment')}
            </button>
          </>
        )}
      </details>
      <div>
        <button
          className="app-dialog-button"
          type="button"
          disabled={busy}
          onClick={() => void run(async client => setLog(await client.call('kanban.log', target)))}
        >
          <Codicon name={log ? 'refresh' : 'output'} /> {t.t('plugins.kanban.workerLogTail')}
        </button>
        {log && <pre>{log.exists ? log.text : t.t('plugins.kanban.empty')}</pre>}
      </div>
      {error && (
        <p className="app-dialog-error" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
