/**
 * Model: the provider and model new chats start with (applied with `models.set_default`), the
 * fallback chain (`fallback_providers`), the reasoning effort and the context-window override.
 * Choosing a provider or model is a draft until Apply, so a half-made choice never reaches the
 * config; the draft resets when the catalog changes underneath it.
 */

import { isJsonObject, type ModelCatalog } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, LinkRow, Section } from '../blocks'
import { Choice, NumberBox } from '../controls'
import { fieldDescription, fieldLabel, useConfigValue } from '../fields'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'
import { ModelProvider } from './model-provider'
import { Mixture } from './mixture'
import { Auxiliary, AuxiliaryNotice, Delegation, fromConfig } from './model-routes'
import { useScopeCatalog } from './model-catalog'
import { FallbackEditor, useFallbackCount } from './fallbacks'
import type { PageViewProps } from './views'

/** Main's own English copy on this page (not in the catalog; shown as is in every language). */
const COPY = {
  reasoningDesc: 'How hard the main model thinks before responding.',
  more: 'More model settings',
  moreDesc: 'Specialized models for background tasks, delegation, and synthesis.',
  auxiliaryDesc: 'Vision, compression, web extraction, and background tasks',
  auxiliaryValue: 'Auto',
  subagentsDesc: 'Model, provider, and routing rules for delegated subagents',
  subagentsValue: 'Inherits main',
  moaDesc: 'Combine multiple reference models and an aggregator',
} as const

/** Thinking off, then Hermes' levels in ascending order (the backend's VALID_REASONING_EFFORTS). */
const EFFORTS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const

/** What the select shows for a stored value: a hand-written `false` or `disabled` is Off, and an
 *  unset value is the backend's own default. */
const effortOf = (value: unknown): string => {
  const raw = String(value ?? '')
    .trim()
    .toLowerCase()
  return raw === 'false' || raw === 'disabled' ? 'none' : raw || 'medium'
}

interface Draft {
  readonly provider: string
  readonly model: string
}

const useMainModel = () => {
  const [catalog, update] = useScopeCatalog()
  const current = catalog?.current ?? null
  const [draft, setDraft] = useState<Draft | null>(null)
  useEffect(() => setDraft(null), [current?.provider, current?.model])
  const provider = draft?.provider ?? current?.provider ?? ''
  const model = draft?.model ?? current?.model ?? ''
  return { catalog, provider, model, setDraft, update }
}

const providerOptions = (catalog: ModelCatalog | null) =>
  (catalog?.providers ?? []).map(entry => ({ value: entry.id, label: entry.name }))

const modelOptions = (catalog: ModelCatalog | null, provider: string) =>
  (catalog?.providers.find(entry => entry.id === provider)?.models ?? []).map(entry => ({
    value: entry.id,
    label: entry.name,
  }))

