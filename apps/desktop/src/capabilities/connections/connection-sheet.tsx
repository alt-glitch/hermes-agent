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
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '../../ui/dropdown-menu'
import { Codicon } from '../../ui/icon'
import { Sheet, SheetCloseButton, SheetContent, SheetTitle } from '../../ui/sheet'
import { StatusLabel } from '../../ui/status-label'
import { Switch } from '../../ui/switch'
import type { Hosted } from '../hosted-apps'
import { HostedAccounts } from '../hosted-accounts'
import { HostedTools, useConnectorPolicy } from '../hosted-tools'
import type { AppCard } from './cards'
import { AppMark } from './connections-directory'
import { facetChange, facetSummary } from './tool-facets'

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
  useRootFlag('data-connection-sheet')
  const write = (operation: (client: WireClient) => Promise<unknown>) =>
    directory.write(client => {
      if (client !== snapshot.client) throw new Error(t.t('connectorsPage.page.writeFailed'))
      return operation(client)
    })
  const accounts = snapshot.accounts.filter(item => item.connector === app.slug)
  const live = accounts.filter(item => !item.retired)
  // A connected app whose account list could not be read is still connected: its card says Accounts, and the
  // directory's notice says why the rows are missing (main never offers a first sign-in to a connected app).
  const signedIn = app.connected || live.length > 0
  const [disconnecting, setDisconnecting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [tools, reloadTools] = useState(0)
  // main's app-level disconnect: every account of the app, one after another; the first failure stops it.
  const removeFrom = async (index: number): Promise<boolean> => {
    const before = live[index]
    if (!before) return true
    if (!(await write(client => client.call('connectors.accounts.remove', { before })))) return false
    return removeFrom(index + 1)
  }
  const disconnect = async () => {
    setBusy(true)
    try {
      if (await removeFrom(0)) onClose()
    } finally {
      setBusy(false)
      setDisconnecting(false)
    }
  }
  const menu = app.connected && (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          aria-label={t.t('features.connections.card.menu')}
          className="conn-sheet-menu"
          size="icon-xs"
          variant="ghost"
        >
          <Codicon name="ellipsis" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="z-(--z-modal-popover)">
        {snapshot.access === 'ready' && (
          <DropdownMenuItem
            onSelect={() => {
              reloadTools(value => value + 1)
              void directory.refresh()
            }}
          >
            {t.t('features.connections.card.refreshTools')}
          </DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          className="text-(--portal-text-danger) focus:text-(--portal-text-danger)"
          disabled={busy || live.length === 0}
          onSelect={() => setDisconnecting(true)}
        >
          {t.t('features.connections.card.disconnect')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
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
            {menu}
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
          {snapshot.notice && (
            <p
              className="mb-3 text-[length:var(--portal-type-ui-size)] text-(--portal-text-tertiary)"
              role="status"
            >
              {snapshot.notice}
            </p>
          )}
          <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
            <section className={cn(CARD, signedIn ? 'conn-card-accounts' : 'conn-card-signin grid gap-3')}>
              {signedIn ? (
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
              <ToolCards
                app={app}
                client={snapshot.client}
                connected={app.connected}
                key={tools}
                profile={profile}
                refresh={directory.refresh}
              />
            )}
          </div>
        </div>
        {disconnecting && (
          // main's DisconnectModal: a confirmation layer inside the drawer, its scrim cancelling.
          <div className="conn-sheet-modal-layer absolute inset-0 z-10 flex justify-end">
            <button
              aria-label={t.t('features.connections.sheet.close')}
              className="conn-sheet-modal-scrim absolute inset-0"
              onClick={() => setDisconnecting(false)}
              type="button"
            />
            <div
              aria-label={t.t('features.connections.disconnect.title', { name: app.name })}
              aria-modal="true"
              className="conn-disconnect-modal relative flex h-full w-[25rem] max-w-full flex-col bg-(--portal-surface-elevated) p-6 shadow-2xl"
              role="alertdialog"
            >
              <h2 className="[font-family:var(--portal-font-display)] text-[length:var(--portal-type-display-lg-size)] leading-tight [font-weight:var(--portal-weight-display)] tracking-[var(--portal-tracking-display)] text-(--portal-text-primary)">
                {t.t('features.connections.disconnect.title', { name: app.name })}
              </h2>
              <p className="mt-2 text-[length:var(--portal-type-ui-size)] text-(--portal-text-tertiary)">
                {t.t('features.connections.disconnect.body', { name: app.name })}
              </p>
              <div className="conn-sheet-actions mt-auto pt-6">
                <Button
                  className="bg-(--portal-surface-danger-solid) text-(--portal-text-on-danger) hover:opacity-90"
                  disabled={busy}
                  onClick={() => void disconnect()}
                >
                  {t.t('features.connections.disconnect.confirm')}
                </Button>
                <Button autoFocus disabled={busy} onClick={() => setDisconnecting(false)} variant="outline">
                  {t.t('features.connections.disconnect.cancel')}
                </Button>
              </div>
            </div>
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}

const FACET_LABEL = {
  read: 'features.connections.badges.read',
  write: 'features.connections.badges.write',
  destructive: 'features.connections.badges.destructive',
} as const

const FACET_DESCRIPTION = {
  read: 'features.connections.sheet.facetDescriptions.read',
  write: 'features.connections.sheet.facetDescriptions.write',
  destructive: 'features.connections.sheet.facetDescriptions.destructive',
} as const

/** A connected app's Available to agents switch and Tool permissions (main AvailabilitySection, account scope,
 *  and ToolPermissionsCard): one row per facet with its tool count and a switch for all of its tools; Review all
 *  opens every tool with its own switch. */
const ToolCards = ({
  profile,
  app,
  client,
  connected,
  refresh,
}: {
  readonly profile: string
  readonly app: ConnectorInfo
  /** Not connected yet: main previews the facets ("Starts on", destructive "Starts off") with nothing to switch. */
  readonly connected: boolean
  readonly client: WireClient
  readonly refresh: () => Promise<void>
}) => {
  const { t } = useServices()
  const control = useConnectorPolicy(profile, app, client, refresh)
  const [review, setReview] = useState(false)
  const rules = control.policy.value
  const off = new Set(rules?.tools.filter(tool => tool.disabled).map(tool => tool.slug))
  const busy = control.policy.disabled || rules === null
  const available = t.t('features.connections.sheet.availableToAgents')
  return (
    <>
      {connected && (
        <section className={cn(CARD, 'conn-card-availability flex items-center gap-4')}>
          <div className="min-w-0 flex-1">
            <h3 className={CARD_TITLE}>{available}</h3>
            <p className={CARD_BODY}>{t.t('features.connections.sheet.availableSubtitle')}</p>
          </div>
          <Switch
            aria-label={available}
            checked={rules !== null && rules.enabled && !rules.locked}
            disabled={busy || rules.locked}
            onCheckedChange={enabled => rules && void control.save(rules, { kind: 'connector', enabled })}
          />
        </section>
      )}
      <section className={cn(CARD, 'conn-card-tools')}>
        <div className="flex items-center gap-2">
          <h3 className={CARD_TITLE}>{t.t('features.connections.sheet.toolPermissions')}</h3>
          {connected && rules && rules.tools.length > 0 && !review && (
            <Button
              className="conn-section-link ms-auto"
              data-view-tools
              onClick={() => setReview(true)}
              size="inline"
              variant="textStrong"
            >
              {t.t('features.connections.sheet.reviewAll', { count: rules.tools.length })}
            </Button>
          )}
        </div>
        {review ? (
          <HostedTools app={app} control={control} />
        ) : control.policy.error ? (
          <p className="cap-error mt-2" role="alert">
            {control.policy.error}
          </p>
        ) : rules === null ? (
          <p
            className="mt-2 text-[length:var(--portal-type-ui-size)] text-(--portal-text-tertiary)"
            role="status"
          >
            {t.t('connectorsPage.tools.loading')}
          </p>
        ) : (
          <ul className="mt-1" data-tool-facets>
            {facetSummary(rules.tools, off).map(row => {
              const label = t.t(FACET_LABEL[row.facet])
              return (
                <li
                  className="flex items-center gap-3 border-t border-(--portal-stroke-divider) py-2 first:border-t-0"
                  data-facet={row.facet}
                  key={row.facet}
                >
                  <div className="min-w-0 flex-1">
                    <p
                      className={cn(
                        'text-[length:var(--portal-type-body-size)] font-medium',
                        row.facet === 'destructive'
                          ? 'text-(--portal-text-danger)'
                          : 'text-(--portal-text-primary)',
                      )}
                    >
                      {label}
                    </p>
                    <p className="text-[length:var(--portal-type-meta-size)] text-(--portal-text-tertiary)">
                      {t.t('features.connections.sheet.toolsCount', { count: row.total })} ·{' '}
                      {t.t(FACET_DESCRIPTION[row.facet])}
                    </p>
                  </div>
                  {connected ? (
                    <Switch
                      aria-label={label}
                      checked={row.switchState !== 'off'}
                      disabled={busy || row.locked || !rules.enabled || rules.locked}
                      onCheckedChange={on =>
                        void control.save(rules, {
                          kind: 'tools',
                          disabled: facetChange(rules.tools, off, row.facet, on),
                        })
                      }
                      size="xs"
                    />
                  ) : (
                    <span className="shrink-0 text-[length:var(--portal-type-meta-size)] text-(--portal-text-tertiary)">
                      {t.t(
                        row.facet === 'destructive'
                          ? 'features.connections.sheet.startsOff'
                          : 'features.connections.sheet.startsOn',
                      )}
                    </span>
                  )}
                </li>
              )
            })}
          </ul>
        )}
        {!connected && (
          <p className="mt-2 text-[length:var(--portal-type-meta-size)] text-(--portal-text-tertiary)">
            {t.t('features.connections.sheet.changeAfterConnect')}
          </p>
        )}
      </section>
    </>
  )
}
