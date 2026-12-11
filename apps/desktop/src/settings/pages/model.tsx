/**
 * Model: the provider and model new chats start with (applied with `models.set_default`), the
 * fallback chain (`fallback_providers`), the reasoning effort and the context-window override.
 * Choosing a provider or model is a draft until Apply, so a half-made choice never reaches the
 * config; the draft resets when the catalog changes underneath it.
 */

import type { ModelCatalog } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, LinkRow, Section } from '../blocks'
import { Choice, NumberBox } from '../controls'
import { fieldDescription, fieldLabel, useConfigValue } from '../fields'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'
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
  moaValue: 'preset default',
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

/** The scoped profile's model catalog: the window's own when it is the home profile, else read
 *  from that profile's server (and re-read after an Apply there). */
const useScopeCatalog = (): [ModelCatalog | null, (next: ModelCatalog) => void] => {
  const { models, backends, settings } = useServices()
  const scope = useStore(settings.scope)
  const home = backends.home()
  const own = useStore(models.state, state => state.value)
  const [other, setOther] = useState<ModelCatalog | null>(null)
  useEffect(() => {
    setOther(null)
    if (scope === home) return
    let live = true
    void backends
      .client(scope)
      .then(client => client.call('models.list'))
      .then(
        next => live && setOther(next),
        () => undefined,
      )
    return () => {
      live = false
    }
  }, [backends, home, scope])
  const update = (next: ModelCatalog): void => (scope === home ? models.push(home, next) : setOther(next))
  return [scope === home ? own : other, update]
}

const useMainModel = () => {
  const [catalog, update] = useScopeCatalog()
  const current = catalog?.current ?? null
  const [draft, setDraft] = useState<Draft | null>(null)
  useEffect(() => setDraft(null), [catalog])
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
  const { t, backends, settings } = useServices()
  const scope = useStore(settings.scope)
  const { catalog, provider, model, setDraft, update } = useMainModel()
  const apply = async () => {
    if (provider === '' || model === '') return
    const client = await backends.client(scope)
    update(await client.call('models.set_default', { choice: { provider, model } }))
  }
  const rows = (
    <>
      <SettingRow
        control={
          <Choice
            label={t.t('settings.model.provider')}
            onChange={next =>
              setDraft({ provider: next, model: modelOptions(catalog, next)[0]?.value ?? '' })
            }
            options={providerOptions(catalog)}
            value={provider}
            width="wide"
          />
        }
        label={t.t('settings.model.provider')}
      />
      <SettingRow
        control={
          <Choice
            label={t.t('settings.model.model')}
            onChange={next => setDraft({ provider, model: next })}
            options={modelOptions(catalog, provider)}
            value={model}
            width="wide"
          />
        }
        label={t.t('settings.model.model')}
      />
    </>
  )
  return (
    <>
      {grouped ? <div className="sc-rows">{rows}</div> : rows}
      <div className="s-actions s-apply-row">
        <Button
          disabled={provider === '' || model === ''}
          onClick={() => void apply()}
          size="sm"
          tone="primary"
        >
          {t.t('common.apply')}
        </Button>
      </div>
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
  const { value, set } = useConfigValue(field.key)
  return (
    <SettingRow
      control={
        <NumberBox
          onCommit={next => set(next === null || next === 0 ? null : next)}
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
  return (
    <>
      <AppliesTo />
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
              value={COPY.auxiliaryValue}
            />
            <LinkRow
              description={COPY.subagentsDesc}
              label={t.t('settings.subpages.advancedDelegation')}
              onClick={() => navigate(settingsRoute('config:model', 'delegation'))}
              value={COPY.subagentsValue}
            />
            <LinkRow
              description={COPY.moaDesc}
              label={t.t('settings.subpages.modelMoa')}
              onClick={() => navigate(settingsRoute('config:model', 'moa'))}
              value={COPY.moaValue}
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
      <AppliesTo />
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
  if (page !== null && page !== 'main') return null
  return shell === 'portal' ? <PortalModel /> : <ClassicModel />
}