/** `grouped`: the classic layout, the two rows in their own column above Apply. */
const MainModelRows = ({ grouped = false }: { readonly grouped?: boolean }) => {
  const { t, backends, settings, toasts } = useServices()
  const scope = useStore(settings.scope)
  const { catalog, provider, model, setDraft, update } = useMainModel()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [manual, setManual] = useState(false)
  const [switched, setSwitched] = useState<string | null>(null)
  const selected = catalog?.providers.find(entry => entry.id === provider)
  const choices = modelOptions(catalog, provider)
  const custom = manual || !choices.length || (!!model && !choices.some(entry => entry.value === model))
  useEffect(() => {
    setManual(false)
    setError(null)
  }, [scope])
  const apply = async () => {
    const id = model.trim()
    if (!provider || !id || busy) return
    setBusy(true)
    setError(null)
    try {
      const client = await backends.client(scope)
      update(await client.call('models.set_default', { choice: { provider, model: id } }))
      await settings.config(scope).load(scope)
      if (catalog?.current?.provider !== provider) setSwitched(provider)
      setManual(false)
      toasts.show({ kind: 'success', message: t.t('settings.model.mainAppliedMessage', { model: id }) })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }
  const rows = (
    <>
      <SettingRow
        control={
          <Choice
            label={t.t('settings.model.provider')}
            onChange={next => {
              setManual(false)
              setDraft({ provider: next, model: modelOptions(catalog, next)[0]?.value ?? '' })
            }}
            options={providerOptions(catalog)}
            value={provider}
            width="wide"
          />
        }
        label={t.t('settings.model.provider')}
      />
      <SettingRow
        control={
          custom ? (
            <div className="s-route-inputs">
              <input
                className="s-input"
                aria-label={t.t('settings.model.model')}
                value={model}
                placeholder={t.t('settings.model.customModelPlaceholder')}
                onChange={event => setDraft({ provider, model: event.target.value })}
              />
              {choices.length > 0 && (
                <Button
                  size="sm"
                  onClick={() => {
                    setManual(false)
                    setDraft({ provider, model: choices[0]?.value ?? '' })
                  }}
                >
                  {t.t('settings.model.chooseFromList')}
                </Button>
              )}
            </div>
          ) : (
            <Choice
              label={t.t('settings.model.model')}
              onChange={next => {
                if (next === '__custom__') {
                  setManual(true)
                  setDraft({ provider, model: '' })
                } else setDraft({ provider, model: next })
              }}
              options={[...choices, { value: '__custom__', label: t.t('settings.model.customModel') }]}
              value={model}
              width="wide"
            />
          )
        }
        label={t.t('settings.model.model')}
      />
    </>
  )
  return (
    <>
      {grouped ? <div className="sc-rows">{rows}</div> : rows}
      <div className="s-actions s-apply-row">
        {error && <span role="alert">{error}</span>}
        {selected && !selected.configured && (
          <ModelProvider key={provider} provider={selected} profile={scope} update={update} />
        )}
        <Button
          disabled={busy || provider === '' || !model.trim()}
          onClick={() => void apply()}
          size="sm"
          tone="primary"
        >
          {t.t(busy ? 'settings.model.applying' : 'common.apply')}
        </Button>
      </div>
      {switched && <AuxiliaryNotice switched={switched} />}
    </>
  )
}

const ReasoningRow = ({ described }: { readonly described: boolean }) => {
  const { t } = useServices()
  const { value, set } = useConfigValue('agent.reasoning_effort')
  const label = t.t('settings.model.reasoning')
  return (
    <SettingRow
      control={
        <Choice
          label={label}
          onChange={set}
          options={EFFORTS.map(effort => ({
            value: effort,
            label:
              effort === 'none' ? t.t('settings.model.reasoningOff') : t.t(`shell.modelOptions.${effort}`),
          }))}
          value={effortOf(value)}
          width="min"
        />
      }
      description={described ? COPY.reasoningDesc : undefined}
      label={label}
    />
  )
}

const ContextRow = () => {
  const { t } = useServices()
  const field = { kind: 'number', key: 'model_context_length' } as const
  const { value, set } = useConfigValue('model.context_length')
  return (
    <SettingRow
      control={
        <NumberBox
          onCommit={next => set(next === null || next <= 0 ? null : Math.round(next))}
          placeholder={t.t('settings.config.notSet')}
          value={typeof value === 'number' && value !== 0 ? value : null}
        />
      }
      description={fieldDescription(t, field)}
      label={fieldLabel(t, field)}
    />
  )
}

const PortalModel = () => {
  const { t, navigate } = useServices()
  const fallbacks = useFallbackCount()
  const auxiliary = useConfigValue('auxiliary').value
  const pins = isJsonObject(auxiliary)
    ? Object.values(auxiliary).filter(value => {
        const route = fromConfig(value)
        return (
          !!route.model ||
          (!!route.provider && route.provider !== 'auto') ||
          (isJsonObject(value) && !!value['base_url'])
        )
      }).length
    : 0
  const delegated = useConfigValue('delegation').value
  const child = fromConfig(delegated)
  const childValue =
    isJsonObject(delegated) && delegated['base_url']
      ? t.t('settings.model.subagents.direct')
      : child.model || child.provider || COPY.subagentsValue
  const preset = useConfigValue('moa.default_preset').value
  return (
    <>
      <AppliesTo model />
      <div className="s-stack">
        <Section description={t.t('settings.model.appliesDesc')} title={t.t('settings.subpages.modelMain')}>
          <Card>
            <MainModelRows />
          </Card>
        </Section>
        <Section
          aside={<span className="s-muted">{fallbacks === 0 ? t.t('settings.config.none') : fallbacks}</span>}
          description={t.t('features.settingsPages.model.fallbacksDesc')}
          title={t.t('features.settingsPages.model.fallbacks')}
        >
          <Card>
            <FallbackEditor variant="card" />
          </Card>
        </Section>
        <Section title={t.t('settings.model.defaultsLabel')}>
          <Card>
            <ReasoningRow described />
            <ContextRow />
          </Card>
        </Section>
        <Section description={COPY.moreDesc} title={COPY.more}>
          <Card>
            <LinkRow
              description={COPY.auxiliaryDesc}
              label={t.t('settings.subpages.modelAuxiliary')}
              onClick={() => navigate(settingsRoute('config:model', 'auxiliary'))}
              value={pins ? String(pins) : COPY.auxiliaryValue}
            />
            <LinkRow
              description={COPY.subagentsDesc}
              label={t.t('settings.subpages.advancedDelegation')}
              onClick={() => navigate(settingsRoute('config:model', 'delegation'))}
              value={childValue}
            />
            <LinkRow
              description={COPY.moaDesc}
              label={t.t('settings.subpages.modelMoa')}
              onClick={() => navigate(settingsRoute('config:model', 'moa'))}
              value={'preset ' + String(preset ?? 'default')}
            />
          </Card>
        </Section>
      </div>
    </>
  )
}

const ClassicModel = () => {
  const { t } = useServices()
  const fallbackField = { kind: 'list', key: 'fallback_providers' } as const
  return (
    <>
      <AppliesTo model />
      <div className="s-model-classic">
        <section>
          <p className="s-note s-model-applies">{t.t('settings.model.appliesDesc')}</p>
          <MainModelRows grouped />
          <div className="s-model-defaults">
            <p className="s-note">{t.t('settings.model.defaultsLabel')}</p>
            <ReasoningRow described={false} />
          </div>
        </section>
        <div className="sc-rows">
          <ContextRow />
          <div className="s-fallbacks">
            <div className="s-row-copy">
              <div className="s-row-title">
                <span>{fieldLabel(t, fallbackField)}</span>
              </div>
              <div className="s-row-desc">{fieldDescription(t, fallbackField)}</div>
            </div>
            <FallbackEditor variant="inline" />
          </div>
        </div>
      </div>
    </>
  )
}

export const ModelPage = ({ page, shell }: PageViewProps) => {
  const { settings } = useServices()
  const profile = useStore(settings.scope)
  if (page === 'moa')
    return (
      <>
        <AppliesTo model />
        <Mixture key={profile} />
      </>
    )
  if (page === 'auxiliary' || page === 'delegation')
    return (
      <>
        <AppliesTo model />
        {page === 'auxiliary' ? <Auxiliary key={profile} /> : <Delegation key={profile} />}
      </>
    )
  return shell === 'portal' ? <PortalModel key={profile} /> : <ClassicModel key={profile} />
}
