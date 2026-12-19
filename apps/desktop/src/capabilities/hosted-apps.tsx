/** Directory and account actions stay bound to the profile and client that produced the selected row. */
import type { ConnectorList, WireClient } from '@hermes/wire'
import { useCallback, useState } from 'react'

import { useServices } from '../app/services'
import { useProviderAccounts } from '../settings/provider-accounts'
import { SignIn } from '../settings/provider-login'
import { Button } from '../ui/button'
import { useInventory } from './inventory'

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
