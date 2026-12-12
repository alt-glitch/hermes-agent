/** The repository owns paths and mutations. The chat only chooses a starting
 * folder, which can be several levels down from the root. */
import type { Bridge } from '@hermes/desktop-ipc'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { Highlighted } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import { Codicon } from '../ui/icon'
import { useWatch } from './watch'
import './review.css'

type Scope = 'uncommitted' | 'branch'
const readReview = async (bridge: Bridge, cwd: string, scope: Scope) => {
  const repo = await bridge.invoke('fs.gitRoot', { path: cwd })
  if (!repo) return null
  const [status, changes, branches] = await Promise.all([
    bridge.invoke('git.status', { repo }),
    bridge.invoke('git.changes', { repo, scope }),
    bridge.invoke('git.branches', { repo }),
  ])
  return status && { repo, status, changes, branches }
}
type Review = NonNullable<Awaited<ReturnType<typeof readReview>>>

const Diff = ({
  review,
  file,
  scope,
}: {
  readonly review: Review
  readonly file: string
  readonly scope: Scope
}) => {
  const { bridge, markdown, t } = useServices()
  const diff = useMemo(
    () =>
      createResource((path: string) =>
        bridge.invoke('git.diff', {
          repo: review.repo,
          file: path,
          scope: scope === 'branch' ? 'branch' : 'head',
        }),
      ),
    [bridge, review.repo, scope],
  )
  const result = useStore(diff.state)
  useEffect(() => {
    void diff.load(file)
  }, [diff, file, review])
  return (
    <div className="workspace-source review-diff">
      {result.status === 'failed' ? (
        <p role="alert">{String(result.error)}</p>
      ) : result.value === null ? (
        t.t('common.loading')
      ) : result.value ? (
        <Highlighted
          key={result.value}
          code={result.value}
          highlighter={markdown.highlighter}
          language="diff"
        />
      ) : (
        t.t('statusStack.coding.noDiff')
      )}
    </div>
  )
}

