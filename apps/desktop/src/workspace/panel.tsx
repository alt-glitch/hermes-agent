import { lazy, Suspense, useState } from 'react'

import { useServices } from '../app/services'
import { BrowserPanel } from '../browser/dock'
import { DocumentPreview } from '../artifacts/document-preview'
import { useItems, type ChatItemsProps } from '../artifacts/use-outputs'
import type { Selection } from '../artifacts/documents'
import type { ReadStore } from '../core/store'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { Logs } from '../settings/logs'
import { Codicon } from '../ui/icon'
import { ResizePane } from '../panes/layout-controls'
import { useWorkspace } from './use-workspace'
import { openProject } from './project'
import { RemoteFolderPicker } from './remote-picker'
import { leaf } from './state'
import { ScreenPanel, useScreenTools } from './screen-panel'
import './panel.css'

const GitReview = lazy(async () => ({ default: (await import('./review')).GitReview }))
const FileTree = lazy(async () => ({ default: (await import('./file-tree')).FileTree }))
const RemoteFiles = lazy(async () => ({ default: (await import('./remote-files')).RemoteFiles }))
const ChatItems = lazy(async () => ({ default: (await import('../artifacts/chat-items')).ChatItems }))
const noSelection: ReadStore<Selection | 'items' | null> = {
  get: () => null,
  subscribe: () => () => undefined,
}

const ItemsButton = ({
  open,
  toggle,
  ...props
}: ChatItemsProps & { readonly open: boolean; readonly toggle: () => void }) => {
  const { t } = useServices()
  const { count } = useItems(props)
  if (!count && !open) return null
  return (
    <button type="button" className="chat-items-count" aria-pressed={open} onClick={toggle}>
      <Codicon name="library" />
      {t.t('features.chatItems.itemsButton', { count })}
    </button>
  )
}

export const WorkspaceToggle = ({ className }: { readonly className: string }) => {
  const { workspace, t, route } = useServices()
  const { profile, live } = useWorkspace()
  const tab = useStore(workspace.tabs.active)
  const simple = useStore(workspace.layout.simple)
  const current = useStore(route, value => value.kind)
  const owner = current === 'session' ? live : current === 'new-chat' && simple ? tab : null
  const shelf = owner && workspace.artifacts(owner)
  const selection = useStore(shelf?.selection ?? noSelection)
  const side = useStore(workspace.sidebar)
  const screen = useStore(workspace.screen.view, view => view !== null)
  const open = screen || side !== null
  const itemsOpen = side === 'files' && selection === 'items' && !screen
  const toggleItems = () => {
    shelf?.selection.set(itemsOpen ? null : 'items')
    workspace.sidebar.set(itemsOpen ? null : 'files')
  }
  return (
    <>
      {shelf &&
        (simple ? (
          <ItemsButton profile={profile} live={live} shelf={shelf} open={itemsOpen} toggle={toggleItems} />
        ) : (
          <button
            type="button"
            aria-expanded={itemsOpen}
            className={className}
            aria-label={t.t('features.chatItems.tabsLabel')}
            title={t.t('features.chatItems.pane')}
            onClick={toggleItems}
          >
            <Codicon name="library" />
          </button>
        ))}
      <button
        type="button"
        aria-expanded={open}
        data-tour="right-pane-toggle"
        className={className}
        aria-label={t.t(open ? 'titlebar.hideRightSidebar' : 'titlebar.showRightSidebar')}
        onClick={workspace.toggleSidebar}
      >
        <Codicon name="layout-sidebar-right" />
      </button>
    </>
  )
}

/** Gateway file access belongs to an existing chat. A draft can still choose a
 * project on the gateway without creating a session just to show its folder. */
const RemoteDraft = () => {
  const { t } = useServices()
  const { profile, cwd, change } = useWorkspace()
  const [picking, setPicking] = useState(false)
  return (
    <div className="workspace-empty">
      <p title={cwd ?? undefined}>{cwd ? leaf(cwd) || cwd : t.t('rightSidebar.noProjectOpen')}</p>
      <button type="button" onClick={() => setPicking(true)}>
        <Codicon name="folder-opened" />
        {t.t('rightSidebar.remotePickerTitle')}
      </button>
      {picking && (
        <RemoteFolderPicker
          profile={profile}
          session={null}
          cwd={cwd}
          choose={change}
          close={() => setPicking(false)}
        />
      )}
    </div>
  )
}

