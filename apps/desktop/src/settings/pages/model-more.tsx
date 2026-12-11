/**
 * Model's other sub-pages: Auxiliary models (`auxiliary.<task>`: which provider and model each
 * helper task runs on, "auto" = the main model), Subagents (`delegation.*`) and Mixture of Agents
 * (`moa.presets`: named presets of reference models and an aggregator). Each is the scoped
 * profile's config; every edit is one `config.set` of the key it changes.
 */

import type { Json, ModelCatalog } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../../app/services'
import type { Translator } from '../../i18n/load'
import { Button } from '../blocks'
import { Choice, Toggle, type ChoiceOption } from '../controls'
import { Rows, useConfigReady, useConfigValue, type FieldDef } from '../fields'
import { AppliesTo } from '../scope'
import { useScopeCatalog } from './scope-catalog'
import './model-more.css'

type Shell = 'portal' | 'classic'

const record = (value: Json | undefined): Readonly<Record<string, Json>> =>
  value === null || typeof value !== 'object' || Array.isArray(value)
    ? {}
    : Object.fromEntries(Object.entries(value))

const text = (value: Json | undefined): string => (typeof value === 'string' ? value : '')

/** Reasoning levels, ascending (the backend's VALID_REASONING_EFFORTS after "none"). */
const EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const
type Effort = (typeof EFFORTS)[number]
const isEffort = (value: string): value is Effort => EFFORTS.some(effort => effort === value)

const effortName = (t: Translator, effort: string): string =>
  effort === 'none'
    ? `${t.t('settings.model.reasoning')} ${t.t('settings.model.reasoningOff')}`
    : isEffort(effort)
      ? t.t(`shell.modelOptions.${effort}`)
      : effort

/** The catalog's providers, plus `current` by its id when the catalog does not list it. */
const providerChoices = (catalog: ModelCatalog | null, current: string): ChoiceOption[] => {
  const listed = (catalog?.providers ?? []).map(entry => ({ value: entry.id, label: entry.name }))
  return current === '' || listed.some(option => option.value === current)
    ? listed
    : [{ value: current, label: current }, ...listed]
}

const modelChoices = (catalog: ModelCatalog | null, provider: string, current: string): ChoiceOption[] => {
  const listed = (catalog?.providers.find(entry => entry.id === provider)?.models ?? []).map(entry => ({
    value: entry.id,
    label: entry.name,
  }))
  return current === '' || listed.some(option => option.value === current)
    ? listed
    : [{ value: current, label: current }, ...listed]
}

// ---- Auxiliary models ----

/** The helper tasks, in the order the backend serves them (`auxiliary.*`). */
const AUX_TASKS = [
  'vision',
  'compression',
  'approval',
  'mcp',
  'title_generation',
  'review',
  'voice_chat',
  'triage_specifier',
  'kanban_decomposer',
  'profile_describer',
  'curator',
] as const
type AuxTask = (typeof AUX_TASKS)[number]

interface Route {
  readonly provider: string
  readonly model: string
}

