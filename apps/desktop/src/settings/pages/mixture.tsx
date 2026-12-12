/** Apply a complete MoA preset. The gateway keeps any private fields on each unchanged slot. */
import { isJsonObject, type Json, type ModelCatalog } from '@hermes/wire'
import { useState } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Button, Card, Section } from '../blocks'
import { Choice, Toggle } from '../controls'
import { FieldRow, useConfigValue } from '../fields'
import { SettingRow } from '../row'
import { useScopeCatalog } from './model-catalog'
import { fromConfig, RouteFields, useRouteSave, type RouteChoice } from './model-routes'

interface Slot extends RouteChoice {
  readonly enabled: boolean
  readonly original: number | null
}

const slot = (value: Json | undefined, original: number | null = null): Slot => ({
  ...fromConfig(value),
  enabled: !isJsonObject(value) || value['enabled'] !== false,
  original,
})
const valid = ({ provider, model }: Slot) =>
  !!provider.trim() && provider.trim().toLowerCase() !== 'moa' && !!model.trim()

// This is the provider connection state, not a prediction about the slot.
// A saved model can remain visible after its provider loses credentials.
const disconnected = (catalog: ModelCatalog | null, provider: string) => {
  const id = provider.trim().toLowerCase()
  if (!id || id === 'custom') return false
  const row = catalog?.providers.find(item =>
    [item.id, item.name, ...item.aliases].some(name => name.toLowerCase() === id),
  )
  if (!row || row.configured || row.credential?.state === 'cooling') return false
  return row.auth_type === 'api_key' || row.auth_type.startsWith('oauth')
}

