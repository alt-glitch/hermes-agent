/** The repository owns paths and mutations. The chat only chooses a starting
 * folder, which can be several levels down from the root. */
import { composing } from '../core/ime'
import { AnimatedInt } from '../ui/animated-int'
import type { Bridge } from '@hermes/desktop-ipc'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useServices } from '../app/services'
import { Highlighted } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import type { Store } from '../core/store'
import { ConfirmDialog } from '../menus/dialogs'
import { gitError } from './git-error'
import { Codicon } from '../ui/icon'
import { FilePreview } from './preview'
import { reviewFile, reviewRows, type ReviewRow } from './review-files'
import { ReviewEntry } from './review-entry'
import { useWatch } from './watch'
import './review.css'

type Scope = 'uncommitted' | 'branch' | 'lastTurn'
const scopeKey = 'hermes.desktop.reviewScope'
const treeModeKey = 'hermes.desktop.reviewTreeMode'
const readReview = async (bridge: Bridge, cwd: string, scope: Scope, base: string | null) => {
  const repo = await bridge.invoke('fs.gitRoot', { path: cwd })
  if (!repo) return null
  const [status, changes, branches] = await Promise.all([
    bridge.invoke('git.status', { repo }),
    scope === 'lastTurn'
      ? base
        ? bridge.invoke('git.changes', { repo, scope: 'since', ref: base })
        : { files: [], base: null, stageVersion: null, indexVersion: null, omitted: 0 }
      : bridge.invoke('git.changes', { repo, scope }),
    bridge.invoke('git.branches', { repo }),
  ])
  return status && { repo, cwd, status, changes, branches }
}
type Review = NonNullable<Awaited<ReturnType<typeof readReview>>>

