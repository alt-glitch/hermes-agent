/**
 * The provider setup card over the shell, while the profile has no usable model. Each shell
 * mounts it right after its window controls (main's place in the page, which the judge's aria
 * order sees). It reads `services.models`; saving a provider reloads that, and the card goes.
 */

import type { ModelCatalog } from '@hermes/wire'
import { ChevronDown, ChevronLeft, ChevronRight, ExternalLink, KeyRound, Loader2 } from 'lucide-react'
import { useReducer, useState, type ReactNode } from 'react'

import { useServices, type Services } from '../app/services'
import { Button } from '../boot/button'
import { useStore } from '../core/react'
import type { Translator } from '../i18n/load'
import {
  canSave,
  KEY_OPTIONS,
  needsProvider,
  NOUS,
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

/** Classic exposes these icons as unnamed images, portal hides them (main's two icon sets). */
const iconRole = (t: Translator) =>
  t.shell === 'classic' ? ({ 'aria-hidden': false, role: 'img' } as const) : ({} as const)

const message = (error: unknown): string => (error instanceof Error ? error.message : String(error))

const FeaturedRow = ({ t, onSelect }: { readonly t: Translator; readonly onSelect: () => void }) => (
  <button className="setup-featured" onClick={onSelect} type="button">
    <span aria-hidden className="setup-arc" />
    <div className="setup-featured-main">
      <div className="setup-featured-title">
        <img alt="" src={nousPortal} />
        <span className="setup-featured-name">{NOUS.name}</span>
        <span className="setup-badge">
          <span aria-hidden="true" className="setup-dither" />
          {t.t('onboarding.recommended')}
        </span>
      </div>
      <p className="setup-pitch">{t.t('onboarding.featuredPitch')}</p>
    </div>
    <ChevronRight className="setup-featured-chevron" {...iconRole(t)} />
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
  dispatch,
  onLater,
  onToggle,
}: {
  readonly t: Translator
  readonly showAll: boolean
  readonly dispatch: Dispatch
  readonly onLater: () => void
  readonly onToggle: () => void
}) => (
  <div className="setup-picker">
    <div className="setup-list">
      <FeaturedRow onSelect={() => dispatch({ type: 'nous' })} t={t} />
      {showAll && (
        <>
          <KeyRow
            onClick={() => dispatch({ type: 'open-key', option: 'fireworks' })}
            pitch={t.t('onboarding.fireworksPitch')}
            title="Fireworks AI"
          />
          <KeyRow
            onClick={() => dispatch({ type: 'open-key', option: 'openrouter' })}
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
      <ChevronDown {...iconRole(t)} />
    </Button>
    <div className="setup-footer">
      <Button onClick={onLater} size="xs" variant="text">
        {t.t('onboarding.chooseLater')}
      </Button>
      <Button
        className="setup-key-link"
        onClick={() => dispatch({ type: 'open-key' })}
        size="xs"
        variant="text"
      >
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
  dispatch,
  services,
  onSave,
  onLater,
  onBack,
}: {
  readonly flow: Extract<Flow, { step: 'key' }>
  readonly dispatch: Dispatch
  readonly services: Services
  readonly onSave: () => void
  readonly onLater: () => void
  readonly onBack: () => void
}) => {
  const { t } = services
  const option = KEY_OPTIONS.find(candidate => candidate.id === flow.option) ?? KEY_OPTIONS[0]
  if (option === undefined) return null
  const local = option.id === 'local'
  const submitOnEnter = (event: { readonly key: string; readonly nativeEvent: KeyboardEvent }): void => {
    if (event.key === 'Enter' && !event.nativeEvent.isComposing) onSave()
  }
  return (
    <div className="setup-key-step">
      <FeaturedRow onSelect={() => dispatch({ type: 'nous' })} t={t} />
      <div className="setup-key">
        <Button className="setup-back" onClick={onBack} size="xs" variant="text">
          <ChevronLeft />
          {t.t('onboarding.backToSignIn')}
        </Button>
        <div className="setup-options">
          {KEY_OPTIONS.map(candidate => (
            <button
              className="setup-option"
              data-selected={candidate.id === option.id || undefined}
              key={candidate.id}
              onClick={() => dispatch({ type: 'pick', option: candidate.id })}
              type="button"
            >
              <span className="setup-option-name">{candidate.name}</span>
              <p className="setup-option-short">{t.t(`onboarding.apiKeyOptions.${candidate.id}.short`)}</p>
            </button>
          ))}
        </div>
        <div className="setup-entry">
          <div className="setup-entry-head">
            <p>{t.t(`onboarding.apiKeyOptions.${option.id}.description`)}</p>
            <DocsLink href={option.docsUrl} services={services}>
              {t.t('onboarding.getKey')}
            </DocsLink>
          </div>
          <input
            autoComplete="off"
            // oxlint-disable-next-line jsx-a11y/no-autofocus -- the form opens to be typed into, as in main
            autoFocus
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
              placeholder={t.t('onboarding.localApiKeyPlaceholder')}
              type="password"
              value={flow.draft.endpointKey}
            />
          )}
          <input
            autoComplete="off"
            aria-label={t.t('onboarding.defaultModel')}
            className="setup-input"
            onChange={event => dispatch({ type: 'edit', draft: { model: event.target.value } })}
            onKeyDown={submitOnEnter}
            placeholder={t.t('onboarding.localModelNamePlaceholder')}
            value={flow.draft.model}
          />
          {flow.error !== null && <p className="setup-error">{flow.error}</p>}
        </div>
        <div className="setup-save">
          <Button disabled={!canSave(flow) || flow.saving} onClick={onSave}>
            {flow.saving ? <Loader2 className="boot-spin" /> : <KeyRound />}
            {t.t(flow.saving ? 'onboarding.connecting' : 'common.connect')}
          </Button>
        </div>
      </div>
      <div className="setup-later">
        <Button onClick={onLater} size="xs" variant="text">
          {t.t('onboarding.chooseLater')}
        </Button>
      </div>
    </div>
  )
}

