/** Finish connecting a provider without losing the pending model choice. Account sign-in,
 * key storage and endpoint editing use the same paths as Providers & Keys. */
import type { ModelCatalog, ProviderEntry } from '@hermes/wire'
import { Dialog } from 'radix-ui'
import { useState } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../blocks'
import { useProviderAccounts } from '../provider-accounts'
import providerKeys from '../provider-keys.json' with { type: 'json' }
import { SignIn } from '../provider-login'
import { settingsRoute } from '../tabs'

/** Exceptions to the PROVIDER_API_KEY convention in hermes.model's providers.toml. */
const KEY_NAMES: Readonly<Record<string, string>> = {
  lmstudio: 'LM_API_KEY',
  'openai-api': 'OPENAI_API_KEY',
  alibaba: 'DASHSCOPE_API_KEY',
  'alibaba-cn': 'DASHSCOPE_API_KEY',
  'tencent-tokenhub': 'TOKENHUB_API_KEY',
  'tencent-tokenplan': 'TOKENPLAN_API_KEY',
  huggingface: 'HF_TOKEN',
  zai: 'GLM_API_KEY',
  'kimi-coding': 'KIMI_API_KEY',
  'kimi-coding-cn': 'KIMI_CN_API_KEY',
  'ollama-cloud': 'OLLAMA_API_KEY',
  arcee: 'ARCEEAI_API_KEY',
  'commandcode-anthropic': 'COMMANDCODE_API_KEY',
  'meta-ai': 'MODEL_API_KEY',
  'nebius-token-factory': 'NEBIUS_API_KEY',
  router: 'RAMP_ROUTER_API_KEY',
}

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
  const { backends, bridge, t, navigate } = useServices()
  const { accounts, failed, reload } = useProviderAccounts(profile)
  const [login, setLogin] = useState(false)
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const name = KEY_NAMES[provider.id] ?? provider.id.toUpperCase().replaceAll('-', '_') + '_API_KEY'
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
            {group && (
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
                {group.docsUrl && (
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
              {group ? (
                <button
                  className="app-dialog-button"
                  data-variant="primary"
                  type="submit"
                  disabled={!key.trim() || busy}
                >
                  {t.t('common.apply')}
                </button>
              ) : (
                <Button onClick={() => navigate(settingsRoute('providers', 'keys'))}>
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
  const { t, navigate } = useServices()
  const [open, setOpen] = useState(false)
  const setup = () => {
    if (provider.id === 'custom' || provider.id.startsWith('custom:'))
      navigate(settingsRoute('providers', 'custom-endpoints'))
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
