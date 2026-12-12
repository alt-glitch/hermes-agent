import { lazy, Suspense } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { ResizePane } from '../panes/layout-controls'
import { useWorkspace } from './use-workspace'
import { openProject } from './project'
import './panel.css'

const GitReview = lazy(async () => ({ default: (await import('./review')).GitReview }))
const FileTree = lazy(async () => ({ default: (await import('./file-tree')).FileTree }))

export const WorkspaceToggle = ({ className }: { readonly className: string }) => {
  const { workspace, t } = useServices()
  const open = useStore(workspace.sidebar) !== null
  return (
    <button
      type="button"
      aria-expanded={open}
      className={className}
      aria-label={t.t(open ? 'titlebar.hideRightSidebar' : 'titlebar.showRightSidebar')}
      onClick={() => workspace.sidebar.set(open ? null : 'files')}
    >
      <Codicon name="layout-sidebar-right" />
    </button>
  )
}

const Body = () => {
  const services = useServices()
  const { workspace, t } = services
  const { profile, cwd, local } = useWorkspace()
  const review = useStore(workspace.sidebar) === 'review'
  const { newChat, run } = useCommands()
  const width = useStore(workspace.layout.fileWidth)
  return (
    <aside className="workspace-panel" aria-label={t.t('rightSidebar.aria')} style={{ width }}>
      <ResizePane side="files" />
      <header className="workspace-heading">
        <span>{t.t(review ? 'statusStack.coding.review' : 'rightSidebar.files')}</span>
        {local && cwd && (
          <button
            type="button"
            title={t.t(review ? 'rightSidebar.files' : 'statusStack.coding.review')}
            aria-label={t.t(review ? 'rightSidebar.files' : 'statusStack.coding.review')}
            onClick={() => workspace.sidebar.set(review ? 'files' : 'review')}
          >
            <Codicon name={review ? 'files' : 'source-control'} />
          </button>
        )}
        {local && (
          <button
            type="button"
            title={t.t('commandCenter.openFolder')}
            aria-label={t.t('commandCenter.openFolder')}
            onClick={() => void openProject(services, newChat)}
          >
            <Codicon name="folder-opened" />
          </button>
        )}
        {local && (
          <button
            type="button"
            title={t.t('rightSidebar.terminal')}
            aria-label={t.t('rightSidebar.terminal')}
            onClick={() => run('view.showTerminal')}
          >
            <Codicon name="terminal" />
          </button>
        )}
        <button type="button" aria-label={t.t('common.close')} onClick={() => workspace.sidebar.set(null)}>
          <Codicon name="close" />
        </button>
      </header>
      {!local ? (
        <p>{t.t('fileMenu.revealUnavailable')}</p>
      ) : cwd ? (
        <Suspense fallback={t.t('rightSidebar.loadingTree')}>
          {review ? (
            <GitReview key={profile + '\0' + cwd} cwd={cwd} />
          ) : (
            <FileTree key={profile + '\0' + cwd} cwd={cwd} profile={profile} />
          )}
        </Suspense>
      ) : (
        <div className="workspace-empty">
          <span>{t.t('rightSidebar.noProjectOpen')}</span>
          <button type="button" onClick={() => void openProject(services, newChat)}>
            <Codicon name="folder-opened" />
            {t.t('rightSidebar.openFolder')}
          </button>
        </div>
      )}
    </aside>
  )
}

export const WorkspacePanel = () => {
  const { workspace, route } = useServices()
  const open = useStore(workspace.sidebar)
  const showingPage = useStore(route, value => value.kind === 'page')
  return open && !showingPage ? <Body /> : null
}