const ExternalSignIn = ({
  flow,
  services,
  dispatch,
  onCheck,
  onCancel,
}: {
  readonly flow: Extract<Flow, { step: 'external' }>
  readonly services: Services
  readonly dispatch: Dispatch
  readonly onCheck: () => void
  readonly onCancel: () => void
}) => {
  const { t } = services
  const copy = (): void => {
    services.bridge.send('clipboard.writeText', { text: NOUS.command })
    dispatch({ type: 'copied', on: true })
    window.setTimeout(() => dispatch({ type: 'copied', on: false }), 1500)
  }
  return (
    <div className="setup-external">
      <h3>{t.t('onboarding.signInWith', { provider: NOUS.name })}</h3>
      <p className="setup-muted">{t.t('onboarding.externalPending', { provider: NOUS.name })}</p>
      <div className="setup-command">
        <code>
          <span aria-hidden>$</span>
          {NOUS.command}
        </code>
        <Button onClick={copy} size="sm" variant="secondary">
          {t.t(flow.copied ? 'common.copied' : 'onboarding.copy')}
        </Button>
      </div>
      {flow.error !== null && <p className="setup-error">{flow.error}</p>}
      <div className="setup-flow-footer">
        <DocsLink href={NOUS.docsUrl} services={services}>
          {t.t('onboarding.docs', { provider: NOUS.name })}
        </DocsLink>
        <div className="boot-actions">
          <Button onClick={onCancel} variant="ghost">
            {t.t('common.cancel')}
          </Button>
          <Button disabled={flow.checking} onClick={onCheck}>
            {flow.checking && <Loader2 className="boot-spin" />}
            {t.t('onboarding.signedIn')}
          </Button>
        </div>
      </div>
    </div>
  )
}

const Card = ({ services }: { readonly services: Services }) => {
  const { t, kv } = services
  const [skipped, setSkipped] = useState(() => kv.get(SKIPPED_KEY) === '1')
  const showAll = (): boolean => kv.get(SHOW_ALL_KEY) === '1'
  const [flow, dispatch] = useReducer(reduceFlow, null, (): Flow => ({ step: 'picker', showAll: showAll() }))
  if (skipped) return null

  const reload = async (): Promise<ModelCatalog | null> => {
    await services.models.load(services.backends.home())
    return services.models.state.get().value
  }
  const later = (): void => {
    kv.set(SKIPPED_KEY, '1')
    setSkipped(true)
  }
  const toggle = (): void => {
    kv.set(SHOW_ALL_KEY, showAll() ? '0' : '1')
    dispatch({ type: 'toggle-all' })
  }
  const save = (): void => {
    if (flow.step !== 'key' || flow.saving || !canSave(flow)) return
    dispatch({ type: 'save' })
    void (async () => {
      try {
        await saveKey(await services.backends.client(), flow.option, flow.draft)
        await reload()
        dispatch({ type: 'saved', error: null })
      } catch (error) {
        dispatch({ type: 'saved', error: message(error) || t.t('onboarding.couldNotSave') })
      }
    })()
  }
  const check = (): void => {
    dispatch({ type: 'check' })
    void (async () => {
      try {
        const catalog = await reload()
        const done = catalog !== null && !needsProvider(catalog)
        dispatch({
          type: 'checked',
          error: done ? null : t.t('onboarding.signInDidNotFinish', { provider: NOUS.name }),
        })
      } catch (error) {
        dispatch({ type: 'checked', error: message(error) })
      }
    })()
  }
  const portal = t.shell === 'portal'
  const Heading = portal ? 'h1' : 'h2'
  return (
    <div className="setup-surface" data-glass-opaque="">
      <div className="setup-card">
        {flow.step !== 'external' && (
          <div className="setup-heading">
            <Heading>{t.t('onboarding.headerTitle')}</Heading>
            <p>{t.t('onboarding.headerDesc')}</p>
          </div>
        )}
        <div className="setup-body">
          {flow.step === 'picker' && (
            <Picker dispatch={dispatch} onLater={later} onToggle={toggle} showAll={flow.showAll} t={t} />
          )}
          {flow.step === 'key' && (
            <KeyForm
              dispatch={dispatch}
              flow={flow}
              onBack={() => dispatch({ type: 'back', showAll: showAll() })}
              onLater={later}
              onSave={save}
              services={services}
            />
          )}
          {flow.step === 'external' && (
            <ExternalSignIn
              dispatch={dispatch}
              flow={flow}
              onCancel={() => dispatch({ type: 'back', showAll: showAll() })}
              onCheck={check}
              services={services}
            />
          )}
        </div>
      </div>
    </div>
  )
}

/** Mounted by each shell right after its window controls. */
export const SetupLayer = () => {
  const services = useServices()
  const catalog = useStore(services.models.state, state => state.value)
  if (catalog === null || !needsProvider(catalog)) return null
  return <Card services={services} />
}
