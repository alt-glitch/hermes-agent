/** Directory and account actions stay bound to the profile and client that produced the selected row. */
import type { ConnectorInfo, ConnectorList, WireClient } from '@hermes/wire'
import { useCallback, useState } from 'react'

import { useServices } from '../app/services'
import { useProviderAccounts } from '../settings/provider-accounts'
import { SignIn } from '../settings/provider-login'
import { Button } from '../ui/button'
import { DialogDescription, DialogTitle } from '../ui/dialog'
import { HostedAccounts } from './hosted-accounts'
import { HostedTools } from './hosted-tools'
import { useInventory, type Inventory } from './inventory'

interface Directory extends ConnectorList {
  readonly client: WireClient
}

/** The account's app directory. `browse`: the public catalogue too while signed out (main lists it
 *  so an app can be connected from the page). */
export const useHosted = (profile: string, browseFirst = false) => {
  const [browse, setBrowse] = useState(browseFirst)
  const read = useCallback(
    async (client: WireClient): Promise<Directory> => ({
      client,
      ...(await client.call('connectors.list', { public: browse })),
    }),
    [browse],
  )
  return { ...useInventory(profile, read), browse, show: () => setBrowse(true) }
}

export type Hosted = ReturnType<typeof useHosted>

export const PortalLogin = ({ profile, close }: { readonly profile: string; readonly close: () => void }) => {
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

/** One hosted app's accounts and tools, bound to the directory snapshot that listed it. */
export const AppDetails = ({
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
