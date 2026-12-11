/**
 * Session import: pick a Claude Code or Codex conversation found on the backend's machine, read
 * it, and continue it in Hermes. The wire has no verbs to list, preview or import foreign sessions
 * yet (waiting on rpc), so the page shows main's empty list; Refresh, which would list again, is
 * drawn disabled. The source filter is the page's own state.
 */

import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { OverlayFrame } from '../overlay/frame'
import { EmptyState, PanelEmpty } from '../overlay/panel'
import { Codicon } from '../ui/icon'
import './session-import.css'

type Source = 'all' | 'claude' | 'codex'

const SOURCES: readonly { readonly id: Source; readonly label: string | null }[] = [
  { id: 'all', label: null },
  { id: 'claude', label: 'Claude Code' },
  { id: 'codex', label: 'Codex' },
]

export const SessionImportPage = () => {
  const { t, look, backends } = useServices()
  const portal = useStore(look, value => value.shell === 'portal')
  const [source, setSource] = useState<Source>('all')
  return (
    <OverlayFrame
      actions={
        <button aria-label={t.t('common.refresh')} className="overlay-tool" disabled type="button">
          <Codicon name="refresh" />
        </button>
      }
      closeLabel={t.t('common.close')}
      surface="elevated"
    >
      <section aria-label={t.t('sessionImport.title')} className="session-import">
        <header className="session-import-header">
          <h1>{t.t('sessionImport.title')}</h1>
          <p>{t.t('sessionImport.subtitle')}</p>
          <div className="session-import-facts">
            <span>
              <Codicon name="device-desktop" />
              {t.t('sessionImport.readingFrom')} {t.t('sessionImport.connectedComputer')}
            </span>
            <span>
              <Codicon name="account" />
              {t.t('sessionImport.destination')} {backends.home()}
            </span>
          </div>
        </header>
        <div className="session-import-body">
          <aside className="session-import-sources">
            <div className="session-import-filter">
              <div className="segmented">
                {SOURCES.map(option => (
                  <button
                    aria-pressed={source === option.id}
                    key={option.id}
                    onClick={() => setSource(option.id)}
                    type="button"
                  >
                    {option.label ?? t.t('sessionImport.all')}
                  </button>
                ))}
              </div>
            </div>
            <div className="session-import-list">
              <div className="session-import-empty">
                <EmptyState description={t.t('sessionImport.emptyHelp')} title={t.t('sessionImport.empty')} />
              </div>
            </div>
          </aside>
          <main className="session-import-preview">
            {portal ? (
              <div className="panel-empty-card">
                <EmptyState
                  description={t.t('sessionImport.chooseHelp')}
                  title={t.t('sessionImport.choose')}
                />
              </div>
            ) : (
              <PanelEmpty
                description={t.t('sessionImport.chooseHelp')}
                icon="comment-discussion"
                title={t.t('sessionImport.choose')}
              />
            )}
          </main>
        </div>
      </section>
    </OverlayFrame>
  )
}
