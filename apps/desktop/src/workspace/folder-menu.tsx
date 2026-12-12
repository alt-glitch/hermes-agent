import { DropdownMenu } from 'radix-ui'
import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { Codicon } from '../ui/icon'
import { leaf, projectAt } from './state'
import { useWorkspace } from './use-workspace'
import '../menus/menu.css'

export const FolderMenu = ({ className }: { readonly className: string }) => {
  const { workspace, t, bridge } = useServices()
  const { profile, local, busy, cwd, change, home } = useWorkspace()
  const projects = useStore(workspace.projects.state)
  const available = projects.scope === profile ? (projects.value?.projects ?? NONE) : NONE
  const current = cwd ? projectAt(available, cwd) : null
  const label = cwd ? (current?.name ?? leaf(cwd)) : t.t('sidebar.projects.home')
  useEffect(() => {
    if (local && cwd && workspace.projects.state.get().scope !== profile)
      void workspace.projects.load(profile)
  }, [local, cwd, profile, workspace])
  return (
    <DropdownMenu.Root
      key={profile}
      onOpenChange={open => {
        if (open && local) void workspace.projects.load(profile)
      }}
    >
      <DropdownMenu.Trigger
        className={className}
        aria-label={t.t('shell.statusbar.toggleWorkspace')}
        title={cwd ?? label}
        type="button"
      >
        <Codicon name={cwd ? 'folder' : 'home'} />
        <span>{label}</span>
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
          {local &&
            available
              .filter(p => p.primary_path)
              .slice(0, 8)
              .map(project => (
                <DropdownMenu.Item
                  className="menu-item"
                  key={project.id}
                  title={project.primary_path ?? ''}
                  disabled={busy}
                  onSelect={() => {
                    if (project.primary_path) void change(project.primary_path)
                  }}
                >
                  <Codicon className="menu-icon" name="folder-opened" />
                  {project.name}
                  {current?.id === project.id && <Codicon name="check" />}
                </DropdownMenu.Item>
              ))}
          <DropdownMenu.Separator className="menu-separator" />
          {local && (
            <DropdownMenu.Item className="menu-item" disabled={busy} onSelect={() => void change()}>
              {t.t('rightSidebar.changeCwdTitle')}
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
          {cwd && local && (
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
    </DropdownMenu.Root>
  )
}
