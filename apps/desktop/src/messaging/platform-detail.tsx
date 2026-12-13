/**
 * One platform's setup on main's markup (main `app/messaging/index.tsx` PlatformDetail,
 * DirectSetupSections and PlatformActionBar, `sheets.tsx` MessagingField, `allowlist-field.tsx`): the
 * header (mark, name, state pills, description), people waiting and let in, the Telegram quick setup,
 * "Get your credentials" with the setup guide, the Required / Recommended / Advanced settings, and the
 * bar that turns the platform on and saves edits. Saved credentials never come back to the renderer.
 */

import type { ChannelField, MessagingChannel, UpdateChannel } from '@hermes/wire'
import { useState, type ReactNode } from 'react'

import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { Button } from '../ui/button'
import { cn } from '../ui/cn'
import { Codicon } from '../ui/icon'
import { Input } from '../ui/input'
import { Switch } from '../ui/switch'
import { Access, Restart } from './access'
import { changes, channelStatus, entries, fieldCopy, type Draft, type Tone } from './channels'
import { introCopy } from './platform-copy'
import { PlatformIcon } from './platform-icon'
import { RelayLink } from './relay-link'
import { TelegramSetup } from './telegram-setup'
import type { Channels } from './use-channels'

const PILL_TONE: Readonly<Record<Tone, string>> = {
  good: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  warn: 'bg-amber-500/10 text-amber-700 dark:text-amber-300',
  bad: 'bg-destructive/10 text-destructive',
  muted: 'bg-(--ui-bg-tertiary) text-(--ui-text-secondary)',
}

export const StatusDot = ({ tone }: { readonly tone: Tone }) => (
  <span aria-hidden className="msg-status-dot" data-tone={tone} />
)

export const PlatformAvatar = ({ platform }: { readonly platform: string }) => (
  <span aria-hidden className="msg-avatar">
    <PlatformIcon platform={platform} size={14} />
  </span>
)

const Pill = ({
  tone,
  dot,
  children,
}: {
  readonly tone: Tone
  readonly dot?: boolean
  readonly children: string
}) => (
  <span
    className={cn(
      'inline-flex shrink-0 items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium',
      PILL_TONE[tone],
    )}
  >
    {dot && <StatusDot tone={tone} />}
    {children}
  </span>
)

const SectionTitle = ({ children }: { readonly children: ReactNode }) => (
  <h4 className="text-xs font-semibold tracking-[0.14em] text-muted-foreground uppercase">{children}</h4>
)

/** main's settings ListRow: the name and help, and the control beside them in a wide pane or below them
 *  in a narrow one (container-queried on the row's own width). */
const ListRow = ({
  title,
  description,
  action,
}: {
  readonly title: ReactNode
  readonly description?: ReactNode
  readonly action: ReactNode
}) => (
  <div className="@container" data-setting="" data-slot="settings-row">
    <div className="grid gap-3 py-3 @2xl:grid-cols-[minmax(0,1fr)_minmax(15rem,22rem)] @2xl:items-center">
      <div className="min-w-0">
        <div className="flex items-center justify-between gap-3 text-[length:var(--conversation-text-font-size)] font-medium text-foreground">
          <span className="min-w-0">{title}</span>
        </div>
        {description && (
          <div className="mt-1 text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)">
            {description}
          </div>
        )}
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-2 @2xl:justify-end @2xl:justify-self-end">
        {action}
      </div>
    </div>
  </div>
)

interface FieldProps {
  readonly field: ChannelField
  readonly value: string | readonly string[] | undefined
  readonly set: (next: string | readonly string[]) => void
  readonly clear: () => void
  /** A save or the Telegram setup is running: the fields wait. */
  readonly locked: boolean
}

