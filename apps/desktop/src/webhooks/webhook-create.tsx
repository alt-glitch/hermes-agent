/**
 * The New subscription dialog of the Webhooks page (main's app/webhooks/index.tsx create dialog): the form,
 * then the created route's URL and its secret, shown once.
 */

import type { CreateWebhook, WebhookSignature } from '@hermes/wire'
import { useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { Input } from '../ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select'
import { Switch } from '../ui/switch'
import { Textarea } from '../ui/textarea'

const DELIVER_OPTIONS: readonly string[] = ['log', 'telegram', 'discord', 'slack', 'email', 'github_comment']
const SIGNATURE_OPTIONS: readonly WebhookSignature[] = ['generic', 'github', 'gitlab', 'linear']

export interface Created {
  readonly url: string
  readonly secret: string
}

const list = (text: string): string[] =>
  text
    .split(',')
    .map(item => item.trim())
    .filter(Boolean)

/** A value and its copy button (main's CopyValueRow). */
export const CopyValue = ({ value }: { readonly value: string }) => {
  const { t, bridge } = useServices()
  return (
    <div className="webhooks-copy">
      <span className="webhooks-copy-value">{value}</span>
      <button
        aria-label={t.t('webhooks.copy')}
        className="webhooks-copy-button"
        onClick={() => bridge.send('clipboard.writeText', { text: value })}
        title={t.t('webhooks.copy')}
        type="button"
      >
        <Codicon name="copy" />
      </button>
    </div>
  )
}

export const CreateDialog = ({
  open,
  created,
  onClose,
  onCreate,
}: {
  readonly open: boolean
  /** The route just created: the dialog shows its URL and secret instead of the form. */
  readonly created: Created | null
  readonly onClose: () => void
  /** Resolves true when the route was created (the form then clears). */
  readonly onCreate: (request: CreateWebhook) => Promise<boolean>
}) => {
  const { t, toasts } = useServices()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [events, setEvents] = useState('')
  const [skills, setSkills] = useState('')
  const [prompt, setPrompt] = useState('')
  const [deliver, setDeliver] = useState('log')
  const [deliverOnly, setDeliverOnly] = useState(false)
  const [signature, setSignature] = useState<WebhookSignature>('generic')
  const [creating, setCreating] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (name.trim() === '') {
      toasts.show({ kind: 'error', message: t.t('webhooks.nameRequired') })
      return
    }
    setCreating(true)
    const done = await onCreate({
      name: name.trim(),
      description: description.trim(),
      events: list(events),
      skills: list(skills),
      prompt: prompt.trim(),
      deliver,
      deliver_only: deliverOnly,
      signature,
    })
    setCreating(false)
    if (!done) return
    setName('')
    setDescription('')
    setEvents('')
    setSkills('')
    setPrompt('')
    setDeliver('log')
    setDeliverOnly(false)
    setSignature('generic')
  }

  return (
    <DialogFrame
      onOpenChange={next => {
        if (!next && !creating) onClose()
      }}
      open={open}
      title={created === null ? t.t('webhooks.newSubscription') : t.t('webhooks.createdTitle')}
      {...(created === null ? {} : { description: t.t('webhooks.createdSecretHint') })}
    >
      {created !== null ? (
        <div className="webhooks-created">
          <div className="webhooks-created-row">
            <span>{t.t('webhooks.webhookUrl')}</span>
            <CopyValue value={created.url} />
          </div>
          <div className="webhooks-created-row">
            <span>{t.t('webhooks.secretOnce')}</span>
            <CopyValue value={created.secret} />
          </div>
          <div className="app-dialog-footer">
            <Button onClick={onClose} size="sm">
              {t.t('webhooks.done')}
            </Button>
          </div>
        </div>
      ) : (
        <form className="webhooks-form" onSubmit={event => void submit(event)}>
          <div className="webhooks-form-pair">
            <label className="webhooks-field" htmlFor="webhook-name">
              <span>{t.t('webhooks.fieldName')}</span>
              <Input
                autoFocus
                id="webhook-name"
                onChange={event => setName(event.currentTarget.value)}
                placeholder={t.t('webhooks.fieldNamePlaceholder')}
                value={name}
              />
            </label>
            <label className="webhooks-field" htmlFor="webhook-description">
              <span>{t.t('webhooks.fieldDescription')}</span>
              <Input
                id="webhook-description"
                onChange={event => setDescription(event.currentTarget.value)}
                placeholder={t.t('webhooks.fieldDescriptionPlaceholder')}
                value={description}
              />
            </label>
          </div>
          <label className="webhooks-field" htmlFor="webhook-prompt">
            <span>{t.t('webhooks.fieldPrompt')}</span>
            <Textarea
              className="min-h-24"
              id="webhook-prompt"
              onChange={event => setPrompt(event.currentTarget.value)}
              placeholder={t.t('webhooks.fieldPromptPlaceholder')}
              value={prompt}
            />
          </label>
          <div className="webhooks-form-pair">
            <label className="webhooks-field" htmlFor="webhook-events">
              <span>{t.t('webhooks.fieldEvents')}</span>
              <Input
                id="webhook-events"
                onChange={event => setEvents(event.currentTarget.value)}
                placeholder={t.t('webhooks.fieldEventsPlaceholder')}
                value={events}
              />
            </label>
            <label className="webhooks-field" htmlFor="webhook-skills">
              <span>{t.t('webhooks.fieldSkills')}</span>
              <Input
                id="webhook-skills"
                onChange={event => setSkills(event.currentTarget.value)}
                placeholder={t.t('webhooks.fieldSkillsPlaceholder')}
                value={skills}
              />
            </label>
          </div>
          <div className="webhooks-form-pair">
            <div className="webhooks-field">
              <span>{t.t('webhooks.fieldDeliver')}</span>
              <Select onValueChange={setDeliver} value={deliver}>
                <SelectTrigger aria-label={t.t('webhooks.fieldDeliver')} id="webhook-deliver">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {DELIVER_OPTIONS.map(option => (
                    <SelectItem key={option} value={option}>
                      {deliverLabel(t, option)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="webhooks-field">
              <span>{t.t('webhooks.fieldDeliverOnly')}</span>
              <div className="webhooks-switch">
                <Switch
                  aria-label={t.t('webhooks.fieldDeliverOnly')}
                  checked={deliverOnly}
                  id="webhook-deliver-only"
                  onCheckedChange={setDeliverOnly}
                />
              </div>
            </div>
          </div>
          <div className="webhooks-field">
            <span>{t.t('webhooks.fieldSignature')}</span>
            <Select
              onValueChange={value =>
                setSignature(SIGNATURE_OPTIONS.find(option => option === value) ?? 'generic')
              }
              value={signature}
            >
              <SelectTrigger aria-label={t.t('webhooks.fieldSignature')} id="webhook-signature">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SIGNATURE_OPTIONS.map(option => (
                  <SelectItem key={option} value={option}>
                    {signatureLabel(t, option)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <span className="webhooks-hint">{t.t('webhooks.fieldSignatureHint')}</span>
          </div>
          <div className="app-dialog-footer">
            <Button disabled={creating} size="sm" type="submit">
              {creating ? t.t('webhooks.creating') : t.t('webhooks.create')}
            </Button>
          </div>
        </form>
      )}
    </DialogFrame>
  )
}

type Translator = ReturnType<typeof useServices>['t']

/** main's `deliverOptions` words, or the target itself (a platform main names none for). */
export const deliverLabel = (t: Translator, option: string): string => {
  const key = `webhooks.deliverOptions.${option}`
  return t.has(key) ? t.t(key) : option
}

const signatureLabel = (t: Translator, option: WebhookSignature): string => {
  const key = `webhooks.signatureOptions.${option}`
  return t.has(key) ? t.t(key) : option
}