const Body = () => {
  const services = useServices()
  const { workspace, t } = services
  const { profile, cwd, local, remote, live } = useWorkspace()
  const tab = useStore(workspace.tabs.active)
  const online = useStore(services.backends.attached(profile))
  const terminal =
    t.t('rightSidebar.terminal') +
    (remote
      ? ' · ' +
        (services.backends.terminal?.ssh
          ? 'SSH · ' + services.backends.connection
          : t.t('commandCenter.thisDevice'))
      : '')
  const side = useStore(workspace.sidebar)
  const review = local && side === 'review'
  const simple = useStore(workspace.layout.simple)
  const owner = live ?? (simple && tab.route.kind === 'new-chat' ? tab : null)
  const shelf = owner && !review ? workspace.artifacts(owner) : null
  const selection = useStore(shelf?.selection ?? noSelection)
  const { run } = useCommands()
  const width = useStore(workspace.layout.fileWidth)
  if (side === 'logs')
    return (
      <aside
        className="workspace-panel workspace-logs"
        aria-label={t.t('commandCenter.logs')}
        style={{ width }}
      >
        <ResizePane side="files" />
        <header className="workspace-heading">
          <span>{t.t('commandCenter.logs')}</span>
          <button type="button" aria-label={t.t('common.close')} onClick={() => workspace.sidebar.set(null)}>
            <Codicon name="close" />
          </button>
        </header>
        <Logs />
      </aside>
    )
  return (
    <aside className="workspace-panel" aria-label={t.t('rightSidebar.aria')} style={{ width }}>
      <ResizePane side="files" />
      {shelf && selection === 'items' ? (
        <Suspense fallback={t.t('common.loading')}>
          <ChatItems key={tab.key} profile={profile} live={live} shelf={shelf} />
        </Suspense>
      ) : shelf && selection && selection !== 'items' ? (
        <DocumentPreview key={selection.key} shelf={shelf} selection={selection} />
      ) : (
        <>
          <header className="workspace-heading">
            <span>{t.t(review ? 'statusStack.coding.review' : 'rightSidebar.files')}</span>
            {local && (
              <button
                type="button"
                title={t.t('commandCenter.openBrowser')}
                aria-label={t.t('commandCenter.openBrowser')}
                onClick={() => run('view.showBrowser')}
              >
                <Codicon name="globe" />
              </button>
            )}
            {local && cwd && (
              <button
                type="button"
                title={t.t('sidebar.projects.startWork')}
                aria-label={t.t('sidebar.projects.startWork')}
                onClick={() => run('workspace.newWorktree')}
              >
                <Codicon name="git-branch" />
              </button>
            )}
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
                onClick={() => void openProject(services)}
              >
                <Codicon name="folder-opened" />
              </button>
            )}
            {(local || (remote && services.backends.terminal)) && (
              <button
                type="button"
                title={terminal}
                aria-label={terminal}
                onClick={() => run('view.showTerminal')}
              >
                <Codicon name="terminal" />
              </button>
            )}
            <button
              type="button"
              aria-label={t.t('common.close')}
              onClick={() => workspace.sidebar.set(null)}
            >
              <Codicon name="close" />
            </button>
          </header>
          {remote && !online ? (
            <div className="workspace-empty" role="status">
              {t.t('shell.gatewayMenu.offline')}
            </div>
          ) : remote && tab.route.kind === 'new-chat' ? (
            <RemoteDraft key={tab.key} />
          ) : remote && live && cwd ? (
            <Suspense fallback={t.t('rightSidebar.loadingTree')}>
              <RemoteFiles
                key={profile + '\0' + live.id + '\0' + cwd}
                profile={profile}
                session={live.id}
                cwd={cwd}
              />
            </Suspense>
          ) : !local ? (
            <p>{t.t(remote ? 'rightSidebar.noProjectOpen' : 'fileMenu.revealUnavailable')}</p>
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
              <button type="button" onClick={() => void openProject(services)}>
                <Codicon name="folder-opened" />
                {t.t('rightSidebar.openFolder')}
              </button>
            </div>
          )}
        </>
      )}
    </aside>
  )
}

export const WorkspacePanel = () => {
  const { workspace, route, backends } = useServices()
  const open = useStore(workspace.sidebar)
  const tabs = useStore(workspace.tabs.state)
  const showingPage = useStore(route, value => value.kind === 'page')
  const local = backends.connection === 'local'
  const screen = useStore(workspace.screen.view, view => view !== null)
  useScreenTools()
  const browser = local && !screen && open === 'browser'
  // A hidden guest stays mounted while its chat exists. Assigning a new URL
  // on each tab switch would discard forms and the page's navigation history.
  return (
    <>
      {screen && <ScreenPanel />}
      {!screen && open && !browser && !showingPage && <Body />}
      {local &&
        tabs.groups.flatMap(group =>
          group.tabs.map(tab => {
            const visible = browser && !showingPage && tab === tabs.active.selected
            const deck = workspace.browser.forChat(tab, visible)
            return deck ? <BrowserPanel key={tab.draftId} deck={deck} tab={tab} visible={visible} /> : null
          }),
        )}
    </>
  )
}
