import { DropdownMenu } from 'radix-ui'
import { useEffect, useState } from 'react'
import { RemoteFolderPicker } from './remote-picker'
import { RemoveWorktree, type Removal } from './remove-worktree'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { Codicon } from '../ui/icon'
import { leaf, projectAt } from './state'
import { useWorkspace } from './use-workspace'
import '../menus/menu.css'
import './folder-menu.css'

export const FolderMenu = ({ className }: { readonly className: string }) => {
  const { workspace } = useServices()
  const tab = useStore(workspace.tabs.active)
  return <FolderOptions className={className} key={tab.key} />
}

const FolderOptions = ({ className }: { readonly className: string }) => {
  const { workspace, t, bridge } = useServices()
  const [picking, setPicking] = useState(false)
  const [removal, setRemoval] = useState<Removal | null>(null)
  const { profile, local, remote, busy, cwd, change, home, live } = useWorkspace()
  const connected = local || remote
  const list = workspace.projectsFor(profile)
  const projects = useStore(list.state)
  const checkout = useStore(workspace.checkout.state)
  const repo = local && cwd && checkout.scope === cwd ? checkout.value : null
  const removable = repo?.trees.filter(tree => tree.identity && tree !== repo.here) ?? NONE
  const root = repo?.trees.find(tree => tree.isMain)
  const branch = repo?.here ? (repo.here.branch ?? t.t('statusStack.coding.detached')) : null
  const available = projects.value?.projects ?? NONE
  const current = cwd ? projectAt(available, cwd) : null
  const label = cwd ? (current?.name ?? leaf(cwd)) : t.t('sidebar.projects.home')
  useEffect(() => {
    if (connected && cwd) list.ensure()
  }, [connected, cwd, list])
  useEffect(() => {
    if (!local || !cwd) return
    const refresh = () => void workspace.checkout.load(cwd)
    if (!busy || workspace.checkout.state.get().scope !== cwd) refresh()
    window.addEventListener('focus', refresh)
    return () => window.removeEventListener('focus', refresh)
  }, [workspace, cwd, local, busy])
  return (
    <DropdownMenu.Root
      key={profile}
      onOpenChange={open => {
        if (open && connected) {
          void list.reload()
          if (local && cwd) void workspace.checkout.load(cwd)
        }
      }}
    >
      <DropdownMenu.Trigger
        className={className}
        aria-label={t.t('shell.statusbar.toggleWorkspace')}
        title={cwd ?? label}
        type="button"
      >
        <Codicon name={cwd ? 'folder' : 'home'} />
        <span className="folder-label">{label}</span>
        {branch && (
          <>
            <Codicon name="git-branch" />
            <span className="folder-label" data-branch={branch}>
              {branch}
            </span>
          </>
        )}
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="start"
          className="menu menu-panel"
          collisionPadding={8}
          side="top"
          sideOffset={6}
        >
          <DropdownMenu.Item className="menu-item" disabled={busy} onSelect={home}>
            <Codicon className="menu-icon" name="home" />
            {t.t('sidebar.projects.home')}
            {!cwd && <Codicon name="check" />}
          </DropdownMenu.Item>
          {connected && projects.status === 'failed' && (
            <DropdownMenu.Item
              className="menu-item"
              onSelect={event => {
                event.preventDefault()
                void list.reload()
              }}
            >
              <Codicon className="menu-icon" name="refresh" />
              {t.t('common.retry')}
            </DropdownMenu.Item>
          )}
          {connected && projects.status === 'loading' && (
            <DropdownMenu.Label className="menu-heading">{t.t('common.loading')}</DropdownMenu.Label>
          )}
          {connected && projects.status === 'ready' && available.length > 0 && (
            <DropdownMenu.Group className="folder-choices">
              {available.flatMap(project =>
                project.folders.map(folder => (
                  <DropdownMenu.Item
                    className="menu-item"
                    key={project.id + '/' + folder.path}
                    title={folder.path}
                    disabled={busy}
                    onSelect={() => void change(folder)}
                  >
                    <Codicon className="menu-icon" name="folder-opened" />
                    <span>
                      {folder.is_primary
                        ? project.name
                        : project.name + ' · ' + (folder.label ?? leaf(folder.path))}
                    </span>
                    {cwd === folder.path && <Codicon name="check" />}
                  </DropdownMenu.Item>
                )),
              )}
            </DropdownMenu.Group>
          )}
          {repo && repo.trees.length > 0 && (
            <>
              <DropdownMenu.Separator className="menu-separator" />
              <DropdownMenu.Label className="menu-heading">
                {t.t('commandCenter.branches')}
              </DropdownMenu.Label>
              <DropdownMenu.Group className="folder-choices">
                {repo.trees.map(tree => (
                  <DropdownMenu.Item
                    className="menu-item"
                    key={tree.path}
                    title={tree.path}
                    onSelect={() => workspace.tabs.startIn(profile, tree.path)}
                  >
                    <Codicon className="menu-icon" name="git-branch" />
                    <span>
                      {t.t('commandCenter.startInBranch', { branch: tree.branch ?? leaf(tree.path) })}
                    </span>
                    {repo.here === tree && <Codicon name="check" />}
                  </DropdownMenu.Item>
                ))}
              </DropdownMenu.Group>
            </>
          )}
          <DropdownMenu.Separator className="menu-separator" />
          {local && (
            <DropdownMenu.Item className="menu-item" onSelect={() => workspace.worktreeOpen.set(true)}>
              <Codicon className="menu-icon" name="git-branch" />
              {t.t('sidebar.projects.startWork')}
            </DropdownMenu.Item>
          )}
          {local && cwd && root && removable.length > 0 && checkout.status === 'ready' && (
            <DropdownMenu.Item
              className="menu-item"
              onSelect={() => setRemoval({ cwd, repo: root.path, choices: removable })}
            >
              <Codicon className="menu-icon" name="trash" />
              {t.t('sidebar.projects.removeWorktree')}…
            </DropdownMenu.Item>
          )}
          {local && (
            <DropdownMenu.Item className="menu-item" disabled={busy} onSelect={() => void change()}>
              {t.t('rightSidebar.changeCwdTitle')}
            </DropdownMenu.Item>
          )}
          {remote && (
            <DropdownMenu.Item className="menu-item" disabled={busy} onSelect={() => setPicking(true)}>
              <Codicon className="menu-icon" name="folder-opened" />
              {t.t('rightSidebar.remotePickerTitle')}
            </DropdownMenu.Item>
          )}
          {cwd && (
            <DropdownMenu.Item
              className="menu-item"
              onSelect={() => bridge.send('clipboard.writeText', { text: cwd })}
            >
              {t.t('fileMenu.copyPath')}
            </DropdownMenu.Item>
          )}
          {cwd && (local || (remote && live)) && (
            <DropdownMenu.Item className="menu-item" onSelect={() => workspace.sidebar.set('files')}>
              {t.t('fileMenu.revealInSidebar')}
            </DropdownMenu.Item>
          )}
          {cwd && local && (
            <DropdownMenu.Item
              className="menu-item"
              onSelect={() => bridge.send('shell.reveal', { path: cwd })}
            >
              {t.t('fileMenu.revealFileManager')}
            </DropdownMenu.Item>
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
      {removal && local && removal.cwd === cwd && (
        <RemoveWorktree selection={removal} close={() => setRemoval(null)} />
      )}
      {picking && remote && !busy && (
        <RemoteFolderPicker
          profile={profile}
          session={live?.id ?? null}
          cwd={cwd}
          close={() => setPicking(false)}
          choose={change}
        />
      )}
    </DropdownMenu.Root>
  )
}
