/**
 * Create or edit a scheduled job (main's cron editor; the portal names it a routine). A blueprint
 * fills the fields; the user changes what they like and saves through `cron.save`. The dialog stays
 * open while the write runs and shows the server's refusal in place.
 */

import type { AutomationBlueprint, CronJob, ModelChoice } from '@hermes/wire'
import { useEffect, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { emptyDraft, insertText } from '../composer/draft'
import { DialogFrame } from '../menus/dialogs'
import { usePageRead } from '../overlay/read'
import { BlueprintFields, Destinations, valueOf } from './blueprint-fields'
import { TimingFields, timingFor, expression, type Timing } from './timing'
import type { CronPage } from './store'
import { TemplatePicker } from './template-picker'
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
  readonly timing: Timing
  readonly deliver: string
}

const draftFor = (target: EditorTarget): Draft => {
  if (target.mode === 'edit') {
    return {
      template: CUSTOM_TEMPLATE,
      name: target.job.name,
      prompt: target.job.prompt,
      timing: timingFor(target.job.schedule),
      deliver: target.job.deliver,
    }
  }
  return {
    template: target.mode === 'create' ? (target.blueprint ?? CUSTOM_TEMPLATE) : CUSTOM_TEMPLATE,
    name: '',
    prompt: '',
    timing: timingFor(''),
    deliver: 'local',
  }
}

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

export interface RoutineOwner {
  readonly page: CronPage
  readonly label: string
}

