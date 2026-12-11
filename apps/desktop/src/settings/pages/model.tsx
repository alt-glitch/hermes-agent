/**
 * Model: the provider and model new chats start with (applied with `models.set_default`), the
 * fallback chain (`fallback_providers`), the reasoning effort and the context-window override.
 * Choosing a provider or model is a draft until Apply, so a half-made choice never reaches the
 * config; the draft resets when the catalog changes underneath it.
 */

import type { ModelCatalog } from '@hermes/wire'
import { IconPlus } from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, LinkRow, Note, Section } from '../blocks'
import { Choice, NumberBox } from '../controls'
import { fieldDescription, fieldLabel, useConfigValue } from '../fields'
import { SettingRow } from '../row'
import { AppliesTo } from '../scope'
import { settingsRoute } from '../tabs'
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

const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'] as const

const effortLabel = (effort: string): string =>
  effort === 'xhigh' ? 'Extra high' : effort.charAt(0).toUpperCase() + effort.slice(1)

interface Draft {
  readonly provider: string
  readonly model: string
}

const useMainModel = () => {
  const { models } = useServices()
  const catalog = useStore(models.state, state => state.value)
  const current = catalog?.current ?? null
  const [draft, setDraft] = useState<Draft | null>(null)
  useEffect(() => setDraft(null), [catalog])
  const provider = draft?.provider ?? current?.provider ?? ''
  const model = draft?.model ?? current?.model ?? ''
  return { catalog, current, provider, model, setDraft }
}

const providerOptions = (catalog: ModelCatalog | null) =>
  (catalog?.providers ?? []).map(entry => ({ value: entry.id, label: entry.name }))

const modelOptions = (catalog: ModelCatalog | null, provider: string) =>
  (catalog?.providers.find(entry => entry.id === provider)?.models ?? []).map(entry => ({
    value: entry.id,
    label: entry.name,
  }))

const MainModelRows = () => {
  const { t, backends, models } = useServices()
  const { catalog, current, provider, model, setDraft } = useMainModel()
  const changed = current === null || current.provider !== provider || current.model !== model
  const apply = async () => {
    if (provider === '' || model === '') return
    const client = await backends.client()
    const next = await client.call('models.set_default', { choice: { provider, model } })
    models.push(backends.home(), next)
  }
  return (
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
          />
        }
        label={t.t('settings.model.model')}
      />
      <div className="s-actions">
        <Button onClick={() => void apply()} tone="primary" disabled={!changed && current === null}>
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
          options={EFFORTS.map(effort => ({ value: effort, label: effortLabel(effort) }))}
          value={typeof value === 'string' && value !== '' ? value : 'medium'}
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

const useFallbacks = (): readonly string[] => {
  const { value } = useConfigValue('fallback_providers')
  return Array.isArray(value) ? value.filter((entry): entry is string => typeof entry === 'string') : []
}

const PortalModel = () => {
  const { t, navigate } = useServices()
  const fallbacks = useFallbacks()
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
          aside={
            <span className="s-muted">
              {fallbacks.length === 0 ? t.t('settings.config.none') : fallbacks.length}
            </span>
          }
          description={t.t('features.settingsPages.model.fallbacksDesc')}
          title={t.t('features.settingsPages.model.fallbacks')}
        >
          <Card>
            {fallbacks.length === 0 && <div className="s-empty">{t.t('settings.model.fallbackEmpty')}</div>}
            <button className="s-add-row" type="button">
              <IconPlus aria-hidden size={16} />
              <span>{t.t('settings.model.fallbackAdd')}</span>
            </button>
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
  const fallbacks = useFallbacks()
  const fallbackField = { kind: 'list', key: 'fallback_providers' } as const
  return (
    <>
      <AppliesTo />
      <div className="s-stack">
        <Note>{t.t('settings.model.appliesDesc')}</Note>
        <div className="sc-rows">
          <MainModelRows />
        </div>
        <Note>{t.t('settings.model.defaultsLabel')}</Note>
        <div className="sc-rows">
          <ReasoningRow described={false} />
          <ContextRow />
        </div>
        <div className="s-fallbacks">
          <div className="s-row-copy">
            <div className="s-row-title">
              <span>{fieldLabel(t, fallbackField)}</span>
            </div>
            <div className="s-row-desc">{fieldDescription(t, fallbackField)}</div>
          </div>
          {fallbacks.length === 0 && <Note>{t.t('settings.model.fallbackEmpty')}</Note>}
          <button className="s-add-link" type="button">
            <IconPlus size={14} />
            <span>{t.t('settings.model.fallbackAdd')}</span>
          </button>
        </div>
      </div>
    </>
  )
}

export const ModelPage = ({ page, shell }: PageViewProps) => {
  if (page !== null && page !== 'main') return null
  return shell === 'portal' ? <PortalModel /> : <ClassicModel />
}
