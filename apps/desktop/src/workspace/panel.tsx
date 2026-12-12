import { lazy, Suspense, useState } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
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

const MIN_WIDTH = 220
const MAX_WIDTH = 800
const bounded = (width: number) => Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, width))
const WIDTH_KEY = 'hermes.desktop.workspace.width'

const Body = () => {
  const services = useServices()
  const { workspace, t, kv } = services
  const { profile, cwd, local } = useWorkspace()
  const review = useStore(workspace.sidebar) === 'review'
  const { newChat, run } = useCommands()
  const [width, setWidth] = useState(() => bounded(Number(kv.get(WIDTH_KEY)) || 320))
  const resize = (next: number) => {
    const pixels = bounded(next)
    setWidth(pixels)
    kv.set(WIDTH_KEY, String(pixels))
  }
  return (
    <aside className="workspace-panel" aria-label={t.t('rightSidebar.aria')} style={{ width }}>
      <div
        role="separator"
        aria-orientation="vertical"
        tabIndex={0}
        className="workspace-resize"
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        aria-valuenow={width}
        onKeyDown={event => {
          if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
            event.preventDefault()
            resize(width + (event.key === 'ArrowLeft' ? 16 : -16))
          }
        }}
        onPointerDown={event => event.currentTarget.setPointerCapture(event.pointerId)}
        onPointerMove={event => {
          if (event.currentTarget.hasPointerCapture(event.pointerId))
            resize((event.currentTarget.parentElement?.getBoundingClientRect().right ?? 0) - event.clientX)
        }}
      />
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
