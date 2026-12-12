import { lazy, Suspense } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ResizePane } from '../panes/layout-controls'
import type { ChatTab } from '../panes/tabs'
import { Codicon } from '../ui/icon'
import type { BrowserDeck, BrowserPage } from './tabs'
import { BrowserView } from './page'

const Preview = lazy(async () => ({ default: (await import('../workspace/preview')).FilePreview }))

const Tab = ({
  page,
  deck,
  active,
}: {
  readonly page: BrowserPage
  readonly deck: BrowserDeck
  readonly active: boolean
}) => {
  const { t } = useServices()
  const { title, url } = useStore(page.location)
  return (
    <div className="preview-tab" data-active={active}>
      <button type="button" role="tab" title={url} aria-selected={active} onClick={() => deck.select(page)}>
        {page.label || title || url || t.t('zones.newTab')}
      </button>
      <button
        type="button"
        aria-label={t.t('keybinds.actions.view.closeTab')}
        onClick={() => deck.remove(page)}
      >
        <Codicon name="close" />
      </button>
    </div>
  )
}

export const BrowserPanel = ({
  deck,
  tab,
  visible,
}: {
  readonly deck: BrowserDeck
  readonly tab: ChatTab
  readonly visible: boolean
}) => {
  const { t, workspace } = useServices()
  const { active, pages } = useStore(deck.state)
  const width = useStore(workspace.layout.fileWidth)
  return (
    <aside
      hidden={!visible}
      className={visible ? 'workspace-panel browser-panel' : undefined}
      aria-label={t.t('preview.openInBrowser')}
      style={{ width }}
    >
      <ResizePane side="files" />
      <header className="workspace-heading">
        <button
          type="button"
          title={t.t('rightSidebar.files')}
          aria-label={t.t('rightSidebar.files')}
          onClick={() => workspace.sidebar.set('files')}
        >
          <Codicon name="files" />
        </button>
        <div role="tablist" className="preview-tabs">
          {pages.map(page => (
            <Tab key={page.id} page={page} active={page === active} deck={deck} />
          ))}
        </div>
        <button
          type="button"
          title={t.t('zones.newTab')}
          aria-label={t.t('zones.newTab')}
          onClick={() => deck.add()}
        >
          <Codicon name="add" />
        </button>
        <button
          type="button"
          title={t.t('preview.closePane')}
          aria-label={t.t('preview.closePane')}
          onClick={() => workspace.sidebar.set(null)}
        >
          <Codicon name="close" />
        </button>
      </header>
      {pages.map(page =>
        page.file ? (
          active === page &&
          visible && (
            <Suspense key={page.id}>
              <Preview path={page.file} profile={tab.profile} close={() => deck.remove(page)} />
            </Suspense>
          )
        ) : (
          <BrowserView key={page.id} page={page} visible={visible && active === page} tab={tab} />
        ),
      )}
    </aside>
  )
}