const Field = ({ field, value, set, clear, locked }: FieldProps) => {
  const { t, bridge } = useServices()
  const { label, help, placeholder } = fieldCopy(field, t)
  const id = `messaging-field-${field.name}`
  const saved = field.source !== 'missing'
  const secret = field.kind === 'secret'
  const tools = (
    <>
      {field.url && (
        <Button asChild className="size-9 shrink-0" variant="ghost">
          <a
            href={field.url}
            onClick={event => {
              event.preventDefault()
              void bridge.invoke('shell.openExternal', { url: field.url ?? '' })
            }}
            rel="noreferrer"
            target="_blank"
          >
            <Codicon name="link-external" />
          </a>
        </Button>
      )}
      {saved && field.source === 'profile' && field.kind !== 'list' && (
        <Button
          aria-label={t.t('messaging.clearField', { key: label })}
          className="size-9 shrink-0"
          onClick={clear}
          type="button"
          variant="ghost"
        >
          <Codicon name="trash" />
        </Button>
      )}
    </>
  )
  const list = typeof value !== 'string' && value !== undefined ? value : entries(field.value)
  return (
    <ListRow
      action={
        field.kind === 'list' ? (
          <div className="grid w-full gap-1.5 @2xl:w-88" data-field={field.name}>
            {list.map((item, index) => (
              <div className="msg-line flex items-center gap-2" key={index}>
                <Input
                  aria-label={`${label} ${index + 1}`}
                  disabled={locked}
                  id={index === 0 ? id : undefined}
                  onChange={event => set(list.with(index, event.currentTarget.value))}
                  placeholder={t.t('messaging.listEntryPlaceholder')}
                  value={item}
                />
                <Button
                  disabled={locked || (list.length === 1 && !item)}
                  onClick={() => set(list.length === 1 ? [''] : list.toSpliced(index, 1))}
                  size="sm"
                  type="button"
                  variant="text"
                >
                  {t.t('messaging.removeListEntry')}
                </Button>
              </div>
            ))}
            <div className="flex items-center gap-2">
              <Button
                disabled={locked}
                onClick={() => set([...list, ''])}
                size="xs"
                type="button"
                variant="outline"
              >
                {t.t('messaging.addListEntry')}
              </Button>
              {tools}
            </div>
          </div>
        ) : (
          <div className="flex w-full items-center gap-2 @2xl:w-88" data-field={field.name}>
            <Input
              aria-label={label}
              autoComplete={secret ? 'new-password' : 'off'}
              disabled={locked}
              id={id}
              onChange={event => set(event.currentTarget.value)}
              placeholder={saved && !field.value ? t.t('messaging.replaceValue') : placeholder}
              spellCheck={false}
              type={secret ? 'password' : 'text'}
              value={typeof value === 'string' ? value : (field.value ?? '')}
            />
            {tools}
          </div>
        )
      }
      description={help || null}
      title={
        <span className="flex flex-wrap items-center gap-2">
          <label htmlFor={id}>{label}</label>
          {saved && <span className="text-xs font-medium text-primary">{t.t('messaging.saved')}</span>}
        </span>
      }
    />
  )
}

interface DetailProps {
  readonly data: Channels
  readonly channel: MessagingChannel
}

/** The detail column and its action bar share one draft, so the bar's Save sends what the fields hold. */
export const usePlatformEditor = ({ data, channel }: DetailProps) => {
  const { t, toasts } = useServices()
  const [draft, setDraft] = useState<{ base: MessagingChannel; values: Draft } | null>(null)
  const [busy, setBusy] = useState(false)
  const [pairing, setPairing] = useState(false)
  const [error, setError] = useState('')
  const base = draft?.base ?? channel
  const edits = changes(base, draft?.values ?? {})
  const stale = edits.length > 0 && channel.revision !== base.revision
  const row = edits.length ? base : channel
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
  return {
    row,
    draft,
    edits,
    stale,
    busy,
    pairing,
    error,
    setPairing,
    setError,
    edit: (field: ChannelField, next: string | readonly string[]) => {
      setError('')
      setDraft({ base: row, values: { ...draft?.values, [field.name]: next } })
    },
    reset: () => {
      setDraft(null)
      setError('')
    },
    toggle: (enabled: boolean) => void change({ enabled }),
    save: () => void change({ edits }),
  }
}

type Editor = ReturnType<typeof usePlatformEditor>