// Looking up a PR contacts GitHub. Only do it when the user asks. Keep
// lookup, publication and opening an external URL as separate decisions.
const Publish = ({
  repo,
  branch,
  busy,
  act,
}: {
  readonly repo: string
  readonly branch: string
  readonly busy: boolean
  readonly act: (run: () => Promise<unknown>) => Promise<void>
}) => {
  const { bridge, t, toasts } = useServices()
  const [confirm, ask] = useState<'push' | 'create' | null>(null)
  const [link, showLink] = useState<string | null>(null)
  const lookup = async () => {
    const result = await bridge.invoke('git.prs', { repo, branches: [branch], numbers: [] })
    if (!result.ghReady) throw new Error(t.t('statusStack.coding.ghMissing'))
    const existing = result.prs.find(pr => pr.branch === branch && pr.state === 'open')
    if (existing) showLink(existing.url)
    else if (result.incomplete) throw new Error('Could not check for an existing pull request. Try again.')
    else ask('create')
  }
  const publish = async () => {
    if (confirm === 'create') showLink(await bridge.invoke('git.createPr', { repo, branch }))
    else if (confirm === 'push') {
      await bridge.invoke('git.push', { repo, branch })
      toasts.show({ kind: 'success', message: 'Pushed ' + branch })
    }
  }
  const open = async () => {
    if (!link || !link.startsWith('https://') || !(await bridge.invoke('shell.openExternal', { url: link })))
      throw new Error('Could not open the pull request.')
  }
  return (
    <div className="review-publish">
      <button type="button" disabled={busy} onClick={() => ask('push')}>
        <Codicon name="cloud-upload" /> Push
      </button>
      <button
        type="button"
        disabled={busy}
        title={link ?? undefined}
        onClick={() => void act(link ? open : lookup)}
      >
        <Codicon name="git-pull-request" />
        {link ? t.t('statusStack.coding.openPr') : t.t('sidebar.filter.pullRequest')}
      </button>
      {confirm && !busy && (
        <ConfirmDialog
          open
          onOpenChange={() => ask(null)}
          title={(confirm === 'push' ? 'Push' : t.t('statusStack.coding.createPr')) + ' · ' + branch}
          description={
            confirm === 'push'
              ? 'Push the committed changes on this branch to its remote?'
              : 'Push this branch and create a draft pull request from its commits? Uncommitted changes stay local.'
          }
          confirmLabel={confirm === 'push' ? 'Push' : t.t('statusStack.coding.createPr')}
          busyLabel={t.t('common.loading')}
          failedLabel={t.t('common.error')}
          onConfirm={() => {
            ask(null)
            return act(publish)
          }}
        />
      )}
    </div>
  )
}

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
  const staged =
    scope === 'uncommitted' && !!review.changes.files.find(change => change.path === file)?.staged
  const [part, setPart] = useState<'staged' | 'worktree'>('staged')
  const { base } = review.changes
  const source = scope === 'lastTurn' ? 'since' : scope === 'branch' ? 'branch' : staged ? part : 'head'
  const diff = useMemo(
    () =>
      createResource((path: string) =>
        bridge.invoke('git.diff', {
          repo: review.repo,
          file: path,
          scope: source,
          ...(source === 'since' && base ? { ref: base } : {}),
        }),
      ),
    [bridge, review.repo, source, base],
  )
  const result = useStore(diff.state)
  useEffect(() => {
    void diff.load(file)
  }, [diff, file, review])
  return (
    <>
      {staged && (
        <header className="workspace-heading review-parts">
          <button type="button" aria-pressed={part === 'staged'} onClick={() => setPart('staged')}>
            {t.t('statusStack.coding.staged')}
          </button>
          <button type="button" aria-pressed={part === 'worktree'} onClick={() => setPart('worktree')}>
            Unstaged
          </button>
        </header>
      )}
      <div className="workspace-source review-diff">
        {result.status === 'failed' ? (
          <p role="alert">{gitError(result.error)}</p>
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
    </>
  )
}

// One fixed row per file or folder. Include some rows on either side so
// keyboard focus can pass the viewport edge without leaving the list.
const rowHeight = 24
const overscan = 12
const ReviewFiles = ({
  rows,
  selected,
  render,
  children,
}: {
  readonly rows: readonly ReviewRow[]
  readonly selected: string | null
  readonly render: (row: ReviewRow) => ReactNode
  readonly children: ReactNode
}) => {
  const list = useRef<HTMLDivElement>(null)
  const [top, setTop] = useState(0)
  const [visible, setVisible] = useState(30)
  const position = selected ? rows.findIndex(row => row.kind === 'file' && row.change.path === selected) : -1
  useLayoutEffect(() => {
    const element = list.current
    if (!element) return
    const measure = () => setVisible(Math.ceil(element.clientHeight / rowHeight))
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  useLayoutEffect(() => {
    const element = list.current
    if (!element || position < 0) return
    const y = position * rowHeight
    if (y < element.scrollTop) element.scrollTop = y
    else if (y + rowHeight > element.scrollTop + element.clientHeight)
      element.scrollTop = y + rowHeight - element.clientHeight + 8
    setTop(Math.floor(element.scrollTop / rowHeight))
  }, [position, visible])
  const start = Math.max(0, Math.min(top, rows.length - visible) - overscan)
  const end = Math.min(rows.length, start + visible + 2 * overscan)
  return (
    <div
      className="review-files"
      ref={list}
      onScroll={event => setTop(Math.floor(event.currentTarget.scrollTop / rowHeight))}
    >
      {children}
      <div style={{ height: start * rowHeight }} />
      {rows.slice(start, end).map(render)}
      <div style={{ height: (rows.length - end) * rowHeight }} />
    </div>
  )
}

const Changes = ({
  review,
  scope,
  profile,
  tree,
  refresh,
  draft,
  requested,
  clearRequest,
}: {
  readonly requested: string | null
  readonly clearRequest: () => void
  readonly review: Review
  readonly scope: Scope
  readonly profile: string
  readonly tree: boolean
  readonly refresh: () => Promise<void>
  readonly draft: Store<string>
}) => {
  const { bridge, t, workspace } = useServices()
  const { repo, cwd, changes, status, branches } = review
  const message = useStore(draft)
  const [file, setFile] = useState<string | null>(null)
  const [preview, openPreview] = useState<string | null>(null)
  const [folded, setFolded] = useState<ReadonlySet<string>>(() => new Set())
  useEffect(() => {
    if (!requested) return
    const match = reviewFile(repo, cwd, changes.files, requested)
    setFile(match)
    openPreview(null)
    if (match) setFolded(new Set())
    clearRequest()
  }, [repo, cwd, changes.files, requested, clearRequest])
  const rows = useMemo(() => reviewRows(changes.files, tree, folded), [changes.files, tree, folded])
  const [revert, setRevert] = useState<{ path: string; version: string } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const act = async (run: () => Promise<unknown>) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await run()
    } catch (failure) {
      setError(gitError(failure))
    } finally {
      await refresh()
      setBusy(false)
    }
  }
  const { stageVersion, indexVersion } = changes
  const canCommit =
    scope === 'uncommitted' &&
    !busy &&
    !!indexVersion &&
    !!status.staged &&
    !status.conflicted &&
    !!message.trim()
  const commit = (push: boolean) => {
    if (!canCommit) return
    void act(async () => {
      await bridge.invoke('git.commit', {
        repo,
        message: message.trim(),
        push: false,
        stagedOnly: true,
        indexVersion,
      })
      draft.update(text => (text === message ? '' : text))
      // A push can fail after a successful commit. Keep the draft cleared.
      if (push && status.branch) await bridge.invoke('git.push', { repo, branch: status.branch })
    })
  }
  const current = changes.files.find(f => f.path === file)
  if (preview !== null)
    return <FilePreview profile={profile} path={preview} close={() => openPreview(null)} />
  return (
    <>
      <header className="workspace-heading">
        <Codicon name="git-branch" />
        <select
          value={status.branch ?? ''}
          disabled={busy || scope !== 'uncommitted'}
          aria-label={t.t('statusStack.coding.scopeBranch')}
          onChange={event => {
            const branch = event.currentTarget.value
            void act(async () => {
              if (!(await bridge.invoke('git.switch', { repo, branch, edits: workspace.edits.paths() })))
                throw new Error(t.t('statusStack.coding.switchFailed', { branch }))
              const folder = workspace.checkout.state.get().scope
              if (folder) void workspace.checkout.load(folder)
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
            disabled={busy || !stageVersion}
            onClick={() => {
              if (stageVersion)
                void act(() => bridge.invoke('git.stage', { repo, files: null, version: stageVersion }))
            }}
          >
            {t.t('statusStack.coding.stageAll')}
          </button>
        )}
      </header>
      {error && <p role="alert">{error}</p>}
      {scope !== 'uncommitted' && (
        <p className="review-scope-note">
          {t.t('statusStack.coding.readOnlyScope')}
          {changes.base && <code title={changes.base}> {changes.base.slice(0, 8)}</code>}
        </p>
      )}
      {changes.omitted > 0 && (
        <p className="review-scope-note" role="status">
          Showing {changes.files.length} of {changes.files.length + changes.omitted} changed files.
          {scope === 'uncommitted' &&
            ' Use Git to review the remaining files before staging all or committing.'}
        </p>
      )}
      <ReviewFiles
        rows={rows}
        selected={file}
        render={row => {
          const style = { paddingInlineStart: Math.min(row.depth, 6) * 12 }
          if (row.kind === 'folder') {
            const expanded = !folded.has(row.path)
            return (
              <div className="review-folder" style={style} key={row.path}>
                <button
                  type="button"
                  title={row.path}
                  aria-expanded={expanded}
                  onClick={() => {
                    const next = new Set(folded)
                    if (expanded) next.add(row.path)
                    else next.delete(row.path)
                    setFolded(next)
                  }}
                >
                  <Codicon name={expanded ? 'chevron-down' : 'chevron-right'} />
                  <span>{row.name}</span>
                  <b>
                    +<AnimatedInt value={row.added} />
                  </b>
                  <b>
                    −<AnimatedInt value={row.removed} />
                  </b>
                </button>
              </div>
            )
          }
          const { change } = row
          return (
            <ReviewEntry
              key={JSON.stringify([change.path, change.version, change.staged])}
              row={row}
              repo={repo}
              cwd={cwd}
              mutable={scope === 'uncommitted'}
              busy={busy}
              selected={current === change}
              select={show => setFile(show ? change.path : null)}
              preview={openPreview}
              stage={version =>
                void act(() =>
                  bridge.invoke(change.staged ? 'git.unstage' : 'git.stage', {
                    repo,
                    files: [change.path],
                    version,
                  }),
                )
              }
              revert={version => setRevert({ path: change.path, version })}
            />
          )
        }}
      >
        {scope === 'lastTurn' && !changes.base ? (
          <p>
            No starting commit recorded for this folder. Send a message here to start tracking the next turn.
          </p>
        ) : (
          changes.files.length === 0 && <p>{t.t('statusStack.coding.noChanges')}</p>
        )}
      </ReviewFiles>
      {current && (
        <Diff key={current.path + ':' + current.staged} review={review} scope={scope} file={current.path} />
      )}
      {scope === 'uncommitted' && !!changes.files.length && (
        <div className="review-commit">
          <textarea
            aria-label={t.t('statusStack.coding.commit')}
            value={message}
            disabled={busy}
            placeholder={t.t('statusStack.coding.commitPlaceholder', { shortcut: 'Ctrl+Enter' })}
            maxLength={20000}
            rows={2}
            onChange={event => draft.set(event.currentTarget.value)}
            onKeyDown={event => {
              if (
                event.key === 'Enter' &&
                (event.ctrlKey || event.metaKey) &&
                !composing(event.nativeEvent)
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
      {scope === 'uncommitted' && status.branch && !status.detached && (
        <Publish key={status.branch} repo={repo} branch={status.branch} busy={busy} act={act} />
      )}
      {revert !== null && (
        <ConfirmDialog
          open
          onOpenChange={() => setRevert(null)}
          title={t.t('statusStack.coding.revert') + ' · ' + revert.path}
          description={t.t('statusStack.coding.revertConfirm')}
          confirmLabel={t.t('statusStack.coding.revert')}
          busyLabel={t.t('common.loading')}
          failedLabel={t.t('common.error')}
          onConfirm={() =>
            act(() =>
              bridge.invoke('git.revert', {
                repo,
                files: [revert.path],
                version: revert.version,
                edits: workspace.edits.paths(),
              }),
            )
          }
        />
      )}
    </>
  )
}

export const GitReview = ({ cwd }: { readonly cwd: string }) => {
  const { bridge, t, workspace, kv } = useServices()
  const [scope, setScope] = useState<Scope>(() => {
    const value = kv.get(scopeKey)
    return value === 'branch' || value === 'lastTurn' ? value : 'uncommitted'
  })
  const [tree, setTree] = useState(() => kv.get(treeModeKey) !== 'list')
  const switchLabel = t.t(tree ? 'statusStack.coding.viewAsList' : 'statusStack.coding.viewAsTree')
  const tab = useStore(workspace.tabs.active)
  const { profile } = tab
  const { reviewTurns } = workspace
  const draft = reviewTurns.commitMessage(tab, cwd)
  const turn = useStore(reviewTurns.state, turns => turns.get(reviewTurns.keyOf(profile, cwd)))
  const base = scope === 'lastTurn' ? (turn?.base ?? null) : null
  const review = useMemo(
    () => createResource(() => readReview(bridge, cwd, scope, base)),
    [bridge, cwd, scope, base],
  )
  const result = useStore(review.state)
  const refresh = useCallback(() => review.load(cwd), [review, cwd])
  const reload = useCallback(() => void refresh(), [refresh])
  const reveal = useStore(reviewTurns.reveal, value =>
    value?.tab === tab.key && value.cwd === cwd ? value : null,
  )
  const [pending, setPending] = useState<typeof reveal>(null)
  const clearRequest = useCallback(() => setPending(null), [])
  useEffect(() => {
    if (!reveal || reviewTurns.reveal.get() !== reveal) return
    reviewTurns.reveal.set(null)
    // Last turn and Branch are read-only scopes. Following an edit
    // must not switch them to the mutable working tree.
    setPending(reveal)
    reload()
  }, [reveal, reviewTurns, reload])
  useWatch(bridge, cwd, reload)
  // Nested folders may change without a root watch event. Re-read when a
  // turn settles, even if the checkout still points at the same HEAD.
  useEffect(() => {
    if (turn && !turn.running) reload()
  }, [turn, reload])
  useEffect(() => {
    window.addEventListener('focus', reload)
    return () => window.removeEventListener('focus', reload)
  }, [reload])
  return (
    <>
      <header className="workspace-heading review-scopes">
        {(['uncommitted', 'branch', 'lastTurn'] as const).map(option => (
          <button
            type="button"
            key={option}
            aria-pressed={scope === option}
            onClick={() => {
              kv.set(scopeKey, option)
              clearRequest()
              setScope(option)
            }}
          >
            {option === 'branch'
              ? t.t('statusStack.coding.scopeBranch')
              : option === 'lastTurn'
                ? t.t('statusStack.coding.scopeLastTurn')
                : t.t('statusStack.coding.scopeUncommitted')}
          </button>
        ))}
        <span />
        <button
          type="button"
          aria-label={switchLabel}
          title={switchLabel}
          onClick={() => {
            kv.set(treeModeKey, tree ? 'list' : 'tree')
            setTree(!tree)
          }}
        >
          <Codicon name={tree ? 'list-flat' : 'list-tree'} />
        </button>
        <button type="button" aria-label={t.t('common.refresh')} onClick={() => void refresh()}>
          <Codicon name="refresh" />
        </button>
      </header>
      {scope === 'lastTurn' && turn && turn.base === undefined ? (
        <p>{t.t('common.loading')}</p>
      ) : result.status === 'failed' ? (
        <p role="alert">{gitError(result.error)}</p>
      ) : result.value ? (
        <Changes
          review={result.value}
          requested={result.status === 'ready' && pending?.tab === tab.key ? pending.path : null}
          clearRequest={clearRequest}
          scope={scope}
          profile={profile}
          tree={tree}
          refresh={refresh}
          draft={draft}
        />
      ) : (
        <p>{result.status === 'ready' ? t.t('statusStack.coding.notRepo') : t.t('common.loading')}</p>
      )}
    </>
  )
}