const Preset = ({
  name,
  saved,
  catalog,
  names,
  current,
  pick,
}: {
  readonly name: string
  readonly saved: Json | undefined
  readonly catalog: ModelCatalog | null
  readonly names: readonly string[]
  readonly current: string
  readonly pick: (next: string) => void
}) => {
  const { t, look, navigate, backends, settings } = useServices()
  const portal = useStore(look, value => value.shell === 'portal')
  const profile = useStore(settings.scope)
  const source = isJsonObject(saved) ? saved : {}
  const input = source['reference_models']
  const { busy, failed, commit } = useRouteSave()
  const [enabled, setEnabled] = useState(source['enabled'] !== false)
  const original = Array.isArray(input) ? input.map((item, i) => slot(item, i)) : [slot(undefined)]
  const [references, setReferences] = useState<readonly Slot[]>(original)
  const [aggregator, setAggregator] = useState(() => slot(source['aggregator']))
  const dirty =
    enabled !== (source['enabled'] !== false) ||
    JSON.stringify([references, aggregator]) !== JSON.stringify([original, slot(source['aggregator'])])
  const [create, setCreate] = useState('')
  const [remove, setRemove] = useState(false)
  const save = async (action: 'save' | 'default' | 'create' | 'delete') => {
    const next = action === 'create' ? create.trim() : name
    const done = await commit((client, revision) =>
      client.call('models.preset', {
        name: next,
        revision,
        enabled,
        remove: action === 'delete',
        make_default: action === 'default',
        references:
          action === 'create' ? references.map(value => ({ ...value, original: null })) : references,
        aggregator,
      }),
    )
    if (done) pick(action === 'delete' ? '' : next)
    return done
  }
  const disabled =
    busy || !valid(aggregator) || !references.some(item => item.enabled) || !references.every(valid)
  const openProviders = async () => {
    if (dirty && !(await save('save'))) return
    navigate({
      kind: 'page',
      page: 'settings',
      query: { tab: 'providers', agentProfile: profile, connection: backends.connection },
    })
  }
  const status = (provider: string) =>
    portal && disconnected(catalog, provider) ? (
      <>
        <span className="s-pill">{t.t('settings.model.moaNotConnected')}</span>{' '}
        <button
          type="button"
          className="s-text-button"
          disabled={busy || (dirty && disabled)}
          onClick={() => void openProviders()}
        >
          {dirty && t.t('common.apply') + ' · '}
          {t.t('settings.model.moaOpenProviders')}
        </button>
      </>
    ) : null
  const update = (index: number, row: Slot) =>
    setReferences(references.map((item, i) => (i === index ? row : item)))
  const title = t.t('settings.model.moaEnabled')
  const actor = t.t('settings.model.moaAggregator')
  return (
    <div className="s-preset">
      <Card>
        <SettingRow
          label={title}
          description={t.t('settings.model.moaDefault') + ' ' + current}
          control={<Toggle label={title} checked={enabled} onChange={setEnabled} />}
        />
        {references.map((value, index) => {
          const label = t.t('settings.model.moaReferenceTitle', { index: index + 1 })
          return (
            <div className="s-route" data-ref={index} key={index}>
              <SettingRow
                label={label}
                description={t.t('settings.model.moaReferenceHint')}
                status={status(value.provider)}
                control={
                  <div className="s-route-inputs">
                    <Toggle
                      label={t.t('settings.model.moaReferenceToggle', {
                        enabled: String(value.enabled),
                        index: index + 1,
                      })}
                      checked={value.enabled}
                      onChange={checked => update(index, { ...value, enabled: checked })}
                    />
                    <Button
                      size="sm"
                      disabled={busy || references.length <= 1}
                      onClick={() => setReferences(references.filter((_, i) => i !== index))}
                    >
                      {t.t('common.remove')}
                    </Button>
                  </div>
                }
              />
              <RouteFields
                preset
                value={value}
                title={label}
                catalog={catalog}
                change={next => update(index, { ...value, ...next })}
              />
            </div>
          )
        })}
        <div className="s-actions">
          <Button size="sm" onClick={() => setReferences([...references, slot(undefined)])}>
            {t.t('settings.model.moaAddReference')}
          </Button>
        </div>
        <div className="s-route" data-aggregator>
          <SettingRow
            label={actor}
            status={status(aggregator.provider)}
            description={t.t('settings.model.moaAggregatorBilled')}
            control={null}
          />
          <RouteFields
            preset
            value={aggregator}
            title={actor}
            catalog={catalog}
            change={next => setAggregator({ ...aggregator, ...next })}
          />
        </div>
        <div className="s-actions">
          <Button size="sm" disabled={busy || names.length < 2} onClick={() => setRemove(true)}>
            {t.t('common.remove')}
          </Button>
          <Button size="sm" disabled={disabled || name === current} onClick={() => void save('default')}>
            {t.t('settings.model.moaSetDefault')}
          </Button>
          <Button size="sm" tone="primary" disabled={disabled} onClick={() => void save('save')}>
            {t.t('common.apply')}
          </Button>
        </div>
        {remove && (
          <div className="s-actions" role="alert">
            <span>
              {t.t('common.remove')} “{name}”?
            </span>
            <Button disabled={busy} onClick={() => setRemove(false)}>
              {t.t('common.cancel')}
            </Button>
            <Button disabled={busy} onClick={() => void save('delete')}>
              {t.t('common.remove')}
            </Button>
          </div>
        )}
        <div className="s-route-inputs">
          <input
            className="s-input"
            aria-label={t.t('settings.model.moaNewPresetPlaceholder')}
            placeholder={t.t('settings.model.moaNewPresetPlaceholder')}
            value={create}
            onChange={event => setCreate(event.target.value)}
          />
          <Button
            disabled={disabled || !create.trim() || names.includes(create.trim())}
            onClick={() => void save('create')}
          >
            {t.t('settings.model.moaAddPreset')}
          </Button>
        </div>
        {failed && <p role="alert">{failed}</p>}
      </Card>
    </div>
  )
}

export const Mixture = () => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog('fresh')
  const { value } = useConfigValue('moa.presets')
  const presets = isJsonObject(value) ? value : {}
  const names = Object.keys(presets)
  const current = String(useConfigValue('moa.default_preset').value ?? '')
  const [picked, pick] = useState('')
  const selected = names.includes(picked)
    ? picked
    : names.includes(current)
      ? current
      : (names[0] ?? 'default')
  const label = t.t('settings.model.moaPreset')
  return (
    <Section
      title={t.t('settings.model.moaTitle')}
      description={t.t('settings.model.moaDescription')}
      aside={
        <Choice
          label={label}
          value={selected}
          options={names.map(name => ({ label: name, value: name }))}
          onChange={pick}
        />
      }
    >
      <Preset
        key={JSON.stringify([selected, presets[selected]])}
        name={selected}
        saved={presets[selected]}
        catalog={catalog}
        names={names}
        current={current}
        pick={pick}
      />
      <FieldRow field={{ kind: 'switch', key: 'moa.save_traces' }} />
      <FieldRow
        field={{
          kind: 'select',
          key: 'moa.privacy_filter',
          options: [{ value: '', label: 'settings.config.none' }, { value: 'display' }, { value: 'full' }],
        }}
      />
    </Section>
  )
}
