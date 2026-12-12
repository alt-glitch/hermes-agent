/** The server owns the sign-in attempt. Only the next browser or code step crosses the wire. */
import { composing } from '../core/ime'
import type { LoginProgress, LoginTransfer, ProviderAccount, WireClient } from '@hermes/wire'
import { Dialog } from 'radix-ui'
import { useEffect, useId, useRef, useState } from 'react'

import { useServices } from '../app/services'

interface LoginProps {
  readonly profile: string
  readonly account: ProviderAccount
  readonly onClose: () => void
  readonly onUseKey?: () => void
  readonly onDone: () => void
}

/** A successful sign-in never changes a working default without confirmation. */
export const ProviderLogin = ({ reuse, ...props }: LoginProps & { readonly reuse?: boolean }) => {
  const { account } = props
  const [connected, setConnected] = useState(reuse === true && account.logged_in && !account.free_tier)
  return connected ? <ChooseModel {...props} /> : <SignIn {...props} onDone={() => setConnected(true)} />
}

const ChooseModel = ({ profile, account, onDone }: LoginProps) => {
  const { backends, t } = useServices()
  const provider = account.id === 'claude-code' ? 'anthropic' : account.id
  const list = useId()
  const [model, setModel] = useState('')
  const [models, setModels] = useState<readonly string[] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    let active = true
    void backends
      .client(profile)
      .then(client => client.call('models.list'))
      .then(
        result => {
          if (!active) return
          const choices =
            result.providers.find(entry => entry.id === provider)?.models.map(item => item.id) ?? []
          setFailed(null)
          setModels(choices)
          return setModel(result.current?.provider === provider ? result.current.model : (choices[0] ?? ''))
        },
        error => active && setFailed(String(error)),
      )
    return () => {
      active = false
    }
  }, [profile, provider, backends, refresh])
  const choose = async (): Promise<void> => {
    if (busy || !model.trim()) return
    setBusy(true)
    setFailed(null)
    try {
      const client = await backends.client(profile)
      await client.call('models.set_default', { choice: { provider, model: model.trim() } })
      onDone()
    } catch (error) {
      setFailed(String(error))
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog.Root onOpenChange={open => !open && !busy && onDone()} open>
      <Dialog.Portal>
        <Dialog.Overlay className="app-dialog-overlay" />
        <Dialog.Content className="app-dialog s-signin">
          <Dialog.Title className="app-dialog-title">
            {t.t('onboarding.connectedProvider', { provider: account.name })}
          </Dialog.Title>
          <Dialog.Description className="app-dialog-description">
            {t.t('onboarding.defaultModel')}
          </Dialog.Description>
          {failed && (
            <p role="alert" className="s-provider-status">
              {failed}
            </p>
          )}
          {models !== null && (
            <input
              className="s-input"
              autoComplete="off"
              aria-label={t.t('onboarding.defaultModel')}
              list={list}
              onChange={event => setModel(event.target.value)}
              onKeyDown={event => event.key === 'Enter' && !composing(event.nativeEvent) && void choose()}
              disabled={busy}
              value={model}
            />
          )}
          <datalist id={list}>
            {models?.map(id => (
              <option key={id} value={id} />
            ))}
          </datalist>
          <div className="app-dialog-footer">
            <button className="app-dialog-button" type="button" disabled={busy} onClick={onDone}>
              {t.t('common.cancel')}
            </button>
            {models === null && failed ? (
              <button
                className="app-dialog-button"
                type="button"
                onClick={() => setRefresh(value => value + 1)}
              >
                {t.t('common.retry')}
              </button>
            ) : (
              <button
                className="app-dialog-button"
                data-variant="primary"
                type="button"
                disabled={busy || !model.trim()}
                onClick={() => void choose()}
              >
                {t.t(models === null ? 'common.loading' : 'settings.customEndpoints.use')}
              </button>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

export const SignIn = (props: LoginProps) => (
  <LoginSession key={JSON.stringify([props.profile, props.account.id, props.account.free_tier])} {...props} />
)

const LoginSession = (props: LoginProps) => {
  const { t, navigate, backends } = useServices()
  const [started, setStarted] = useState(!props.account.free_tier)
  const [retry, setRetry] = useState(0)
  const [transfer, setTransfer] = useState<LoginTransfer | null>(null)
  if (started && !transfer)
    return (
      <SignInAttempt
        key={retry}
        {...props}
        retry={() => setRetry(value => value + 1)}
        transferred={setTransfer}
      />
    )

  const close = transfer ? props.onDone : props.onClose
  const openApps = () => {
    props.onClose()
    navigate({
      kind: 'page',
      page: 'connections',
      query: { connection: backends.connection, tab: 'connectors', agentProfile: props.profile },
    })
  }
  return (
    <Dialog.Root onOpenChange={open => !open && close()} open>
      <Dialog.Portal>
        <Dialog.Overlay className="app-dialog-overlay" />
        <Dialog.Content className="app-dialog s-signin">
          <Dialog.Title className="app-dialog-title">
            {t.t(transfer ? 'freeTier.signedIn' : 'connectorOffer.heading')}
          </Dialog.Title>
          <Dialog.Description className="app-dialog-description">
            {transfer?.lines.join(' ') ||
              t.t(transfer ? 'freeTier.completedBody' : 'freeTier.upgradeConfirmation')}
          </Dialog.Description>
          <div className="app-dialog-footer">
            {transfer ? (
              (transfer.dropped_toolkits.length > 0 || transfer.probably_moved) && (
                <button className="app-dialog-button" type="button" onClick={openApps}>
                  {t.t('freeTier.openConnectors')}
                </button>
              )
            ) : (
              <button className="app-dialog-button" type="button" onClick={close}>
                {t.t('freeTier.notNow')}
              </button>
            )}
            <button
              className="app-dialog-button"
              data-variant="primary"
              type="button"
              onClick={transfer ? close : () => setStarted(true)}
            >
              {t.t(transfer ? 'common.continue' : 'freeTier.signIn')}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

const SignInAttempt = ({
  profile,
  account,
  onClose,
  onUseKey,
  onDone,
  retry,
  transferred,
}: LoginProps & {
  readonly retry: () => void
  readonly transferred: (result: LoginTransfer) => void
}) => {
  const { backends, t, bridge } = useServices()
  const [progress, setProgress] = useState<LoginProgress | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [answer, setAnswer] = useState('')
  const [copied, setCopied] = useState(false)
  const connection = useRef<WireClient | null>(null)
  const active = useRef(false)
  const [sending, setSending] = useState(false)
  const onComplete = useRef(onDone)
  onComplete.current = onDone
  const opened = useRef('')
  const step = progress?.step
  const external = account.flow === 'external'
  const url = step?.kind === 'browser' || step?.kind === 'question' ? step.url : ''
  const code = step?.kind === 'browser' ? step.code : null
  const link = external ? account.docs_url : url
  const clipboard = external ? account.cli_command : code
  const provider = account.name
  useEffect(() => {
    if (!url || opened.current === url || !/^https?:\/\//i.test(url)) return
    opened.current = url
    void bridge.invoke('shell.openExternal', { url }).catch(() => setFailed(t.t('onboarding.signInFailed')))
  }, [url, bridge, t])
  useEffect(() => {
    active.current = true
    let closed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let cancel: (() => void) | undefined
    const start = async (): Promise<void> => {
      const client = await backends.client(profile)
      if (closed) return
      connection.current = client
      const result = await client.call('providers.login', { id: account.id, upgrade: account.free_tier })
      const attempt = result.attempt
      cancel = () => void client.call('providers.cancel', { attempt }).catch(() => undefined)
      if (closed) {
        cancel()
        return
      }
      const update = (next: LoginProgress): void => {
        if (closed) return
        setProgress(next)
        if (next.step.kind === 'done') {
          cancel = undefined
          if (next.step.transfer) transferred(next.step.transfer)
          else onComplete.current()
        } else if (next.step.kind === 'failure') {
          cancel = undefined
          setFailed(
            next.step.reason === 'expired'
              ? t.t('onboarding.signInExpired')
              : next.step.message || t.t('onboarding.signInDidNotFinish', { provider }),
          )
        } else {
          timer = setTimeout(() => {
            void client.call('providers.poll', { attempt }).then(update, error => {
              if (!closed) setFailed(String(error))
            })
          }, 750)
        }
      }
      update(result)
    }
    if (!external)
      void start().catch(error => {
        if (!closed) setFailed(String(error))
      })
    return () => {
      closed = true
      active.current = false
      connection.current = null
      clearTimeout(timer)
      cancel?.()
    }
  }, [account.id, account.free_tier, backends, external, profile, provider, transferred, t])

  const submit = async (): Promise<void> => {
    if (external) {
      const client = await backends.client(profile)
      if (!active.current) return
      const result = await client.call('providers.accounts')
      if (!active.current) return
      if (result.accounts.some(item => item.id === account.id && item.logged_in && !item.free_tier)) {
        onComplete.current()
      } else {
        setFailed(t.t('onboarding.signInDidNotFinish', { provider }))
      }
    } else if (progress !== null && step?.kind === 'question') {
      const client = connection.current
      if (!client) return
      const next = await client.call('providers.answer', { attempt: progress.attempt, answer })
      if (connection.current !== client) return
      setProgress(current => (current === progress ? next : current))
      setAnswer('')
    }
  }
  const description = external
    ? t.t(account.id === 'qwen-oauth' ? 'onboarding.qwenOAuthDiscontinued' : 'onboarding.externalPending', {
        provider,
      })
    : code !== null
      ? t.t('onboarding.deviceCodeOpened', { provider })
      : step?.kind === 'question'
        ? step.question
        : step?.kind === 'browser'
          ? t.t('onboarding.waitingAuthorize')
          : t.t('onboarding.startingSignIn', { provider })
  return (
    <Dialog.Root onOpenChange={open => !open && onClose()} open>
      <Dialog.Portal>
        <Dialog.Overlay className="app-dialog-overlay" />
        <Dialog.Content className="app-dialog s-signin">
          <Dialog.Title className="app-dialog-title">
            {t.t('onboarding.signInWith', { provider })}
          </Dialog.Title>
          <Dialog.Description className="app-dialog-description">
            {failed !== null ? t.t('freeTier.didNotComplete') : description}
          </Dialog.Description>
          {clipboard && (
            <div className="s-signin-command">
              <code>{clipboard}</code>
              <button
                className="app-dialog-button"
                onClick={() => {
                  bridge.send('clipboard.writeText', { text: clipboard })
                  setCopied(true)
                }}
                type="button"
              >
                {t.t(copied ? 'common.copied' : 'onboarding.copy')}
              </button>
            </div>
          )}
          {code && <p className="s-provider-hint">{t.t('freeTier.doNotShare')}</p>}
          {failed !== null && (
            <p className="s-provider-status" role="alert">
              {failed}
            </p>
          )}
          <form
            onSubmit={event => {
              event.preventDefault()
              if (sending) return
              setSending(true)
              void submit()
                .catch(error => setFailed(String(error)))
                .finally(() => setSending(false))
            }}
          >
            {step?.kind === 'question' && (
              <input
                aria-label={step.question}
                autoComplete="off"
                className="s-input"
                disabled={sending}
                onChange={event => setAnswer(event.target.value)}
                placeholder={t.t('onboarding.pasteAuthCode')}
                spellCheck={false}
                type="password"
                value={answer}
              />
            )}
            <div className="app-dialog-footer">
              {link && (
                <button
                  className="app-dialog-button s-signin-docs"
                  type="button"
                  onClick={() =>
                    void bridge
                      .invoke('shell.openExternal', { url: link })
                      .catch(() => setFailed(t.t('onboarding.signInFailed')))
                  }
                >
                  {external ? t.t('onboarding.docs', { provider }) : t.t('onboarding.reopenAuthPage')}
                </button>
              )}
              <button className="app-dialog-button" onClick={onClose} type="button">
                {t.t(failed !== null && onUseKey ? 'onboarding.pickDifferentProvider' : 'common.cancel')}
              </button>
              {failed !== null && onUseKey && (
                <button className="app-dialog-button s-signin-key" type="button" onClick={onUseKey}>
                  {t.t('onboarding.useApiKeyInstead')}
                </button>
              )}
              {failed !== null && !external ? (
                <button className="app-dialog-button" data-variant="primary" type="button" onClick={retry}>
                  {t.t('common.retry')}
                </button>
              ) : (
                (external || step?.kind === 'question') && (
                  <button
                    className="app-dialog-button"
                    data-variant="primary"
                    disabled={sending || (!external && !answer.trim())}
                    type="submit"
                  >
                    {t.t(external ? 'onboarding.signedIn' : 'common.continue')}
                  </button>
                )
              )}
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
