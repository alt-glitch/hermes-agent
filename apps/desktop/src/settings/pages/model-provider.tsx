/** Finish connecting a provider without losing the pending model choice. Account sign-in,
 * key storage and endpoint editing use the same paths as Providers & Keys. */
import type { ModelCatalog, ProviderEntry } from '@hermes/wire'
import { Dialog } from 'radix-ui'
import { useState } from 'react'

import { useOpenSettings } from '../scope'
import { useServices } from '../../app/services'
import { Button } from '../blocks'
import { useProviderAccounts } from '../provider-accounts'
import providerKeys from '../provider-keys.json' with { type: 'json' }
import { SignIn } from '../provider-login'

const Connect = ({
  provider,
  profile,
  update,
  close,
}: {
  readonly provider: ProviderEntry
  readonly profile: string
  readonly update: (value: ModelCatalog) => void
  readonly close: () => void
}) => {
  const { backends, bridge, t } = useServices()
  const openSettings = useOpenSettings()
  const { accounts, failed, reload } = useProviderAccounts(profile)
  const [login, setLogin] = useState(false)
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const name = provider.key_env
  const group = providerKeys.find(row => row.key === name)
  const account = accounts?.find(item => item.id === provider.id)

  const refresh = async (value?: string) => {
    setBusy(true)
    setProblem(null)
    try {
      const client = await backends.client(profile)
      if (value) {
        await client.call('secrets.set', { name, value })
        setKey('')
      }
      const result = await client.call('models.list')
      if (!result.providers.some(item => item.id === provider.id && item.configured)) {
        setProblem(t.t('onboarding.signInDidNotFinish', { provider: provider.name }))
        return
      }
      update(result)
      close()
    } catch (reason) {
      setProblem(reason instanceof Error ? reason.message : t.t('settings.credentials.couldNotSave'))
    } finally {
      setBusy(false)
    }
  }
  if (login && account)
    return (
      <SignIn
        profile={profile}
        account={account}
        onClose={() => setLogin(false)}
        onDone={() => {
          setLogin(false)
          void refresh()
        }}
      />
    )
  const label = t.t('settings.credentials.pasteLabelKey', { label: provider.name })
  return (
    <Dialog.Root open onOpenChange={open => !open && !busy && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="app-dialog-overlay" />
        <Dialog.Content className="app-dialog s-signin s-model-provider">
          <Dialog.Title className="app-dialog-title">
            {t.t('settings.model.setUpProvider', { name: provider.name })}
          </Dialog.Title>
          <Dialog.Description className="app-dialog-description">
            {t.t('settings.model.appliesDesc')}
          </Dialog.Description>
          {account && (
            <Button disabled={busy} onClick={() => setLogin(true)}>
              {t.t('onboarding.signInWith', { provider: account.name })}
            </Button>
          )}
          {failed && (
            <p role="alert">
              {failed} <Button onClick={reload}>{t.t('common.retry')}</Button>
            </p>
          )}
          {problem && <p role="alert">{problem}</p>}
          <form
            onSubmit={event => {
              event.preventDefault()
              if (!busy && key.trim()) void refresh(key.trim())
            }}
          >
            {name && (
              <>
                <input
                  type="password"
                  aria-label={label}
                  placeholder={label}
                  autoComplete="off"
                  spellCheck={false}
                  className="s-input"
                  value={key}
                  disabled={busy}
                  onChange={event => setKey(event.target.value)}
                />
                {group?.docsUrl && (
                  <button
                    type="button"
                    className="s-text-button"
                    onClick={() =>
                      void bridge
                        .invoke('shell.openExternal', { url: group.docsUrl ?? '' })
                        .catch(error => setProblem(String(error)))
                    }
                  >
                    {t.t('settings.credentials.getKey')}
                  </button>
                )}
              </>
            )}
            <div className="app-dialog-footer">
              <Button disabled={busy} onClick={close}>
                {t.t('common.cancel')}
              </Button>
              {name ? (
                <button
                  className="app-dialog-button"
                  data-variant="primary"
                  type="submit"
                  disabled={!key.trim() || busy}
                >
                  {t.t('common.apply')}
                </button>
              ) : (
                <Button onClick={() => openSettings('providers', 'keys')}>
                  {t.t('settings.nav.providerApiKeys')}
                </Button>
              )}
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export const ModelProvider = ({
  provider,
  profile,
  update,
}: {
  readonly provider: ProviderEntry
  readonly profile: string
  readonly update: (value: ModelCatalog) => void
}) => {
  const { t } = useServices()
  const openSettings = useOpenSettings()
  const [open, setOpen] = useState(false)
  const setup = () => {
    if (provider.id === 'custom' || provider.id.startsWith('custom:'))
      openSettings('providers', 'custom-endpoints')
    else setOpen(true)
  }
  return (
    <>
      <Button size="sm" onClick={setup}>
        {t.t('settings.model.setUpProvider', { name: provider.name })}
      </Button>
      {open && <Connect provider={provider} profile={profile} update={update} close={() => setOpen(false)} />}
    </>
  )
}