const AuxRow = ({
  task,
  catalog,
  main,
}: {
  readonly task: AuxTask
  readonly catalog: ModelCatalog | null
  readonly main: Route | null
}) => {
  const { t } = useServices()
  const { value, set } = useConfigValue(`auxiliary.${task}`)
  const slot = record(value)
  const provider = text(slot['provider'])
  const model = text(slot['model'])
  const effort = text(slot['reasoning_effort'])
  const auto = provider === '' || provider === 'auto'
  const [draft, setDraft] = useState<Route | null>(null)
  const assign = (route: Route) => set({ ...slot, provider: route.provider, model: route.model })
  const label = t.t(`settings.model.tasks.${task}.label`)
  const route = auto
    ? t.t('settings.model.autoUseMain')
    : `${provider} · ${model === '' ? t.t('settings.model.providerDefault') : model}`
  return (
    <div className="s-aux-row">
      <div className="s-aux-head">
        <div className="s-aux-copy">
          <div className="s-aux-title">
            <span>{label}</span>
            <span className="s-pill">{t.t(`settings.model.tasks.${task}.hint`)}</span>
          </div>
          <div className="s-aux-route">
            {route}
            {effort !== '' && <span className="s-muted">{` · ${effortName(t, effort)}`}</span>}
          </div>
        </div>
        {draft === null && (
          <div className="s-aux-actions">
            <button
              className="s-text-button"
              disabled={main === null}
              onClick={() => main !== null && assign(main)}
              type="button"
            >
              {t.t('settings.model.setToMain')}
            </button>
            <button
              className="s-text-button"
              data-strong
              disabled={(catalog?.providers.length ?? 0) === 0}
              onClick={() => setDraft(auto ? (main ?? { provider: '', model: '' }) : { provider, model })}
              type="button"
            >
              {t.t('settings.model.change')}
            </button>
          </div>
        )}
      </div>
      {draft !== null && (
        <div className="s-aux-edit">
          <Choice
            label={`${label} provider`}
            onChange={next => setDraft({ provider: next, model: '' })}
            options={providerChoices(catalog, draft.provider)}
            placeholder={t.t('settings.model.provider')}
            value={draft.provider}
          />
          <Choice
            label={`${label} model`}
            onChange={next => setDraft({ ...draft, model: next })}
            options={modelChoices(catalog, draft.provider, draft.model)}
            placeholder={t.t('settings.model.model')}
            value={draft.model}
          />
          <Button
            disabled={draft.provider === '' || draft.model === ''}
            onClick={() => {
              assign(draft)
              setDraft(null)
            }}
            size="sm"
            tone="primary"
          >
            {t.t('common.apply')}
          </Button>
          <Button onClick={() => setDraft(null)} size="sm" tone="ghost">
            {t.t('common.cancel')}
          </Button>
        </div>
      )}
    </div>
  )
}

const Auxiliary = () => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog()
  const main = catalog?.current ?? null
  const { value, set } = useConfigValue('auxiliary')
  const ready = useConfigReady()
  // Back to "auto" (the main model) for every task, keeping each task's other settings.
  const resetAll = () => {
    const all = record(value)
    set({
      ...all,
      ...Object.fromEntries(
        AUX_TASKS.map(task => [task, { ...record(all[task]), provider: 'auto', model: '', base_url: '' }]),
      ),
    })
  }
  if (!ready) return null
  return (
    <div className="s-aux">
      <div className="s-aux-reset">
        <button
          className="s-text-button"
          data-strong
          disabled={main === null}
          onClick={resetAll}
          type="button"
        >
          {t.t('settings.model.resetAllToMain')}
        </button>
      </div>
      <p className="s-note s-aux-desc">{t.t('settings.model.auxiliaryDesc')}</p>
      <div className="s-aux-list">
        {AUX_TASKS.map(task => (
          <AuxRow catalog={catalog} key={task} main={main} task={task} />
        ))}
      </div>
    </div>
  )
}

// ---- Subagents ----

/** Main's backend schema line for the subagents' effort (not in the catalog). */
const DELEGATION_EFFORT_DESC = 'Reasoning effort for delegated subagents'

const DelegationProvider = () => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog()
  const { value, set } = useConfigValue('delegation.provider')
  const provider = text(value)
  const label = t.t('settings.model.subagents.providerLabel')
  return (
    <div className="s-row">
      <div className="s-row-copy">
        <div className="s-row-title">
          <span>{label}</span>
        </div>
      </div>
      <div className="s-row-control">
        <Choice
          label={label}
          onChange={set}
          options={[
            { value: '', label: t.t('settings.model.subagents.inherit') },
            ...providerChoices(catalog, provider),
          ]}
          value={provider}
        />
      </div>
    </div>
  )
}

