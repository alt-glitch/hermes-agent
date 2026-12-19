/** Provider setup sits above Portal until the home profile has a working route or setup is skipped. */

import { composing } from '../core/ime'
import type { ProviderAccount } from '@hermes/wire'
import { ChevronLeft, ChevronRight, ExternalLink, KeyRound, Loader2 } from 'lucide-react'
import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type ReactNode,
} from 'react'

import { useServices, type Services } from '../app/services'
import { Button } from '../boot/button'
import { useStore } from '../core/react'
import type { Translator } from '../i18n/load'
import { useProviderAccounts } from '../settings/provider-accounts'
import { ProviderLogin } from '../settings/provider-login'
import { Chevron } from './chevron'
import {
  canSave,
  keyOptions,
  sameOption,
  type KeyOption,
  needsRouteCheck,
  reduceFlow,
  SHOW_ALL_KEY,
  SKIPPED_KEY,
  type Flow,
  type FlowEvent,
} from './flow'
import nousPortal from './images/nous-portal.png'
import { saveKey } from './save'
import './onboarding.css'

type Dispatch = (event: FlowEvent) => void

const message = (error: unknown): string => (error instanceof Error ? error.message : String(error))

const FeaturedRow = ({ t, onSelect }: { readonly t: Translator; readonly onSelect: () => void }) => (
  <button className="setup-featured" onClick={onSelect} type="button">
    <span aria-hidden className="setup-arc" />
    <div className="setup-featured-main">
      <div className="setup-featured-title">
        <img alt="" src={nousPortal} />
        <span className="setup-featured-name">Nous Portal</span>
        <span className="setup-badge">
          <span aria-hidden="true" className="setup-dither" />
          {t.t('onboarding.recommended')}
        </span>
      </div>
      <p className="setup-pitch">{t.t('onboarding.featuredPitch')}</p>
    </div>
    <Chevron className="setup-featured-chevron" direction="right" />
  </button>
)

const KeyRow = ({
  title,
  pitch,
  onClick,
}: {
  readonly title: string
  readonly pitch: string
  readonly onClick: () => void
}) => (
  <button className="setup-row" onClick={onClick} type="button">
    <div className="setup-row-main">
      <span className="setup-featured-name">{title}</span>
      <p className="setup-pitch">{pitch}</p>
    </div>
    <ChevronRight className="setup-row-chevron" />
  </button>
)

const Picker = ({
  t,
  showAll,
  accounts,
  connect,
  openKey,
  onLater,
  onToggle,
}: {
  readonly t: Translator
  readonly showAll: boolean
  readonly accounts: readonly ProviderAccount[]
  readonly connect: (account: ProviderAccount) => void
  readonly openKey: (id?: 'fireworks' | 'openrouter') => void
  readonly onLater: () => void
  readonly onToggle: () => void
}) => (
  <div className="setup-picker">
    <div className="setup-list">
      {accounts
        .filter(account => account.id === 'nous')
        .map(account => (
          <FeaturedRow onSelect={() => connect(account)} t={t} key={account.id} />
        ))}
      {showAll && (
        <>
          {accounts
            .filter(account => account.id !== 'nous')
            .map(account => (
              <KeyRow
                key={account.id}
                onClick={() => connect(account)}
                pitch={t.t(
                  account.logged_in
                    ? 'settings.providers.connected'
                    : `onboarding.flowSubtitles.${account.flow}`,
                )}
                title={account.name}
              />
            ))}
          <KeyRow
            onClick={() => openKey('fireworks')}
            pitch={t.t('onboarding.fireworksPitch')}
            title="Fireworks AI"
          />
          <KeyRow
            onClick={() => openKey('openrouter')}
            pitch={t.t('onboarding.openRouterPitch')}
            title="OpenRouter"
          />
        </>
      )}
    </div>
    <Button
      className="setup-more"
      data-open={showAll || undefined}
      onClick={onToggle}
      size="xs"
      variant="text"
    >
      {t.t(showAll ? 'onboarding.collapse' : 'onboarding.otherProviders')}
      <Chevron direction="down" />
    </Button>
    <div className="setup-footer">
      <Button onClick={onLater} size="xs" variant="text">
        {t.t('onboarding.chooseLater')}
      </Button>
      <Button className="setup-key-link" onClick={() => openKey()} size="xs" variant="text">
        {t.t('onboarding.haveApiKey')}
      </Button>
    </div>
  </div>
)

const DocsLink = ({
  href,
  children,
  services,
}: {
  readonly href: string
  readonly children: ReactNode
  readonly services: Services
}) => (
  <Button
    onClick={() => void services.bridge.invoke('shell.openExternal', { url: href })}
    size="xs"
    variant="text"
  >
    <ExternalLink />
    {children}
  </Button>
)

