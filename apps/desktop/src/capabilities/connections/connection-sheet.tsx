/**
 * A hosted app's drawer on the Connections page (main `connectors/redesign/connection-sheet.tsx`): the 640px
 * sheet from the right edge, its header (close, the app's mark, name, CONNECTED, the app's line) and the cards
 * below it, the accounts first and the tool permissions after them. While it is open it publishes itself on
 * <html> (`data-connection-sheet`) so the window band's fixed clusters stand down (connections-sheet.css).
 *
 * The accounts and tools are this page's own (HostedAccounts, HostedTools), bound to the directory snapshot
 * that listed the app. main's header menu (disconnect, refresh tools) and its local-server mode are not
 * built here: a local server still opens its own dialog.
 */

import type { ConnectorInfo, WireClient } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { Sheet, SheetCloseButton, SheetContent, SheetTitle } from '../../ui/sheet'
import { StatusLabel } from '../../ui/status-label'
import type { Hosted } from '../hosted-apps'
import { HostedAccounts } from '../hosted-accounts'
import { HostedTools } from '../hosted-tools'
import type { AppCard } from './cards'
import { AppMark } from './connections-directory'

const CARD = 'conn-card'
const CARD_BODY = 'mt-1 text-[length:var(--portal-type-ui-size)] text-(--portal-text-tertiary)'
const CARD_TITLE =
  'conn-sheet-section-title text-[length:var(--portal-type-section-size)] font-medium text-(--portal-text-primary)'

type Snapshot = NonNullable<Hosted['value']>

/** main's useRootAttribute: the attribute is on <html> exactly while the drawer is mounted. */
const useRootFlag = (name: string) => {
  useEffect(() => {
    document.documentElement.setAttribute(name, '')
    return () => document.documentElement.removeAttribute(name)
  }, [name])
}

export const ConnectionSheet = ({
  profile,
  card,
  app,
  directory,
  snapshot,
  onClose,
}: {
  readonly profile: string
  readonly card: AppCard
  readonly app: ConnectorInfo
  readonly directory: Hosted
  readonly snapshot: Snapshot
  readonly onClose: () => void
}) => {
  const { t } = useServices()
  const [showTools, setShowTools] = useState(false)
  useRootFlag('data-connection-sheet')
  const write = (operation: (client: WireClient) => Promise<unknown>) =>
    directory.write(client => {
      if (client !== snapshot.client) throw new Error(t.t('connectorsPage.page.writeFailed'))
      return operation(client)
    })
  const accounts = snapshot.accounts.filter(item => item.connector === app.slug)
  const live = accounts.filter(item => !item.retired)
  return (
    <Sheet open onOpenChange={next => !next && onClose()}>
      <SheetContent
        aria-describedby={undefined}
        aria-label={app.name}
        className="conn-sheet gap-0 p-0 outline-none sm:max-w-none"
        data-page-surface=""
        data-slot="connection-sheet"
      >
        <header className="conn-sheet-header shrink-0 px-6 pt-4 pb-5">
          <div className="flex items-center justify-between">
            <SheetCloseButton
              aria-label={t.t('features.connections.sheet.close')}
              className="conn-sheet-close size-[1.875rem]"
              onClick={onClose}
            />
          </div>
          <div className="mt-2 flex items-center gap-4">
            <span className="conn-sheet-logo">
              <AppMark card={card} />
            </span>
            <div className="conn-sheet-heading">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <SheetTitle asChild>
                  <h2
                    className="conn-sheet-title [font-family:var(--portal-font-display)] leading-none [font-weight:var(--portal-weight-display)] tracking-[var(--portal-tracking-display)] text-(--portal-text-primary)"
                    title={app.name}
                  >
                    {app.name}
                  </h2>
                </SheetTitle>
                {app.connected && (
                  <StatusLabel tone="ok">{t.t('features.connections.sheet.connected')}</StatusLabel>
                )}
              </div>
              {app.description && <p className="conn-sheet-subtitle">{app.description}</p>}
            </div>
          </div>
        </header>
        <div className="conn-sheet-body min-h-0 flex-1 overflow-y-auto px-6 pb-6" data-sheet-scroll="">
          {directory.error && (
            <p role="alert" className="cap-error">
              {directory.error}
            </p>
          )}
          <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
            <section className={cn(CARD, live.length ? 'conn-card-accounts' : 'conn-card-signin grid gap-3')}>
              {live.length ? (
                <h3 className={CARD_TITLE}>
                  {t.t(
                    live.length === 1
                      ? 'features.connections.sheet.account'
                      : 'features.connections.sheet.accounts',
                  )}
                </h3>
              ) : (
                // main's SignInCard: an app with no account yet is signed in from here.
                <div>
                  <h3 className={CARD_TITLE}>
                    {t.t('features.connections.sheet.signInWith', { app: app.name })}
                  </h3>
                  <p className={CARD_BODY}>
                    {t.t('features.connections.sheet.signInBody', { app: app.name })}
                  </p>
                </div>
              )}
              <HostedAccounts
                app={app}
                client={snapshot.client}
                disabled={directory.disabled}
                refresh={directory.refresh}
                rows={accounts}
                setup={snapshot.access === 'setup'}
                write={write}
              />
            </section>
            {snapshot.access === 'ready' && (
              <section className={cn(CARD, 'conn-card-tools')}>
                <div className="flex items-center gap-2">
                  <h3 className={CARD_TITLE}>{t.t('features.connections.sheet.toolPermissions')}</h3>
                  {!showTools && (
                    <Button
                      className="conn-section-link ms-auto"
                      data-view-tools
                      onClick={() => setShowTools(true)}
                      size="inline"
                      variant="textStrong"
                    >
                      {t.t('features.connections.sheet.reviewTools')}
                    </Button>
                  )}
                </div>
                {showTools && (
                  <HostedTools
                    app={app}
                    client={snapshot.client}
                    profile={profile}
                    refresh={directory.refresh}
                  />
                )}
              </section>
            )}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  )
}