const Changes = ({
  review,
  scope,
  refresh,
}: {
  readonly review: Review
  readonly scope: Scope
  readonly refresh: () => Promise<void>
}) => {
  const { bridge, t, workspace } = useServices()
  const { repo, changes, status, branches } = review
  const [file, setFile] = useState<string | null>(null)
  const [message, setMessage] = useState('')
  const [revert, setRevert] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const act = async (run: () => Promise<unknown>) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await run()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      await refresh()
      setBusy(false)
    }
  }
  const canCommit =
    scope === 'uncommitted' && !busy && !!status.staged && !status.conflicted && !!message.trim()
  const commit = (push: boolean) => {
    if (!canCommit) return
    void act(async () => {
      await bridge.invoke('git.commit', { repo, message: message.trim(), push: false, stagedOnly: true })
      setMessage('')
      // A push can fail after a successful commit. Keep the draft cleared.
      if (push) await bridge.invoke('git.push', { repo })
    })
  }
  const current = changes.files.find(f => f.path === file)
  return (
    <>
      <header className="workspace-heading">
        <Codicon name="git-branch" />
        <select
          value={status.branch ?? ''}
          disabled={busy}
          aria-label={t.t('statusStack.coding.scopeBranch')}
          onChange={event => {
            const branch = event.currentTarget.value
            void act(async () => {
              if (!(await bridge.invoke('git.switch', { repo, branch })))
                throw new Error(t.t('statusStack.coding.switchFailed', { branch }))
              const cwd = workspace.checkout.state.get().scope
              if (cwd) void workspace.checkout.load(cwd)
            })
          }}
        >
          {!branches.some(b => b.name === status.branch) && (
            <option value={status.branch ?? ''} disabled>
              {status.branch ?? t.t('statusStack.coding.detached')}
            </option>
          )}
          {branches.map(branch => (
            <option
              key={branch.name}
              value={branch.name}
              disabled={branch.checkedOut && branch.name !== status.branch}
            >
              {branch.name}
            </option>
          ))}
        </select>
        {status.ahead > 0 && (
          <span title={t.t('statusStack.coding.ahead', { count: status.ahead })}>↑{status.ahead}</span>
        )}
        {status.behind > 0 && (
          <span title={t.t('statusStack.coding.behind', { count: status.behind })}>↓{status.behind}</span>
        )}
        {scope === 'uncommitted' && changes.files.length > 0 && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void act(() => bridge.invoke('git.stage', { repo, files: null }))}
          >
            {t.t('statusStack.coding.stageAll')}
          </button>
        )}
      </header>
      {error && <p role="alert">{error}</p>}
      {scope === 'branch' && <p>{t.t('statusStack.coding.readOnlyScope')}</p>}
      <div className="review-files">
        {changes.files.length === 0 && <p>{t.t('statusStack.coding.noChanges')}</p>}
        {changes.files.map(change => (
          <div key={change.path} className="review-file" data-staged={change.staged}>
            <button
              type="button"
              aria-expanded={current === change}
              title={change.path}
              onClick={() => setFile(current === change ? null : change.path)}
            >
              {change.staged ? <Codicon name="check" /> : change.status}
              <span>{change.path}</span>
              <b>+{change.added}</b>
              <b>−{change.removed}</b>
            </button>
            {scope === 'uncommitted' && (
              <>
                <button
                  type="button"
                  disabled={busy}
                  aria-label={
                    change.staged ? t.t('statusStack.coding.unstage') : t.t('statusStack.coding.stage')
                  }
                  onClick={() =>
                    void act(() =>
                      bridge.invoke(change.staged ? 'git.unstage' : 'git.stage', {
                        repo,
                        files: [change.path],
                      }),
                    )
                  }
                >
                  <Codicon name={change.staged ? 'remove' : 'add'} />
                </button>
                <button
                  type="button"
                  disabled={busy}
                  aria-label={t.t('statusStack.coding.revert')}
                  onClick={() => setRevert(change.path)}
                >
                  <Codicon name="discard" />
                </button>
              </>
            )}
          </div>
        ))}
      </div>
      {current && <Diff key={current.path} review={review} scope={scope} file={current.path} />}
      {scope === 'uncommitted' && !!changes.files.length && (
        <div className="review-commit">
          <textarea
            aria-label={t.t('statusStack.coding.commit')}
            value={message}
            disabled={busy}
            placeholder={t.t('statusStack.coding.commitPlaceholder', { shortcut: 'Ctrl+Enter' })}
            maxLength={20000}
            rows={2}
            onChange={event => setMessage(event.currentTarget.value)}
            onKeyDown={event => {
              if (
                event.key === 'Enter' &&
                (event.ctrlKey || event.metaKey) &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault()
                commit(false)
              }
            }}
          />
          <div>
            <span>
              {t.t('statusStack.coding.staged')} · {status.staged}
            </span>
            <button type="button" disabled={!canCommit} onClick={() => commit(false)}>
              {t.t('statusStack.coding.commit')}
            </button>
            <button type="button" disabled={!canCommit || status.detached} onClick={() => commit(true)}>
              {t.t('statusStack.coding.commitAndPush')}
            </button>
          </div>
        </div>
      )}
      {revert !== null && (
        <ConfirmDialog
          open
          onOpenChange={() => setRevert(null)}
          title={t.t('statusStack.coding.revert') + ' · ' + revert}
          description={t.t('statusStack.coding.revertConfirm')}
          confirmLabel={t.t('statusStack.coding.revert')}
          busyLabel={t.t('common.loading')}
          failedLabel={t.t('common.error')}
          onConfirm={async () => {
            await bridge.invoke('git.revert', { repo, files: [revert] })
            await refresh()
          }}
        />
      )}
    </>
  )
}

export const GitReview = ({ cwd }: { readonly cwd: string }) => {
  const { bridge, t } = useServices()
  const [scope, setScope] = useState<Scope>('uncommitted')
  const review = useMemo(() => createResource(() => readReview(bridge, cwd, scope)), [bridge, cwd, scope])
  const result = useStore(review.state)
  const refresh = useCallback(() => review.load(cwd), [review, cwd])
  const reload = useCallback(() => void refresh(), [refresh])
  useWatch(bridge, cwd, reload)
  useEffect(() => {
    window.addEventListener('focus', reload)
    return () => window.removeEventListener('focus', reload)
  }, [reload])
  return (
    <>
      <header className="workspace-heading">
        {(['uncommitted', 'branch'] as const).map(option => (
          <button type="button" key={option} aria-pressed={scope === option} onClick={() => setScope(option)}>
            {option === 'branch'
              ? t.t('statusStack.coding.scopeBranch')
              : t.t('statusStack.coding.scopeUncommitted')}
          </button>
        ))}
        <span />
        <button type="button" aria-label={t.t('common.refresh')} onClick={() => void refresh()}>
          <Codicon name="refresh" />
        </button>
      </header>
      {result.status === 'failed' ? (
        <p role="alert">{String(result.error)}</p>
      ) : result.value ? (
        <Changes review={result.value} scope={scope} refresh={refresh} />
      ) : (
        <p>{result.status === 'ready' ? t.t('statusStack.coding.notRepo') : t.t('common.loading')}</p>
      )}
    </>
  )
}