const DELEGATION_ROWS: readonly FieldDef[] = [
  { kind: 'text', key: 'delegation.max_iterations', description: null },
  { kind: 'number', key: 'delegation.max_concurrent_children', description: null },
  { kind: 'number', key: 'delegation.child_timeout_seconds', description: null },
  {
    kind: 'select',
    key: 'delegation.reasoning_effort',
    description: { literal: DELEGATION_EFFORT_DESC },
    options: [{ value: '', label: 'settings.config.noneParen' }, ...EFFORTS.map(value => ({ value }))],
  },
]

const Delegation = ({ shell }: { readonly shell: Shell }) => (
  <div className={shell === 'portal' ? 's-card' : 'sc-rows'}>
    {useConfigReady() && <DelegationProvider />}
    <Rows rows={DELEGATION_ROWS} />
  </div>
)

// ---- Mixture of Agents ----

interface MoaRoute {
  readonly provider: string
  readonly model: string
  readonly enabled: boolean
  /** The entry's other keys, written back unchanged. */
  readonly rest: Readonly<Record<string, Json>>
}

interface Preset {
  readonly references: readonly MoaRoute[]
  readonly aggregator: MoaRoute
  readonly enabled: boolean
  readonly rest: Readonly<Record<string, Json>>
}

const parseRoute = (value: Json | undefined): MoaRoute => {
  const { provider, model, enabled, ...rest } = record(value)
  return { provider: text(provider), model: text(model), enabled: enabled !== false, rest }
}

const parsePreset = (value: Json | undefined): Preset => {
  const { reference_models: references, aggregator, enabled, ...rest } = record(value)
  return {
    references: Array.isArray(references) ? references.map(parseRoute) : [],
    aggregator: parseRoute(aggregator),
    enabled: enabled !== false,
    rest,
  }
}

const routeJson = (route: MoaRoute, keepEnabled: boolean): Json => ({
  ...route.rest,
  provider: route.provider,
  model: route.model,
  ...(keepEnabled && !route.enabled ? { enabled: false } : {}),
})

const presetJson = (preset: Preset): Json => ({
  ...preset.rest,
  reference_models: preset.references.map(route => routeJson(route, true)),
  aggregator: routeJson(preset.aggregator, false),
  enabled: preset.enabled,
})

const routeLine = (route: MoaRoute) => `${route.provider} · ${route.model}`

const RoutePickers = ({
  route,
  catalog,
  onChange,
}: {
  readonly route: MoaRoute
  readonly catalog: ModelCatalog | null
  readonly onChange: (next: MoaRoute) => void
}) => (
  <div className="s-moa-pickers">
    <Choice
      onChange={provider => onChange({ ...route, provider, model: '' })}
      options={providerChoices(catalog, route.provider)}
      value={route.provider}
    />
    <Choice
      onChange={model => onChange({ ...route, model })}
      options={modelChoices(catalog, route.provider, route.model)}
      value={route.model}
    />
  </div>
)

