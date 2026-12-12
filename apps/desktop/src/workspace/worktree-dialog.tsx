/** Run git only for the local chat which opened the dialog. Branch lists
 * belong to one folder, and a late reply cannot change another project's base. */
import type { Branch } from '@hermes/desktop-ipc'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { DialogFrame } from '../menus/dialogs'
import { gitError } from './git-error'
import { Codicon } from '../ui/icon'
import { leaf } from './state'
import { useWorkspace } from './use-workspace'
import './worktree-dialog.css'

export const WorktreeDialog = () => {
  const { workspace, bridge, t } = useServices()
  const { local, profile, cwd } = useWorkspace()
  const tab = useStore(workspace.tabs.active)
  const [origin] = useState(tab)
  const [folder, setFolder] = useState(cwd)
  const [name, setName] = useState('')
  const [base, setBase] = useState<string | null>(null)
  const [convert, setConvert] = useState(false)
  const [query, setQuery] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const projects = useStore(workspace.projectsFor(profile).state)
  const folders = new Map<string, string>()
  for (const project of projects.value?.projects ?? NONE) {
    for (const item of project.folders) {
      folders.set(item.path, item.is_primary ? project.name : (item.label ?? leaf(item.path)))
    }
  }
  for (const path of [cwd, folder]) if (path && !folders.has(path)) folders.set(path, leaf(path))
  const path = folder ?? folders.keys().next().value
  const repos = useMemo(
    () =>
      createResource(async (directory: string) => {
        const root = await bridge.invoke('fs.gitRoot', { path: directory })
        const branches = root ? await bridge.invoke('git.branches', { repo: root }) : NONE
        return { repo: root ?? directory, init: !root, branches }
      }),
    [bridge],
  )
  const loaded = useStore(repos.state)
  const repo = loaded.scope === path && loaded.status === 'ready' ? loaded.value : null
  const branches = repo?.branches ?? NONE
  const branch = name.trim()
  const existing = branches.find(item => item.name === branch)
  const parent = base ?? branches.find(item => item.isDefault)?.name ?? ''
  const options = branches.filter(item => item.name.toLowerCase().includes(query.trim().toLowerCase()))
  const disabled =
    pending || !repo || !branch || !!existing || (!!parent && !branches.some(item => item.name === parent))

  useEffect(() => {
    if (!local || origin !== tab) workspace.worktreeOpen.set(false)
  }, [local, origin, tab, workspace])
  useEffect(() => {
    if (local) void workspace.projectsFor(profile).reload()
  }, [local, profile, workspace])
  useEffect(() => {
    if (local && path) void repos.load(path)
  }, [path, repos, local])
  useEffect(() => {
    const id = requestAnimationFrame(() => input.current?.focus())
    return () => cancelAnimationFrame(id)
  }, [convert, path])
  if (!local || origin !== tab) return null
  const close = () => workspace.worktreeOpen.set(false)
  const change = (next: string) => {
    setError('')
    setQuery('')
    setFolder(next)
    setBase(null)
  }
  const pick = async () => {
    setPending(true)
    try {
      const [choice] = await bridge.invoke('dialog.open', {
        mode: 'directory',
        multiple: false,
        title: t.t('commandCenter.openFolder'),
      })
      if (choice) change(choice.path)
    } catch (reason) {
      setError(String(reason))
    } finally {
      setPending(false)
    }
  }
  const submit = async (chosen?: Branch) => {
    if (pending || !repo || (!chosen && disabled) || workspace.tabs.active.get() !== origin) return
    setPending(true)
    setError('')
    try {
      const next =
        chosen?.worktreePath ??
        (
          await bridge.invoke(
            'git.worktreeAdd',
            chosen
              ? { repo: repo.repo, existingBranch: chosen.name, edits: workspace.edits.paths() }
              : { repo: repo.repo, branch, name: branch.slice(0, 100), ...(parent && { base: parent }) },
          )
        ).path
      if (workspace.tabs.active.get() !== origin) return
      close()
      workspace.tabs.startIn(profile, next)
    } catch (reason) {
      setError(gitError(reason))
      setPending(false)
    }
  }
  const action = (item: Branch) => {
    if (item.worktreePath) return t.t('sidebar.projects.branchOpenExisting')
    if (item.isDefault) return t.t('sidebar.projects.branchSwitchHome')
    return t.t(item.remote ? 'sidebar.projects.branchTrackRemote' : 'sidebar.projects.branchCreateWorktree')
  }
  const choice = (item: Branch) => (
    <button
      className="worktree-option"
      key={item.name}
      type="button"
      title={item.worktreePath ?? item.name}
      disabled={pending}
      onClick={() => void submit(item)}
    >
      <Codicon name="git-branch" />
      <span>{item.name}</span>
      <small>{action(item)}</small>
    </button>
  )
  return (
    <DialogFrame
      open
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
      title={t.t(convert ? 'sidebar.projects.convertBranchTitle' : 'sidebar.projects.newWorktreeTitle')}
      description={t.t(convert ? 'sidebar.projects.convertBranchDesc' : 'sidebar.projects.newWorktreeDesc')}
    >
      <form
        className="worktree-form"
        onSubmit={event => {
          event.preventDefault()
          if (!convert) void submit()
          else if (options[0]) void submit(options[0])
        }}
      >
        <label className="worktree-project">
          {t.t('sidebar.projects.worktreeProjectLabel')}
          <select
            className="app-dialog-input"
            disabled={pending || !path}
            value={path ?? ''}
            title={path}
            onChange={event => change(event.currentTarget.value)}
          >
            {!path && <option value="">{t.t('sidebar.projects.worktreeProjectNone')}</option>}
            {[...folders].map(([key, label]) => (
              <option key={key} value={key}>
                {label} — {key}
              </option>
            ))}
          </select>
          <button
            className="app-dialog-button"
            aria-label={t.t('rightSidebar.openFolder')}
            title={t.t('rightSidebar.openFolder')}
            type="button"
            disabled={pending}
            onClick={() => void pick()}
          >
            <Codicon name="folder-opened" />
          </button>
        </label>
        {path && <small className="worktree-path">{repo?.repo ?? path}</small>}
        {loaded.status === 'failed' && loaded.scope === path ? (
          <div role="alert" className="app-dialog-error">
            {gitError(loaded.error)}
            <button className="app-dialog-button" type="button" onClick={() => void repos.load(loaded.scope)}>
              {t.t('common.refresh')}
            </button>
          </div>
        ) : (
          path && !repo && <small>{t.t('sidebar.projects.branchesLoading')}</small>
        )}
        {convert ? (
          <>
            <input
              className="app-dialog-input"
              ref={input}
              type="search"
              aria-label={t.t('sidebar.projects.convertBranchPlaceholder')}
              placeholder={t.t('sidebar.projects.convertBranchPlaceholder')}
              disabled={pending}
              value={query}
              onChange={event => setQuery(event.currentTarget.value)}
            />
            <div className="worktree-branches">
              {options.map(choice)}
              {repo && !options.length && <small>{t.t('sidebar.projects.noBranches')}</small>}
            </div>
          </>
        ) : (
          <>
            <input
              ref={input}
              className="app-dialog-input"
              name="branch"
              aria-label={t.t('githubPrLink.branch')}
              disabled={pending}
              maxLength={255}
              placeholder={t.t('sidebar.projects.branchPlaceholder')}
              value={name}
              onChange={event => {
                setName(event.currentTarget.value)
                setError('')
              }}
            />
            {existing ? (
              choice(existing)
            ) : repo?.init ? (
              <small>Git will initialize this folder with an empty commit.</small>
            ) : (
              branches.length > 0 && (
                <label className="worktree-base">
                  <Codicon name="git-branch" />
                  <input
                    className="app-dialog-input"
                    list="worktree-bases"
                    name="base"
                    aria-label={t.t('sidebar.projects.baseBranchPlaceholder')}
                    disabled={pending}
                    value={parent}
                    placeholder="HEAD"
                    onChange={event => setBase(event.currentTarget.value)}
                  />
                  <datalist id="worktree-bases">
                    {branches.map(item => (
                      <option key={item.name} value={item.name} />
                    ))}
                  </datalist>
                  <small>{t.t('sidebar.projects.branchOff', { branch: parent || 'HEAD' })}</small>
                </label>
              )
            )}
          </>
        )}
        {error && (
          <p className="app-dialog-error" role="alert">
            {t.t('sidebar.projects.startWorkFailed')} — {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button
            type="button"
            className="app-dialog-button"
            disabled={pending}
            onClick={() => {
              setConvert(!convert)
              setQuery('')
              setError('')
            }}
          >
            {t.t(convert ? 'commandCenter.back' : 'sidebar.projects.convertBranchInstead')}
          </button>
          <button type="button" className="app-dialog-button" disabled={pending} onClick={close}>
            {t.t('common.cancel')}
          </button>
          {!convert && (
            <button className="app-dialog-button" type="submit" data-variant="primary" disabled={disabled}>
              {t.t('sidebar.projects.startWork')}
            </button>
          )}
        </div>
      </form>
    </DialogFrame>
  )
}
