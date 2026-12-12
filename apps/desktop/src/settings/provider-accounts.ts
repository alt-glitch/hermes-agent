import type { ProviderAccount } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'

/** Accounts are scoped to the chosen profile and refreshed after every sign-in or removal. */
export const useProviderAccounts = (profile: string) => {
  const { backends } = useServices()
  const [accounts, setAccounts] = useState<readonly ProviderAccount[] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [nonce, setNonce] = useState(0)
  const reload = () => setNonce(value => value + 1)
  useEffect(() => {
    let active = true
    void backends
      .client(profile)
      .then(client => client.call('providers.accounts'))
      .then(
        result => {
          if (!active) return
          setFailed(null)
          return setAccounts(result.accounts)
        },
        error => active && setFailed(String(error)),
      )
    return () => {
      active = false
    }
  }, [profile, backends, nonce])
  return { accounts, failed, reload }
}
