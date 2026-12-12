/** Directory and account actions stay bound to the profile and client that produced the selected row. */
import type { ConnectorInfo, ConnectorList, WireClient } from '@hermes/wire'
import { useCallback, useState, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { useProviderAccounts } from '../settings/provider-accounts'
import { SignIn } from '../settings/provider-login'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { HostedAccounts } from './hosted-accounts'
import { HostedTools } from './hosted-tools'
import { useInventory, type Inventory } from './inventory'

interface Directory extends ConnectorList {
  readonly client: WireClient
}

export const useHosted = (profile: string) => {
  const [browse, setBrowse] = useState(false)
  const read = useCallback(
    async (client: WireClient): Promise<Directory> => ({
      client,
      ...(await client.call('connectors.list', { public: browse })),
    }),
    [browse],
  )
  return { ...useInventory(profile, read), browse, show: () => setBrowse(true) }
}

const PortalLogin = ({ profile, close }: { readonly profile: string; readonly close: () => void }) => {
  const { accounts, failed, reload } = useProviderAccounts(profile)
  const { t } = useServices()
  const account = accounts?.find(item => item.id === 'nous')
  if (account) return <SignIn account={account} profile={profile} onClose={close} onDone={close} />
  if (!failed && !accounts) return <span role="status">{t.t('common.loading')}</span>
  return (
    <div role="alert">
      {failed || t.t('connectorsPage.page.managedUnavailable')}
      <Button size="sm" onClick={reload}>
        {t.t('common.retry')}
      </Button>
      <Button size="sm" variant="ghost" onClick={close}>
        {t.t('common.cancel')}
      </Button>
    </div>
  )
}

interface Props {
  readonly profile: string
  readonly apps: ReturnType<typeof useHosted>
  readonly needle: string
  readonly children: ReactNode
}

interface Selected {
  readonly slug: string
  readonly client: WireClient
}

export const HostedApps = ({ profile, apps, needle, children }: Props) => {
  const { t } = useServices()
  const [selected, select] = useState<Selected | null>(null)
  const [login, setLogin] = useState(false)
  const [category, choose] = useState('')
  const items = apps.value?.connectors ?? []
  const active = items.find(row => row.slug === selected?.slug)
  const browsing = apps.value?.access === 'setup'
  const categories = Array.from(new Set(items.map(row => row.category).filter(Boolean))).toSorted()
  const matched = items.filter(
    row =>
      (!category || category === row.category) &&
      [row.name, row.category, row.slug, row.description].some(field => field.toLowerCase().includes(needle)),
  )
  const group = (connected: boolean) => {
    const shown = matched.filter(row => row.connected === connected)
    if (!shown.length || !apps.value) return null
    const client = apps.value.client
    return (
      <section className="my-4 grid gap-2">
        <h2 className="text-sm font-semibold">
          {t.t(connected ? 'connectorsPage.group.connected' : 'connectorsPage.group.available')} ·{' '}
          {shown.length}
        </h2>
        <div className="cap-grid">
          {shown.map(app => (
            <article className="cap-card" data-connector={app.slug} key={app.slug}>
              <button type="button" className="cap-open" onClick={() => select({ slug: app.slug, client })}>
                <span>{app.category || t.t('connectorsPage.card.kindManaged')}</span>
                <strong>{app.name}</strong>
                <span>{app.description}</span>
              </button>
              <div className="cap-actions">
                <small>
                  {t.t(
                    !app.enabled
                      ? 'common.off'
                      : app.status === 'expired'
                        ? 'connectorsPage.card.state.accessExpired'
                        : connected
                          ? 'connectors.connected'
                          : 'connectorsPage.card.state.available',
                  )}
                </small>
                <Button size="sm" variant="outline" onClick={() => select({ slug: app.slug, client })}>
                  {t.t(connected || !app.enabled ? 'connectorsPage.accounts.heading' : 'common.connect')}
                </Button>
              </div>
            </article>
          ))}
        </div>
      </section>
    )
  }
  const closeLogin = () => {
    setLogin(false)
    void apps.refresh()
  }
  return (
    <>
      {!selected && apps.error && (
        <p role="alert" className="cap-error">
          {apps.error}{' '}
          <Button variant="textStrong" onClick={() => void apps.refresh()}>
            {t.t('common.retry')}
          </Button>
        </p>
      )}
      {apps.value?.notice && (
        <p role="status" className="my-2 text-xs">
          {apps.value.notice}
        </p>
      )}
      {apps.value?.access === 'disabled' && <p>{t.t('connectors.disabled')}</p>}
      {(browsing || apps.value?.access === 'sign_in') && (
        <div className="cap-filters">
          <strong className="me-auto">
            {t.t(
              browsing ? 'features.agentCapability.connectors.bannerTitle' : 'connectorsPage.page.signInLine',
            )}
          </strong>
          {browsing && !apps.browse && (
            <Button data-browse-apps size="sm" onClick={apps.show}>
              {t.t('connectors.directory.allApps')}
            </Button>
          )}
          {login ? (
            <PortalLogin profile={profile} close={closeLogin} />
          ) : (
            <Button size="sm" variant="outline" onClick={() => setLogin(true)}>
              {t.t('connectorsPage.page.signIn')}
            </Button>
          )}
        </div>
      )}
      {categories.length > 1 && (
        <div className="cap-filters">
          <select
            value={category}
            aria-label={t.t('connectorsPage.filterCategory')}
            onChange={event => choose(event.currentTarget.value)}
          >
            <option value="">{t.t('connectorsPage.categoryAll')}</option>
            {categories.map(label => (
              <option key={label} value={label}>
                {label}
              </option>
            ))}
          </select>
        </div>
      )}
      {apps.disabled && !apps.value && !apps.error && <p role="status">{t.t('connectors.checking')}</p>}
      {group(true)}
      {children}
      {group(false)}
      {selected && (
        <Dialog
          open
          onOpenChange={open => {
            if (!open) select(null)
          }}
        >
          <DialogContent
            className="max-h-[86vh] max-w-[min(92vw,38rem)] overflow-y-auto"
            closeLabel={t.t('common.close')}
          >
            {active && apps.value?.client === selected.client ? (
              <AppDetails
                key={selected.slug}
                app={active}
                profile={profile}
                directory={apps}
                snapshot={apps.value}
              />
            ) : (
              <DialogTitle>{t.t('connectorsPage.tools.goneTitle', { name: selected.slug })}</DialogTitle>
            )}
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}

const AppDetails = ({
  profile,
  app,
  directory,
  snapshot,
}: {
  readonly profile: string
  readonly app: ConnectorInfo
  readonly directory: Inventory<Directory>
  readonly snapshot: Directory
}) => {
  const { t } = useServices()
  const [showTools, setShowTools] = useState(false)
  const write = (operation: (client: WireClient) => Promise<unknown>) =>
    directory.write(client => {
      if (client !== snapshot.client) throw new Error(t.t('connectorsPage.page.writeFailed'))
      return operation(client)
    })
  return (
    <>
      <DialogTitle>{app.name}</DialogTitle>
      <DialogDescription>{app.description || t.t('connectorsPage.dialog.nousLine')}</DialogDescription>
      {directory.error && (
        <p role="alert" className="cap-error">
          {directory.error}
        </p>
      )}
      <HostedAccounts
        app={app}
        client={snapshot.client}
        rows={snapshot.accounts.filter(item => item.connector === app.slug)}
        setup={snapshot.access === 'setup'}
        disabled={directory.disabled}
        refresh={directory.refresh}
        write={write}
      />
      {snapshot.access === 'ready' &&
        (showTools ? (
          <HostedTools app={app} profile={profile} client={snapshot.client} refresh={directory.refresh} />
        ) : (
          <Button variant="outline" size="sm" onClick={() => setShowTools(true)} data-view-tools>
            {t.t('connectorsPage.tools.summaryTitle', { name: app.name })}
          </Button>
        ))}
    </>
  )
}