export const CronEditor = ({
  page: initial,
  target,
  onClose,
  owners = [],
}: {
  readonly page: CronPage
  readonly target: EditorTarget
  readonly onClose: () => void
  readonly owners?: readonly RoutineOwner[]
}) => {
  const [chosen, choose] = useState<CronPage | null>(null)
  const page = target.mode === 'create' ? (chosen ?? initial) : initial
  const { t, workspace, look } = useServices()
  const shell = useStore(look, state => state.shell)
  const [draft, setDraft] = useState<Draft>(() => draftFor(target))
  const templates = useStore(page.templates.state)
  const blueprint = templates.value?.blueprints.find(row => row.key === draft.template)
  const [slots, setSlots] = useState<Record<string, string>>({})
  const [customized, setCustomized] = useState(false)
  const [busy, setBusy] = useState(false)
  const [model, setModel] = useState<ModelChoice | null>(null)
  const [scriptOnly, setScriptOnly] = useState(false)
  const [catchUp, setCatchUp] = useState<CatchUp>('default')
  const [runLimit, setRunLimit] = useState('')
  const [remember, setRemember] = useState(false)
  const [original, setOriginal] = useState<{
    model: ModelChoice | null
    catchUp: CatchUp
    runLimit: string
    remember: boolean
  }>({
    model: null,
    catchUp: 'default',
    runLimit: '',
    remember: false,
  })
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (target.mode === 'create' && page.templates.state.get().status === 'idle') void page.loadTemplates()
  }, [page, target])

  useEffect(() => {
    choose(null)
    setDraft(draftFor(target))
    setSlots({})
    setCustomized(false)
    const saved =
      target.mode === 'edit'
        ? initial.jobs.state.get().value?.options?.find(item => item.id === target.job.id)
        : null
    const current = saved?.model ?? null
    const missed = saved?.catch_up === true ? 'run' : saved?.catch_up === false ? 'skip' : 'default'
    setScriptOnly(saved?.script_only === true)
    setModel(current)
    setCatchUp(missed)
    const limit = saved?.run_limit ? String(saved.run_limit) : ''
    const continued = saved?.remember ?? false
    setRunLimit(limit)
    setRemember(continued)
    setOriginal({ model: current, catchUp: missed, runLimit: limit, remember: continued })
    setError(null)
  }, [target, initial])
  const edit = (change: Partial<Draft>): void => setDraft(current => ({ ...current, ...change }))
  const editing = target.mode === 'edit'
  const schedule = expression(draft.timing)
  const form = blueprint && !customized ? blueprint : null
  const prefill = (template: AutomationBlueprint) => {
    const input = template.prefill
    if (!input) return
    setDraft({
      template: template.key,
      name: template.title,
      prompt: input.prompt,
      timing: timingFor(input.schedule),
      deliver: input.deliver === 'origin' ? 'local' : input.deliver,
    })
    setCustomized(true)
  }

  const createInChat = () => {
    const seed = form ? '/blueprint ' + form.key : t.t('features.routines.askInChatPrompt') + draft.prompt
    onClose()
    // startIn allocates a separate tab if the current one has unsent text or attachments.
    workspace.tabs.startIn(page.profile, null)
    workspace.tabs.active.get().buffer.edit(insertText(emptyDraft, 0, seed))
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
        await page.save({
          ...(target.mode === 'edit' ? page.reference(target.job) : { id: null }),
          name: draft.name.trim(),
          schedule,
          prompt,
          deliver: draft.deliver,
          ...(customized && blueprint?.prefill?.skills.length ? { skills: blueprint.prefill.skills } : {}),
          enabled: target.mode === 'edit' ? target.job.enabled : true,
          ...(sameModel(model, original.model) ? {} : model === null ? { reset_model: true } : { model }),
          ...(catchUp === original.catchUp ? {} : { catch_up: catchUp }),
          ...(runLimit === original.runLimit || draft.timing.frequency === 'once'
            ? {}
            : { run_limit: Number(runLimit) }),
          ...(remember === original.remember ? {} : { remember }),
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
        {owners.length > 1 && (
          <label className="routines-agent">
            {t.t('features.routines.agent')}
            <select
              value={page.profile}
              disabled={busy || editing}
              onChange={event => {
                const owner = owners.find(item => item.page.profile === event.currentTarget.value)
                if (!owner) return
                choose(owner.page)
                // Text and timing are portable. Models, templates and destinations belong to one agent.
                setModel(null)
                setError(null)
                setSlots({})
                setCustomized(false)
                edit({ template: CUSTOM_TEMPLATE, deliver: draft.deliver === 'inbox' ? 'inbox' : 'local' })
              }}
            >
              {owners.map(owner => (
                <option key={owner.page.profile} value={owner.page.profile}>
                  {owner.label}
                </option>
              ))}
            </select>
          </label>
        )}
        {!editing && target.mode !== 'closed' && (
          <TemplatePicker
            catalog={templates.value?.blueprints ?? []}
            selected={draft.template}
            disabled={busy}
            choose={key => {
              setError(null)
              setCustomized(false)
              setSlots({})
              setDraft(draftFor({ mode: 'create', blueprint: key === CUSTOM_TEMPLATE ? null : key }))
            }}
          />
        )}
        {!editing && templates.status === 'failed' && (
          <button type="button" className="panel-action" onClick={() => void page.loadTemplates()}>
            {t.t('common.retry')}
          </button>
        )}
        {form ? (
          <>
            <BlueprintFields
              key={page.profile}
              page={page}
              template={form}
              values={slots}
              disabled={busy}
              change={setSlots}
            />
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
              <TimingFields value={draft.timing} disabled={busy} change={timing => edit({ timing })} />
              {target.mode !== 'closed' && (
                <Destinations
                  key={page.profile}
                  page={page}
                  value={draft.deliver}
                  disabled={busy}
                  scriptOnly={scriptOnly}
                  change={deliver => edit({ deliver })}
                />
              )}
            </div>
            {draft.timing.frequency === 'custom' && (
              <label className="cron-field">
                <span className="cron-field-label">{t.t('cron.customScheduleLabel')}</span>
                <input
                  className="app-dialog-input cron-mono"
                  disabled={busy}
                  onChange={event =>
                    edit({ timing: { ...draft.timing, original: '', custom: event.currentTarget.value } })
                  }
                  placeholder={t.t('cron.customPlaceholder')}
                  value={draft.timing.custom}
                />
                <span className="cron-field-hint">{t.t('cron.customHint')}</span>
              </label>
            )}
            <details className="cron-advanced">
              <summary>{t.t('features.routines.advanced')}</summary>
              <div className="cron-field">
                {!scriptOnly && (
                  <label className="cron-field">
                    <span className="cron-field-label">
                      {t.t('cron.modelLabel')}{' '}
                      <span className="cron-field-optional">{t.t('cron.optional')}</span>
                    </span>
                    {target.mode !== 'closed' && (
                      <ModelSelect
                        key={page.profile}
                        page={page}
                        value={model}
                        change={setModel}
                        disabled={busy}
                      />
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
                {draft.timing.frequency !== 'once' && (
                  <label className="cron-field">
                    <span className="cron-field-label">{t.t('features.routines.runLimit')}</span>
                    <input
                      className="app-dialog-input cron-limit"
                      type="number"
                      min={1}
                      step={1}
                      disabled={busy}
                      value={runLimit}
                      onChange={e => setRunLimit(e.currentTarget.value)}
                    />
                    <span className="cron-field-hint">{t.t('features.routines.runLimitHint')}</span>
                  </label>
                )}
                {!scriptOnly && (
                  <label className="cron-field">
                    <span className="cron-field-label">
                      <input
                        type="checkbox"
                        className="cron-remember"
                        disabled={busy}
                        checked={remember}
                        onChange={e => setRemember(e.currentTarget.checked)}
                      />{' '}
                      {t.t('features.routines.rememberLastRun')}
                    </span>
                    <span className="cron-field-hint">{t.t('features.routines.rememberHint')}</span>
                  </label>
                )}
              </div>
            </details>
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
          {!editing && shell === 'portal' && (
            <button
              className="app-dialog-button cron-chat"
              disabled={busy}
              onClick={createInChat}
              type="button"
            >
              {t.t('features.routines.createInChat')}
            </button>
          )}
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