const KeyForm = ({
  flow,
  options,
  dispatch,
  services,
  onSave,
  onNous,
  onLater,
  onBack,
}: {
  readonly flow: Extract<Flow, { step: 'key' }>
  readonly options: readonly KeyOption[]
  readonly dispatch: Dispatch
  readonly services: Services
  readonly onSave: () => void
  readonly onNous: (() => void) | null
  readonly onLater: () => void
  readonly onBack: () => void
}) => {
  const { t } = services
  const entry = useRef<HTMLInputElement>(null)
  const focusEntry = () => {
    const input = entry.current
    input?.scrollIntoView({ block: 'center' })
    input?.focus({ preventScroll: true })
  }
  useLayoutEffect(focusEntry, [flow.option])
  const list = useId()
  const option = flow.option
  const suggestion = option.models[0]
  const local = option.id === 'local'
  const submitOnEnter = (event: { readonly key: string; readonly nativeEvent: KeyboardEvent }): void => {
    if (event.key === 'Enter' && !composing(event.nativeEvent)) onSave()
  }
  return (
    <div className="setup-key-step">
      {onNous && <FeaturedRow onSelect={onNous} t={t} />}
      <div className="setup-key">
        <Button className="setup-back" disabled={flow.saving} onClick={onBack} size="xs" variant="text">
          <ChevronLeft />
          {t.t('onboarding.backToSignIn')}
        </Button>
        <div className="setup-options">
          {options.map(candidate => (
            <button
              className="setup-option"
              data-selected={sameOption(candidate, option) || undefined}
              key={candidate.envKey}
              aria-pressed={sameOption(candidate, option)}
              disabled={flow.saving}
              onClick={() =>
                sameOption(candidate, option) ? focusEntry() : dispatch({ type: 'pick', option: candidate })
              }
              type="button"
            >
              <span className="setup-option-name">{candidate.name}</span>
              <p className="setup-option-short">
                {candidate.id === 'catalog'
                  ? candidate.envKey
                  : t.t(`onboarding.apiKeyOptions.${candidate.id}.short`)}
              </p>
            </button>
          ))}
        </div>
        <div className="setup-entry" key={option.envKey}>
          <div className="setup-entry-head">
            <p>
              {option.id === 'catalog'
                ? t.t('settings.credentials.pasteLabelKey', { label: option.name })
                : t.t(`onboarding.apiKeyOptions.${option.id}.description`)}
            </p>
            {option.docsUrl && (
              <DocsLink href={option.docsUrl} services={services}>
                {t.t('onboarding.getKey')}
              </DocsLink>
            )}
          </div>
          <input
            autoComplete="off"
            spellCheck={false}
            ref={entry}
            aria-label={
              local
                ? t.t('settings.customEndpoints.fields.endpointUrl')
                : t.t('settings.credentials.pasteLabelKey', { label: option.name })
            }
            disabled={flow.saving}
            className="setup-input"
            onChange={event => dispatch({ type: 'edit', draft: { value: event.target.value } })}
            onKeyDown={submitOnEnter}
            placeholder={option.placeholder ?? t.t('onboarding.pasteApiKey')}
            type={local ? 'text' : 'password'}
            value={flow.draft.value}
          />
          {local && (
            <input
              autoComplete="off"
              className="setup-input"
              onChange={event => dispatch({ type: 'edit', draft: { endpointKey: event.target.value } })}
              onKeyDown={submitOnEnter}
              disabled={flow.saving}
              aria-label={t.t('onboarding.localApiKeyPlaceholder')}
              placeholder={t.t('onboarding.localApiKeyPlaceholder')}
              type="password"
              value={flow.draft.endpointKey}
            />
          )}
          {suggestion && (
            <datalist id={list}>
              {option.models.map(model => (
                <option value={model} key={model} />
              ))}
            </datalist>
          )}
          <input
            autoComplete="off"
            list={suggestion ? list : undefined}
            aria-label={t.t('onboarding.defaultModel')}
            disabled={flow.saving}
            className="setup-input"
            onChange={event => dispatch({ type: 'edit', draft: { model: event.target.value } })}
            onKeyDown={submitOnEnter}
            placeholder={t.t('onboarding.localModelNamePlaceholder')}
            value={flow.draft.model}
          />
          {suggestion && !flow.draft.model.trim() && (
            <small>
              {t.t('onboarding.defaultModel')} · {suggestion}
            </small>
          )}
          {flow.error !== null && (
            <p role="alert" className="setup-error">
              {flow.error}
            </p>
          )}
        </div>
        <div className="setup-save">
          <Button disabled={!canSave(flow) || flow.saving} onClick={onSave}>
            {flow.saving ? <Loader2 className="boot-spin" /> : <KeyRound />}
            {t.t(flow.saving ? 'onboarding.connecting' : 'common.connect')}
            {local &&
              !flow.saving &&
              !flow.draft.model.trim() &&
              ' · ' + t.t('settings.customEndpoints.fields.discoverModels')}
          </Button>
        </div>
      </div>
      <div className="setup-later">
        <Button disabled={flow.saving} onClick={onLater} size="xs" variant="text">
          {t.t('onboarding.chooseLater')}
        </Button>
      </div>
    </div>
  )
}