export const PlatformDetail = ({ data, editor }: { readonly data: Channels; readonly editor: Editor }) => {
  const { t, toasts, bridge } = useServices()
  const { row, edits, busy, pairing } = editor
  const [clear, setClear] = useState<{ field: ChannelField; revision: string } | null>(null)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const live = data.gateway.value?.platforms.find(p => p.name === row.platform)
  const status = channelStatus(row, live, t)
  const running = data.gateway.value?.running ?? false
  const required = row.fields.filter(field => field.required)
  const recommended = row.fields.filter(field => !field.required && !field.advanced)
  const advanced = row.fields.filter(field => !field.required && field.advanced)
  const fieldProps = (field: ChannelField) => ({
    field,
    value: editor.draft?.values[field.name],
    set: (next: string | readonly string[]) => editor.edit(field, next),
    clear: () => setClear({ field, revision: row.revision }),
    locked: busy || pairing,
  })
  const key = clear ? fieldCopy(clear.field, t).label : ''
  return (
    <>
      <header className="flex items-start gap-3">
        <PlatformAvatar platform={row.platform} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="min-w-0 truncate text-sm font-semibold tracking-tight">{row.label}</h3>
            <Pill dot tone={status.tone}>
              {status.text}
            </Pill>
            {!row.configured && row.relay !== 'exclusive' && (
              <Pill tone="muted">{t.t('messaging.needsSetup')}</Pill>
            )}
            {!running && <Pill tone="muted">{t.t('messaging.gatewayStopped')}</Pill>}
          </div>
          <p className="mt-1 text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)">
            {row.description}
          </p>
        </div>
      </header>
      {(row.blocked || live?.detail) && (
        <p className="msg-error" role="alert">
          {row.blocked || live?.detail}
        </p>
      )}
      {!pairing && row.restart_required && <Restart data={data} />}
      <Access data={data} platform={row.platform} />
      {row.relay && (
        <section>
          <RelayLink channel={row} profile={data.profile} />
        </section>
      )}
      {row.relay !== 'exclusive' && (
        <>
          {row.platform === 'telegram' && (
            <section>
              <SectionTitle>{t.t('messaging.telegramQr.quickSetup')}</SectionTitle>
              <div className="mt-3">
                <TelegramSetup
                  blocked={busy || !!row.blocked || edits.length > 0}
                  channel={row}
                  data={data}
                  editing={editor.setPairing}
                />
              </div>
            </section>
          )}
          <section>
            <SectionTitle>{t.t('messaging.getCredentials')}</SectionTitle>
            <p className="mt-1 text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)">
              {introCopy(row)}
            </p>
            {row.docs_url && (
              <div className="mt-3">
                <Button asChild size="sm" variant="textStrong">
                  <a
                    href={row.docs_url}
                    onClick={event => {
                      event.preventDefault()
                      void bridge.invoke('shell.openExternal', { url: row.docs_url ?? '' })
                    }}
                    rel="noreferrer"
                    target="_blank"
                  >
                    {t.t('messaging.openSetupGuide')}
                    <Codicon name="link-external" />
                  </a>
                </Button>
              </div>
            )}
          </section>
          <section>
            <SectionTitle>{t.t('messaging.required')}</SectionTitle>
            <div className="mt-3 grid gap-1">
              {required.length ? (
                required.map(field => <Field key={field.name} {...fieldProps(field)} />)
              ) : (
                <p className="text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)">
                  {t.t('messaging.noTokenNeeded')}
                </p>
              )}
            </div>
          </section>
          {recommended.length > 0 && (
            <section>
              <SectionTitle>{t.t('messaging.recommended')}</SectionTitle>
              <div className="mt-3 grid gap-1">
                {recommended.map(field => (
                  <Field key={field.name} {...fieldProps(field)} />
                ))}
              </div>
            </section>
          )}
          {advanced.length > 0 && (
            <section>
              <button
                className="flex w-full items-center justify-between gap-2 py-0.5 text-left text-xs font-semibold tracking-[0.14em] text-muted-foreground uppercase transition-colors hover:text-foreground"
                onClick={() => setShowAdvanced(value => !value)}
                type="button"
              >
                <span>{t.t('messaging.advanced', { count: advanced.length })}</span>
                <Codicon name={showAdvanced ? 'chevron-down' : 'chevron-right'} />
              </button>
              {showAdvanced && (
                <div className="mt-3 grid gap-1">
                  {advanced.map(field => (
                    <Field key={field.name} {...fieldProps(field)} />
                  ))}
                </div>
              )}
            </section>
          )}
        </>
      )}
      {editor.error && <p role="alert">{editor.error}</p>}
      {editor.stale && <p role="alert">Settings changed. Reload before saving.</p>}
      {clear && (
        <ConfirmDialog
          busyLabel={t.t('messaging.saving')}
          confirmLabel={t.t('common.clear')}
          description={t.t('messaging.clearConfirmDesc', { platform: row.label })}
          failedLabel={t.t('messaging.failedClear', { key })}
          onConfirm={async () => {
            await data.update({
              platform: row.platform,
              revision: clear.revision,
              edits: [{ name: clear.field.name, value: null }],
            })
            editor.reset()
            toasts.show({ kind: 'success', message: t.t('messaging.keyCleared', { key }) })
          }}
          onOpenChange={open => {
            if (!open) setClear(null)
          }}
          open
          title={t.t('messaging.clearConfirmTitle', { key })}
        />
      )}
    </>
  )
}

/** main's PlatformActionBar: the platform's switch with its state, then unsaved changes and Save. */
export const PlatformActions = ({ editor }: { readonly editor: Editor }) => {
  const { t } = useServices()
  const { row, edits, busy, pairing, stale } = editor
  if (row.relay === 'exclusive') return null
  return (
    <>
      <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
        <Switch
          aria-label={t.t(row.enabled ? 'messaging.disableAria' : 'messaging.enableAria', {
            name: row.label,
          })}
          checked={row.enabled}
          disabled={busy || pairing || !!edits.length || (!!row.blocked && !row.enabled)}
          onCheckedChange={editor.toggle}
          size="xs"
        />
        {t.t(row.enabled ? 'messaging.enabled' : 'messaging.disabled')}
      </label>
      <div className="ml-auto flex items-center gap-2">
        {edits.length > 0 && (
          <span className="text-xs text-muted-foreground">{t.t('messaging.unsavedChanges')}</span>
        )}
        {editor.draft && (
          <Button disabled={busy} onClick={editor.reset} size="sm" type="button" variant="ghost">
            {t.t(stale ? 'common.refresh' : 'common.cancel')}
          </Button>
        )}
        <Button disabled={!edits.length || busy || stale} onClick={editor.save} size="sm" type="button">
          <Codicon name="save" />
          {t.t(busy ? 'messaging.saving' : 'messaging.saveChanges')}
        </Button>
      </div>
    </>
  )
}
