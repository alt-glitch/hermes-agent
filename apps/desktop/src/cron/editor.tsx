/**
 * Create or edit a scheduled job (main's cron editor; the portal names it a routine). A blueprint
 * fills the fields; the user changes what they like and saves through `cron.save`. The dialog stays
 * open while the write runs and shows the server's refusal in place.
 */

import type { CronJob, ModelChoice, SaveCronJob } from '@hermes/wire'
import { useEffect, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { usePageRead } from '../overlay/read'
import { BLUEPRINTS, FREQUENCIES, frequencyOf, scheduleSummary, type Frequency } from './model'
import type { CronPage } from './store'
import './cron.css'

/** What the editor is open on. */
export type EditorTarget =
  | { readonly mode: 'closed' }
  | { readonly mode: 'create'; readonly blueprint: string | null }
  | { readonly mode: 'edit'; readonly job: CronJob }

const CUSTOM_TEMPLATE = 'custom'

interface Draft {
  readonly template: string
  readonly name: string
  readonly prompt: string
  readonly frequency: Frequency
  readonly custom: string
  readonly deliver: string
}

const draftFor = (target: EditorTarget): Draft => {
  if (target.mode === 'edit') {
    const frequency = frequencyOf(target.job.schedule)
    return {
      template: CUSTOM_TEMPLATE,
      name: target.job.name,
      prompt: target.job.prompt,
      frequency,
      custom: target.job.schedule,
      deliver: target.job.deliver,
    }
  }
  const blueprint =
    target.mode === 'create' ? BLUEPRINTS.find(item => item.key === target.blueprint) : undefined
  if (blueprint === undefined)
    return {
      template: CUSTOM_TEMPLATE,
      name: '',
      prompt: '',
      frequency: 'daily',
      custom: '',
      deliver: 'local',
    }
  return {
    template: blueprint.key,
    name: blueprint.name,
    prompt: blueprint.prompt,
    frequency: frequencyOf(blueprint.schedule),
    custom: blueprint.schedule,
    deliver: 'local',
  }
}

/** The schedule the draft names: the frequency's own expression, or what the user typed. */
const scheduleOf = (draft: Draft): string => {
  const option = FREQUENCIES.find(item => item.value === draft.frequency)
  const own = option?.expr ?? null
  // An edited or blueprint job keeps its exact time when its frequency is still the one chosen.
  if (own !== null && frequencyOf(draft.custom) === draft.frequency && draft.custom.trim() !== '')
    return draft.custom.trim()
  return own ?? draft.custom.trim()
}

const isFrequency = (value: string): value is Frequency => FREQUENCIES.some(option => option.value === value)

const choices = ['default', 'run', 'skip'] as const
type CatchUp = (typeof choices)[number]
const platforms = ['telegram', 'discord', 'slack', 'email'] as const
const sameModel = (one: ModelChoice | null, two: ModelChoice | null) =>
  one?.provider === two?.provider && one?.model === two?.model

const ModelSelect = ({
  page,
  value,
  disabled,
  change,
}: {
  readonly page: CronPage
  readonly value: ModelChoice | null
  readonly disabled: boolean
  readonly change: (value: ModelChoice | null) => void
}) => {
  const { t } = useServices()
  const { state } = usePageRead(async () => (await page.client()).call('models.list'))
  const models =
    state.value?.providers
      .filter(provider => provider.configured)
      .flatMap(provider => provider.models.map(model => ({ provider: provider.id, model: model.id }))) ?? []
  if (value && !models.some(model => sameModel(model, value))) models.unshift(value)
  return (
    <select
      className="app-dialog-input"
      disabled={disabled}
      value={models.findIndex(model => sameModel(model, value))}
      onChange={event => change(models[Number(event.currentTarget.value)] ?? null)}
    >
      <option value={-1}>{t.t('cron.modelDefault')}</option>
      {models.map((model, index) => (
        <option key={JSON.stringify(model)} value={index}>
          {model.provider} / {model.model}
        </option>
      ))}
    </select>
  )
}

export const CronEditor = ({
  page,
  target,
  onClose,
  onSave,
}: {
  readonly page: CronPage
  readonly target: EditorTarget
  readonly onClose: () => void
  /** Saves the job; resolves when the server has it, rejects with its words. */
  readonly onSave: (job: SaveCronJob) => Promise<unknown>
}) => {
  const { t } = useServices()
  const [draft, setDraft] = useState<Draft>(() => draftFor(target))
  const [busy, setBusy] = useState(false)
  const [model, setModel] = useState<ModelChoice | null>(null)
  const [catchUp, setCatchUp] = useState<CatchUp>('default')
  const [original, setOriginal] = useState<{ model: ModelChoice | null; catchUp: CatchUp }>({
    model: null,
    catchUp: 'default',
  })
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setDraft(draftFor(target))
    const saved =
      target.mode === 'edit'
        ? page.jobs.state.get().value?.options?.find(item => item.id === target.job.id)
        : null
    const current = saved?.model ?? null
    const missed = saved?.catch_up === true ? 'run' : saved?.catch_up === false ? 'skip' : 'default'
    setModel(current)
    setCatchUp(missed)
    setOriginal({ model: current, catchUp: missed })
    setError(null)
  }, [target, page])
  const edit = (change: Partial<Draft>): void => setDraft(current => ({ ...current, ...change }))
  const editing = target.mode === 'edit'
  const schedule = scheduleOf(draft)

  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault()
    if (busy || target.mode === 'closed') return
    const prompt = draft.prompt.trim()
    if (prompt === '' || schedule === '') {
      setError(
        prompt === '' && schedule === ''
          ? t.t('cron.promptScheduleRequired')
          : prompt === ''
            ? t.t('cron.promptRequired')
            : t.t('cron.scheduleRequired'),
      )
      return
    }
    setBusy(true)
    setError(null)
    try {
      await onSave({
        id: target.mode === 'edit' ? target.job.id : null,
        name: draft.name.trim(),
        schedule,
        prompt,
        deliver: draft.deliver,
        enabled: target.mode === 'edit' ? target.job.enabled : true,
        ...(sameModel(model, original.model) ? {} : model === null ? { reset_model: true } : { model }),
        ...(catchUp === original.catchUp ? {} : { catch_up: catchUp }),
      })
      onClose()
    } catch (failure) {
      setError(failure instanceof Error && failure.message !== '' ? failure.message : t.t('cron.failedSave'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogFrame
      description={editing ? t.t('cron.editDesc') : t.t('cron.createDesc')}
      onOpenChange={open => !open && !busy && onClose()}
      open={target.mode !== 'closed'}
      title={editing ? t.t('cron.editTitle') : t.t('cron.createTitle')}
    >
      <form className="cron-form" onSubmit={event => void submit(event)}>
        {!editing && (
          <label className="cron-field">
            <span className="cron-field-label">{t.t('cron.blueprints.startFrom')}</span>
            <select
              className="app-dialog-input"
              disabled={busy}
              onChange={event => {
                const key = event.currentTarget.value
                setDraft(draftFor({ mode: 'create', blueprint: key === CUSTOM_TEMPLATE ? null : key }))
              }}
              value={draft.template}
            >
              <option value={CUSTOM_TEMPLATE}>{t.t('cron.blueprints.custom')}</option>
              {BLUEPRINTS.map(blueprint => (
                <option key={blueprint.key} value={blueprint.key}>
                  {blueprint.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="cron-field">
          <span className="cron-field-label">
            {t.t('cron.nameLabel')} <span className="cron-field-optional">{t.t('cron.optional')}</span>
          </span>
          <input
            className="app-dialog-input"
            disabled={busy}
            onChange={event => edit({ name: event.currentTarget.value })}
            placeholder={t.t('cron.namePlaceholder')}
            value={draft.name}
          />
        </label>
        <label className="cron-field">
          <span className="cron-field-label">{t.t('cron.promptLabel')}</span>
          <textarea
            className="app-dialog-input cron-prompt"
            disabled={busy}
            onChange={event => edit({ prompt: event.currentTarget.value })}
            placeholder={t.t('cron.promptPlaceholder')}
            value={draft.prompt}
          />
        </label>
        <div className="cron-field-row">
          <label className="cron-field">
            <span className="cron-field-label">{t.t('cron.frequencyLabel')}</span>
            <select
              className="app-dialog-input"
              disabled={busy}
              onChange={event => {
                const value = event.currentTarget.value
                if (isFrequency(value)) edit({ frequency: value })
              }}
              value={draft.frequency}
            >
              {FREQUENCIES.map(option => (
                <option key={option.value} value={option.value}>
                  {t.t(`cron.scheduleLabels.${option.value}`)}
                </option>
              ))}
            </select>
            <span className="cron-field-hint">{scheduleSummary(schedule === '' ? '' : schedule, t)}</span>
          </label>
          <label className="cron-field">
            <span className="cron-field-label">{t.t('cron.deliverLabel')}</span>
            <select
              className="app-dialog-input"
              disabled={busy}
              onChange={event => edit({ deliver: event.currentTarget.value })}
              value={draft.deliver}
            >
              <option value="local">{t.t('cron.deliveryLabels.local')}</option>
              <option value="inbox">{t.t('inbox.title')}</option>
              {platforms.map(platform => (
                <option value={platform} key={platform}>
                  {t.t(`cron.deliveryLabels.${platform}`)}
                </option>
              ))}
              {draft.deliver !== 'local' &&
                draft.deliver !== 'inbox' &&
                !platforms.some(id => id === draft.deliver) && (
                  <option value={draft.deliver}>{draft.deliver}</option>
                )}
            </select>
          </label>
        </div>
        <label className="cron-field">
          <span className="cron-field-label">
            {t.t('cron.modelLabel')} <span className="cron-field-optional">{t.t('cron.optional')}</span>
          </span>
          {target.mode !== 'closed' && (
            <ModelSelect page={page} value={model} change={setModel} disabled={busy} />
          )}
        </label>
        <label className="cron-field">
          <span className="cron-field-label">{t.t('cron.control.catchUpLabel')}</span>
          <select
            className="app-dialog-input"
            disabled={busy}
            value={catchUp}
            onChange={event => {
              const selected = choices.find(choice => choice === event.currentTarget.value)
              if (selected) setCatchUp(selected)
            }}
          >
            {choices.map(choice => (
              <option value={choice} key={choice}>
                {t.t(`cron.control.catchUpChoices.${choice}`)}
              </option>
            ))}
          </select>
          <span className="cron-field-hint">{t.t('cron.control.catchUpHint')}</span>
        </label>
        {draft.frequency === 'custom' && (
          <label className="cron-field">
            <span className="cron-field-label">{t.t('cron.customScheduleLabel')}</span>
            <input
              className="app-dialog-input cron-mono"
              disabled={busy}
              onChange={event => edit({ custom: event.currentTarget.value })}
              placeholder={t.t('cron.customPlaceholder')}
              value={draft.custom}
            />
            <span className="cron-field-hint">{t.t('cron.customHint')}</span>
          </label>
        )}
        {error !== null && (
          <p className="app-dialog-error" role="alert">
            {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" disabled={busy} onClick={onClose} type="button">
            {t.t('common.cancel')}
          </button>
          <button className="app-dialog-button" data-variant="primary" disabled={busy} type="submit">
            {busy ? t.t('common.saving') : editing ? t.t('cron.saveChanges') : t.t('cron.createAction')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}