const Card = ({ services, later }: { readonly services: Services; readonly later: () => void }) => {
  const { t, kv } = services
  const showAll = (): boolean => kv.get(SHOW_ALL_KEY) === '1'
  const [flow, dispatch] = useReducer(reduceFlow, null, (): Flow => ({ step: 'picker', showAll: showAll() }))
  const profile = services.backends.home()
  const catalog = useStore(services.models.state, state => state.value)
  const options = useMemo(() => keyOptions(catalog?.providers ?? []), [catalog])
  const openKey = (id: 'fireworks' | 'openrouter' = 'fireworks') => {
    const option = options.find(candidate => candidate.id === id)
    if (option) dispatch({ type: 'open-key', option })
  }
  const { accounts, failed, reload } = useProviderAccounts(profile)
  const [signIn, setSignIn] = useState<ProviderAccount | null>(null)
  const nous = accounts?.find(account => account.id === 'nous')
  const toggle = (): void => {
    kv.set(SHOW_ALL_KEY, showAll() ? '0' : '1')
    dispatch({ type: 'toggle-all' })
  }
  const active = useRef(false)
  useLayoutEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  const save = (): void => {
    if (flow.step !== 'key' || flow.saving || !canSave(flow)) return
    dispatch({ type: 'save' })
    void (async () => {
      try {
        const client = await services.backends.client(profile)
        const current = () =>
          active.current &&
          keyOptions(services.models.state.get().value?.providers ?? []).some(option =>
            sameOption(flow.option, option, flow.draft),
          ) &&
          services.backends.connected.get() &&
          services.backends.home() === profile &&
          client.hello?.profile === profile
        await saveKey(client, flow.option, flow.draft, current)
        await services.models.load(profile)
        if (active.current) dispatch({ type: 'saved', error: null })
      } catch (error) {
        if (active.current)
          dispatch({ type: 'saved', error: message(error) || t.t('onboarding.couldNotSave') })
      }
    })()
  }
  return (
    <div className="setup-surface" data-glass-opaque="">
      <div className="setup-card">
        <div className="setup-heading">
          <h1>{t.t('onboarding.headerTitle')}</h1>
          <p>{t.t('onboarding.headerDesc')}</p>
        </div>
        <div className="setup-body">
          {failed && (
            <p role="alert" className="setup-error">
              {failed}{' '}
              <Button onClick={reload} size="xs" variant="text">
                {t.t('common.retry')}
              </Button>
            </p>
          )}
          {flow.step === 'picker' && (
            <Picker
              accounts={accounts ?? []}
              connect={setSignIn}
              openKey={openKey}
              onLater={later}
              onToggle={toggle}
              showAll={flow.showAll}
              t={t}
            />
          )}
          {flow.step === 'key' && (
            <KeyForm
              dispatch={dispatch}
              flow={flow}
              options={options}
              onBack={() => dispatch({ type: 'back', showAll: showAll() })}
              onLater={later}
              onSave={save}
              onNous={nous && !flow.saving ? () => setSignIn(nous) : null}
              services={services}
            />
          )}
          {signIn && (
            <ProviderLogin
              account={signIn}
              profile={profile}
              reuse
              onUseKey={() => {
                setSignIn(null)
                if (flow.step === 'picker') openKey()
              }}
              onClose={() => {
                setSignIn(null)
                reload()
              }}
              onDone={() => {
                setSignIn(null)
                void services.models.load(profile)
              }}
            />
          )}
        </div>
      </div>
    </div>
  )
}

export const SetupLayer = () => {
  const services = useServices()
  const { backends, models, kv } = services
  const [skipped, setSkipped] = useState(() => kv.get(SKIPPED_KEY) === '1')
  // The runtime check's answer for the catalog it was asked about: null until it answers.
  const [needsSetup, setNeedsSetup] = useState<{
    readonly catalog: unknown
    readonly needed: boolean
  } | null>(null)
  const catalog = useStore(models.state, state => state.value)
  const checking = !skipped && catalog !== null && needsRouteCheck(catalog)
  useEffect(() => {
    if (!checking) return
    let active = true
    void backends
      .client()
      .then(client => client.call('setup.runtime_check', {}))
      .then(
        result => active && setNeedsSetup({ catalog, needed: !result.choice }),
        // Transport failure is not evidence that a user lost their credentials.
        () => undefined,
      )
    return () => {
      active = false
    }
  }, [backends, checking, catalog])
  const shown = checking && needsSetup?.catalog === catalog && needsSetup.needed
  // What the setup-sensitive guidance waits on (the usage-stats offer, the first launch's splash).
  const phase =
    catalog === null
      ? 'unknown'
      : !checking
        ? 'settled'
        : needsSetup?.catalog !== catalog
          ? 'unknown'
          : shown
            ? 'shown'
            : 'settled'
  useEffect(() => services.setupPhase.set(phase), [phase, services.setupPhase])
  const later = () => {
    kv.set(SKIPPED_KEY, '1')
    setSkipped(true)
  }
  return shown ? (
    <Card key={JSON.stringify([backends.connection, backends.home()])} services={services} later={later} />
  ) : null
}
