import type { ChannelField, MessagingChannel, UpdateChannel } from '@hermes/wire'
import { useState } from 'react'
import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { Toggle } from '../settings/controls'
import { Button } from '../ui/button'
import { Access, Restart } from './access'
import { changes, entries, fieldCopy, type Draft } from './channels'
import { RelayLink } from './relay-link'
import { TelegramSetup } from './telegram-setup'
import type { Channels } from './use-channels'

interface FieldProps {
  readonly field: ChannelField
  readonly value: string | readonly string[] | undefined
  readonly set: (next: string | readonly string[]) => void
  readonly clear: () => void
}

const Field = ({ field, value, set, clear }: FieldProps) => {
  const { t } = useServices()
  const { label, help } = fieldCopy(field, t)
  const list = typeof value !== 'string' && value !== undefined ? value : entries(field.value)
  const secret = field.kind === 'secret'
  return (
    <div className="msg-field" data-field={field.name}>
      <div className="msg-line">
        <b title={field.name}>
          {label}
          {field.required && <span className="msg-subtitle"> · {t.t('messaging.required')}</span>}
        </b>
        {field.source === 'profile' && secret && (
          <Button
            type="button"
            size="xs"
            variant="text"
            aria-label={t.t('messaging.clearField', { key: label })}
            onClick={clear}
          >
            {t.t('common.clear')}
          </Button>
        )}
      </div>
      {field.kind === 'list' ? (
        <>
          {list.map((item, index) => (
            <div className="msg-line" key={index}>
              <input
                type="text"
                aria-label={label + ' ' + (index + 1)}
                placeholder={t.t('messaging.listEntryPlaceholder')}
                value={item}
                onChange={event => set(list.with(index, event.currentTarget.value))}
              />
              <Button
                variant="text"
                size="sm"
                type="button"
                disabled={list.length === 1 && !item}
                onClick={() => set(list.length === 1 ? [''] : list.toSpliced(index, 1))}
              >
                {t.t('messaging.removeListEntry')}
              </Button>
            </div>
          ))}
          <Button variant="outline" size="xs" type="button" onClick={() => set([...list, ''])}>
            {t.t('messaging.addListEntry')}
          </Button>
        </>
      ) : (
        <input
          type={secret ? 'password' : 'text'}
          autoComplete={secret ? 'new-password' : 'off'}
          aria-label={label}
          spellCheck={false}
          placeholder={
            field.source !== 'missing' && !field.value ? t.t('messaging.replaceValue') : field.name
          }
          value={typeof value === 'string' ? value : (field.value ?? '')}
          onChange={event => set(event.currentTarget.value)}
        />
      )}
      {help && <div className="msg-subtitle">{help}</div>}
    </div>
  )
}

const guides: Readonly<Record<string, string>> = {
  telegram: 'https://core.telegram.org/bots/features#botfather',
  discord: 'https://discord.com/developers/applications',
  slack: 'https://api.slack.com/apps',
  matrix: 'https://matrix.org/ecosystem/servers/',
  webhook: 'https://hermes-agent.nousresearch.com/docs/user-guide/messaging/webhooks/',
  msgraph_webhook: 'https://hermes-agent.nousresearch.com/docs/user-guide/messaging/msgraph-webhook',
}

