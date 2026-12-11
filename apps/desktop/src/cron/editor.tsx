/**
 * Create or edit a scheduled job (main's cron editor; the portal names it a routine). A blueprint
 * fills the fields; the user changes what they like and saves through `cron.save`. The dialog stays
 * open while the write runs and shows the server's refusal in place.
 *
 * Waiting on the wire: a per-job model (`SaveCronJob` has no model, rpc) is drawn disabled.
 */

import type { CronJob, SaveCronJob } from '@hermes/wire'
import { useEffect, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { BLUEPRINTS, FREQUENCIES, frequencyOf, scheduleSummary, type Frequency } from './model'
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

export const CronEditor = ({
  target,
  onClose,
  onSave,
}: {
  readonly target: EditorTarget
  readonly onClose: () => void
  /** Saves the job; resolves when the server has it, rejects with its words. */
  readonly onSave: (job: SaveCronJob) => Promise<unknown>
}) => {
  const { t } = useServices()
  const [draft, setDraft] = useState<Draft>(() => draftFor(target))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setDraft(draftFor(target))
    setError(null)
  }, [target])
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
              {draft.deliver !== 'local' && <option value={draft.deliver}>{draft.deliver}</option>}
            </select>
          </label>
        </div>
        <label className="cron-field">
          <span className="cron-field-label">
            {t.t('cron.modelLabel')} <span className="cron-field-optional">{t.t('cron.optional')}</span>
          </span>
          <select className="app-dialog-input" disabled value="default">
            <option value="default">{t.t('cron.modelDefault')}</option>
          </select>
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