const Moa = () => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog()
  const presetsValue = useConfigValue('moa.presets')
  const defaultValue = useConfigValue('moa.default_preset')
  const ready = useConfigReady()
  const presets = record(presetsValue.value)
  const names = Object.keys(presets)
  const preferred = text(defaultValue.value)
  const [picked, setPicked] = useState<string | null>(null)
  const [fresh, setFresh] = useState('')
  if (!ready) return null
  const name =
    picked !== null && names.includes(picked) ? picked : names.includes(preferred) ? preferred : names[0]
  const write = (next: Readonly<Record<string, Json>>) => presetsValue.set(next)
  const intro = <p className="s-note">{t.t('settings.model.moaDescription')}</p>
  if (name === undefined) return intro
  const preset = parsePreset(presets[name])
  const save = (next: Preset) => write({ ...presets, [name]: presetJson(next) })
  const setReference = (index: number, next: MoaRoute | null) =>
    save({
      ...preset,
      references:
        next === null
          ? preset.references.filter((_, at) => at !== index)
          : preset.references.map((route, at) => (at === index ? next : route)),
    })
  const freshName = fresh.trim()
  return (
    <div className="s-moa">
      {intro}
      <div className="s-moa-bar">
        <Choice onChange={setPicked} options={names.map(value => ({ value, label: value }))} value={name} />
        <label className="s-moa-enabled">
          <span>{t.t('settings.model.moaEnabled')}</span>
          <Toggle
            checked={preset.enabled}
            label={t.t('settings.model.moaEnabled')}
            onChange={enabled => save({ ...preset, enabled })}
          />
        </label>
        <Button onClick={() => defaultValue.set(name)} size="sm">
          {t.t('settings.model.moaSetDefault')}
        </Button>
        <Button
          disabled={names.length < 2 || name === preferred}
          onClick={() => {
            const { [name]: _gone, ...others } = presets
            write(others)
            setPicked(null)
          }}
          size="sm"
        >
          {t.t('common.delete')}
        </Button>
        <input
          aria-label={t.t('settings.model.moaNewPresetPlaceholder')}
          className="s-input s-moa-new"
          onChange={event => setFresh(event.target.value)}
          placeholder={t.t('settings.model.moaNewPresetPlaceholder')}
          value={fresh}
        />
        <Button
          disabled={freshName === '' || names.includes(freshName)}
          onClick={() => {
            write({ ...presets, [freshName]: presetJson({ ...preset, rest: {} }) })
            setPicked(freshName)
            setFresh('')
          }}
          size="sm"
        >
          {t.t('settings.model.moaAddPreset')}
        </Button>
      </div>
      <div className="s-moa-default">{`${t.t('settings.model.moaDefault')} ${preferred}`}</div>
      {preset.references.map((route, index) => (
        <div className="s-moa-route" key={index}>
          <div className="s-moa-route-head">
            <span className="s-moa-route-title">
              {t.t('settings.model.moaReferenceTitle', { index: index + 1 })}
            </span>
            <span className="s-muted">{t.t('settings.model.moaReferenceHint')}</span>
            <span className="s-moa-route-line">{routeLine(route)}</span>
          </div>
          <div className="s-moa-route-controls">
            <RoutePickers catalog={catalog} onChange={next => setReference(index, next)} route={route} />
            <Button onClick={() => setReference(index, null)} size="sm" tone="ghost">
              {t.t('common.remove')}
            </Button>
            <Toggle
              checked={route.enabled}
              label={t.t('settings.model.moaReferenceToggle', {
                enabled: String(route.enabled),
                index: index + 1,
              })}
              onChange={enabled => setReference(index, { ...route, enabled })}
            />
          </div>
        </div>
      ))}
      <div>
        <Button
          onClick={() =>
            save({
              ...preset,
              references: [...preset.references, { provider: '', model: '', enabled: true, rest: {} }],
            })
          }
          size="sm"
          tone="ghost"
        >
          {t.t('settings.model.moaAddReference')}
        </Button>
      </div>
      <div className="s-moa-route">
        <div className="s-moa-route-head">
          <span className="s-moa-route-title">{t.t('settings.model.moaAggregator')}</span>
          <span className="s-muted">{t.t('settings.model.moaAggregatorBilled')}</span>
          <span className="s-moa-route-line">{routeLine(preset.aggregator)}</span>
        </div>
        <RoutePickers
          catalog={catalog}
          onChange={aggregator => save({ ...preset, aggregator })}
          route={preset.aggregator}
        />
      </div>
    </div>
  )
}

/** The sub-page `page` of Model other than the main model, or null for the main model. */
export const ModelSubpage = ({ page, shell }: { readonly page: string; readonly shell: Shell }) => {
  switch (page) {
    case 'auxiliary':
      return (
        <>
          <AppliesTo />
          <Auxiliary />
        </>
      )
    case 'delegation':
      return (
        <>
          <AppliesTo />
          <Delegation shell={shell} />
        </>
      )
    case 'moa':
      return (
        <>
          <AppliesTo />
          <Moa />
        </>
      )
    default:
      return null
  }
}