interface EditorProps {
  readonly data: Channels
  readonly channel: MessagingChannel
}
export const ChannelEditor = ({ channel, data }: EditorProps) => {
  const { t, toasts, bridge } = useServices()
  const [draft, setDraft] = useState<{ base: MessagingChannel; values: Draft } | null>(null)
  const [busy, setBusy] = useState(false)
  const [pairing, setPairing] = useState(false)
  const [error, setError] = useState('')
  const [clear, setClear] = useState<{ field: ChannelField; revision: string } | null>(null)
  const base = draft?.base ?? channel
  const edits = changes(base, draft?.values ?? {})
  const stale = edits.length > 0 && channel.revision !== base.revision
  const row = edits.length ? base : channel
  const guide = guides[row.platform]
  const live = data.gateway.value?.platforms.find(p => p.name === channel.platform)
  const change = async (patch: Pick<UpdateChannel, 'enabled' | 'edits'>) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await data.update({ platform: row.platform, revision: row.revision, ...patch })
      setDraft(null)
      const key =
        patch.enabled === undefined
          ? 'messaging.setupSaved'
          : patch.enabled
            ? 'messaging.platformEnabled'
            : 'messaging.platformDisabled'
      toasts.show({ kind: 'success', message: t.t(key, { name: row.label }) })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }
  const key = clear ? fieldCopy(clear.field, t).label : ''
  const relay = row.relay && <RelayLink channel={row} profile={data.profile} />
  if (row.relay === 'exclusive')
    return (
      <div className="msg-editor" data-platform={row.platform}>
        {relay}
      </div>
    )
  return (
    <div className="msg-editor" data-platform={row.platform}>
      {relay}
      <div className="msg-line">
        <b>{t.t(row.enabled ? 'messaging.enabled' : 'messaging.disabled')}</b>
        <Toggle
          checked={row.enabled}
          disabled={busy || pairing || !!edits.length || (!!row.blocked && !row.enabled)}
          label={t.t(row.enabled ? 'messaging.disableAria' : 'messaging.enableAria', { name: row.label })}
          onChange={enabled => void change({ enabled })}
        />
      </div>
      {(row.blocked || live?.detail) && <div role="alert">{row.blocked || live?.detail}</div>}
      {!pairing && row.restart_required && <Restart data={data} />}
      {row.platform === 'telegram' && (
        <TelegramSetup
          data={data}
          channel={row}
          editing={setPairing}
          blocked={busy || !!row.blocked || edits.length > 0}
        />
      )}
      {guide && (
        <div>
          <Button
            type="button"
            size="sm"
            variant="link"
            onClick={() => {
              void bridge.invoke('shell.openExternal', { url: guide }).then(
                opened => opened || setError(t.t('externalOpenFailed.message')),
                () => setError(t.t('externalOpenFailed.message')),
              )
            }}
          >
            {t.t('messaging.openSetupGuide')}
          </Button>
        </div>
      )}
      <Access data={data} platform={row.platform} />
      <fieldset className="msg-fields" disabled={busy || pairing}>
        {row.fields.map(field => (
          <Field
            key={field.name}
            field={field}
            value={draft?.values[field.name]}
            set={next => {
              setError('')
              setDraft({ base: row, values: { ...draft?.values, [field.name]: next } })
            }}
            clear={() => setClear({ field, revision: row.revision })}
          />
        ))}
      </fieldset>
      <footer>
        {error && <div role="alert">{error}</div>}
        {stale && <div role="alert">Settings changed. Reload before saving.</div>}
        <div className="msg-line">
          <span className="msg-subtitle">
            {t.t(edits.length ? 'messaging.unsavedChanges' : 'messaging.noChanges')}
          </span>
          <div>
            {!!draft && (
              <Button
                variant="ghost"
                type="button"
                disabled={busy}
                onClick={() => {
                  setDraft(null)
                  setError('')
                }}
              >
                {t.t(stale ? 'common.refresh' : 'common.cancel')}
              </Button>
            )}
            <Button
              type="button"
              disabled={!edits.length || busy || stale}
              onClick={() => void change({ edits })}
            >
              {t.t(busy ? 'messaging.saving' : 'messaging.saveChanges')}
            </Button>
          </div>
        </div>
      </footer>
      {clear && (
        <ConfirmDialog
          open
          onOpenChange={open => {
            if (!open) setClear(null)
          }}
          title={t.t('messaging.clearConfirmTitle', { key })}
          description={t.t('messaging.clearConfirmDesc', { platform: row.label })}
          confirmLabel={t.t('common.clear')}
          busyLabel={t.t('messaging.saving')}
          failedLabel={t.t('messaging.failedClear', { key })}
          onConfirm={async () => {
            await data.update({
              platform: row.platform,
              revision: clear.revision,
              edits: [{ name: clear.field.name, value: null }],
            })
            setDraft(null)
            setError('')
            toasts.show({ kind: 'success', message: t.t('messaging.keyCleared', { key }) })
          }}
        />
      )}
    </div>
  )
}
