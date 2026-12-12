/**
 * Create or edit a scheduled job (main's cron editor; the portal names it a routine). A blueprint
 * fills the fields; the user changes what they like and saves through `cron.save`. The dialog stays
 * open while the write runs and shows the server's refusal in place.
 */

import type { AutomationBlueprint, CronJob, ModelChoice, SaveCronJob } from '@hermes/wire'
import { useEffect, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { usePageRead } from '../overlay/read'
import { BlueprintFields, Destinations, valueOf } from './blueprint-fields'
import { FREQUENCIES, frequencyOf, scheduleSummary, type Frequency } from './model'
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
  return {
    template: target.mode === 'create' ? (target.blueprint ?? CUSTOM_TEMPLATE) : CUSTOM_TEMPLATE,
    name: '',
    prompt: '',
    frequency: 'daily',
    custom: '',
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
  const templates = useStore(page.templates.state)
  const blueprint = templates.value?.blueprints.find(row => row.key === draft.template)
  const [slots, setSlots] = useState<Record<string, string>>({})
  const [customized, setCustomized] = useState(false)
  const [busy, setBusy] = useState(false)
  const [model, setModel] = useState<ModelChoice | null>(null)
  const [scriptOnly, setScriptOnly] = useState(false)
  const [catchUp, setCatchUp] = useState<CatchUp>('default')
  const [original, setOriginal] = useState<{ model: ModelChoice | null; catchUp: CatchUp }>({
    model: null,
    catchUp: 'default',
  })
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setDraft(draftFor(target))
    setSlots({})
    setCustomized(false)
    const saved =
      target.mode === 'edit'
        ? page.jobs.state.get().value?.options?.find(item => item.id === target.job.id)
        : null
    const current = saved?.model ?? null
    const missed = saved?.catch_up === true ? 'run' : saved?.catch_up === false ? 'skip' : 'default'
    setScriptOnly(saved?.script_only === true)
    setModel(current)
    setCatchUp(missed)
    setOriginal({ model: current, catchUp: missed })
    setError(null)
  }, [target, page])
  const edit = (change: Partial<Draft>): void => setDraft(current => ({ ...current, ...change }))
  const editing = target.mode === 'edit'
  const schedule = scheduleOf(draft)
  const form = blueprint && !customized ? blueprint : null
  const prefill = (template: AutomationBlueprint) => {
    const input = template.prefill
    if (!input) return
    setDraft({
      template: template.key,
      name: template.title,
      prompt: input.prompt,
      frequency: frequencyOf(input.schedule),
      custom: input.schedule,
      deliver: input.deliver === 'origin' ? 'local' : input.deliver,
    })
    setCustomized(true)
  }

  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault()
    if (busy || target.mode === 'closed') return
    const prompt = draft.prompt.trim()
    const missingPrompt = prompt === '' && !scriptOnly
    if (!form && (missingPrompt || schedule === '')) {
      setError(
        missingPrompt && schedule === ''
          ? t.t('cron.promptScheduleRequired')
          : missingPrompt
            ? t.t('cron.promptRequired')
            : t.t('cron.scheduleRequired'),
      )
      return
    }
    setBusy(true)
    setError(null)
    try {
      if (form) {
        const values = Object.fromEntries(
          form.fields.map(field => [field.name, slots[field.name] ?? valueOf(field)]),
        )
        await page.instantiate({ key: form.key, values })
      } else
        await onSave({
          id: target.mode === 'edit' ? target.job.id : null,
          name: draft.name.trim(),
          schedule,
          prompt,
          deliver: draft.deliver,
          ...(customized && blueprint?.prefill?.skills.length ? { skills: blueprint.prefill.skills } : {}),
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
                setError(null)
                setCustomized(false)
                setSlots({})
                const key = event.currentTarget.value
                setDraft(draftFor({ mode: 'create', blueprint: key === CUSTOM_TEMPLATE ? null : key }))
              }}
              value={draft.template}
            >
              <option value={CUSTOM_TEMPLATE}>{t.t('cron.blueprints.custom')}</option>
              {templates.value?.blueprints.map(item => (
                <option key={item.key} value={item.key}>
                  {item.title}
                  {item.plugin && ` · ${item.plugin}`}
                </option>
              ))}
            </select>
          </label>
        )}
        {!editing && templates.status === 'failed' && (
          <button type="button" className="panel-action" onClick={() => void page.loadTemplates()}>
            {t.t('common.retry')}
          </button>
        )}
        {form ? (
          <>
            <BlueprintFields page={page} template={form} values={slots} disabled={busy} change={setSlots} />
            {form.prefill && !Object.keys(slots).length && (
              <button type="button" className="panel-action" disabled={busy} onClick={() => prefill(form)}>
                {t.t('cron.editJob')}
              </button>
            )}
          </>
        ) : (
          <>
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
              <span className="cron-field-label">
                {t.t('cron.promptLabel')}
                {scriptOnly && <span className="cron-field-optional"> {t.t('cron.optional')}</span>}
              </span>
              {scriptOnly && target.mode === 'edit' && (
                <span className="cron-field-hint">
                  {t.t('cron.scriptOnlyEditHint')} {target.job.id}
                </span>
              )}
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
              {target.mode !== 'closed' && (
                <Destinations
                  page={page}
                  value={draft.deliver}
                  disabled={busy}
                  scriptOnly={scriptOnly}
                  change={deliver => edit({ deliver })}
                />
              )}
            </div>
            {!scriptOnly && (
              <label className="cron-field">
                <span className="cron-field-label">
                  {t.t('cron.modelLabel')} <span className="cron-field-optional">{t.t('cron.optional')}</span>
                </span>
                {target.mode !== 'closed' && (
                  <ModelSelect page={page} value={model} change={setModel} disabled={busy} />
                )}
              </label>
            )}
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
          </>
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
            {form
              ? t.t(busy ? 'cron.blueprints.scheduling' : 'cron.blueprints.scheduleIt')
              : busy
                ? t.t('common.saving')
                : editing
                  ? t.t('cron.saveChanges')
                  : t.t('cron.createAction')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}
