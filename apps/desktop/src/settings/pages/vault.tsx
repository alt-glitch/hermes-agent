/** Local vault editor. Secret fields live in the form until submit and never come back over RPC. */
import type { AddVaultItem, VaultFields, VaultItem, VaultSource, WireClient } from '@hermes/wire'
import { useState, type FormEvent } from 'react'

import { useServices } from '../../app/services'
import { useInventory } from '../../capabilities/inventory'
import type { MessageKey } from '../../i18n/types'
import { ConfirmDialog, DialogFrame } from '../../menus/dialogs'
import { Button, Card, Section } from '../blocks'
import { Toggle } from '../controls'
import { SettingRow } from '../row'
import { AppliesTo, useScopedConfig } from '../scope'

type Kind = AddVaultItem['category']
const kinds = ['login', 'payment', 'address'] as const
const fields: Record<Kind, readonly [keyof VaultFields, MessageKey, boolean][]> = {
  login: [
    ['password', 'settings.vault.passwordField', true],
    ['otp_secret', 'settings.vault.otpField', false],
  ],
  payment: [
    ['card_number', 'settings.vault.cardNumberField', true],
    ['cardholder_name', 'settings.vault.cardNameField', false],
    ['exp_month', 'settings.vault.expMonthField', true],
    ['exp_year', 'settings.vault.expYearField', true],
    ['cvc', 'settings.vault.cvcField', true],
    ['billing_postal_code', 'settings.vault.postalField', false],
  ],
  address: [
    ['address_line1', 'settings.vault.addressLine1Field', true],
    ['address_line2', 'settings.vault.addressLine2Field', false],
    ['city', 'settings.vault.cityField', true],
    ['state', 'settings.vault.stateField', false],
    ['postal_code', 'settings.vault.postalField', true],
    ['country', 'settings.vault.countryField', true],
  ],
}

const Editor = ({
  profile,
  item,
  close,
  saved,
}: {
  readonly profile: string
  readonly item: VaultItem | null
  readonly close: () => void
  readonly saved: () => void
}) => {
  const { t, backends } = useServices()
  const [kind, setKind] = useState<Kind>(kinds.find(value => value === item?.kind) ?? 'login')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const save = async (form: HTMLFormElement) => {
    if (busy) return
    const values = new FormData(form)
    const read = (name: string) => {
      const value = values.get(name)
      return typeof value === 'string' ? value : ''
    }
    const label = read('label').trim()
    const origin = read('origin').trim()
    if (!label) return setProblem(t.t('settings.vault.labelRequired'))
    try {
      const parsed = new URL(origin)
      if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password)
        throw new Error()
    } catch {
      return setProblem(t.t('settings.vault.originInvalid'))
    }
    const type = read('identifier_type')
    const identifier_type = type === 'username' || type === 'phone' ? type : 'email'
    const entries = fields[kind].flatMap(([key]) => (read(key) ? [[key, read(key)]] : []))
    const secret: VaultFields = {
      ...Object.fromEntries(entries),
      ...(kind === 'login' ? { identifier_type, identifier: read('identifier').trim() } : {}),
      ...(read('clear_otp') === 'on' ? { otp_secret: '' } : {}),
    }
    if (kind === 'login' && (!secret.identifier || (!item && !secret.password)))
      return setProblem(t.t('settings.vault.loginFieldsRequired'))
    setBusy(true)
    setProblem(null)
    try {
      const client = await backends.client(profile)
      if (item) await client.call('vault.update', { id: item.id, label, origin, secret })
      else await client.call('vault.add', { category: kind, label, origin, secret })
      form.reset()
      saved()
    } catch (error) {
      setProblem(String(error))
    } finally {
      setBusy(false)
    }
  }
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void save(event.currentTarget)
  }
  return (
    <DialogFrame
      open
      onOpenChange={open => !open && !busy && close()}
      title={t.t(item ? 'settings.vault.editTitle' : 'settings.vault.addTitle')}
      description={t.t(item ? 'settings.vault.editDescription' : 'settings.vault.addDescription')}
    >
      <form className="s-vault-form" autoComplete="off" onSubmit={submit}>
        <fieldset disabled={busy}>
          <label>
            {t.t('settings.vault.kindField')}
            <select
              className="app-dialog-input"
              disabled={item !== null}
              value={kind}
              onChange={event => {
                setKind(kinds.find(value => value === event.target.value) ?? 'login')
                setProblem(null)
              }}
            >
              {kinds.map(value => (
                <option key={value} value={value}>
                  {t.t(`settings.vault.kinds.${value}`)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t.t('settings.vault.labelField')}
            <input
              name="label"
              className="app-dialog-input"
              defaultValue={item?.label}
              required
              placeholder={t.t('settings.vault.labelPlaceholder')}
            />
          </label>
          <label>
            {t.t('settings.vault.originField')}
            <input
              name="origin"
              type="url"
              className="app-dialog-input"
              defaultValue={item?.origin ?? ''}
              placeholder={t.t(
                kind === 'login'
                  ? 'settings.vault.originPlaceholder'
                  : 'settings.vault.originPlaceholderCheckout',
              )}
              required
            />
          </label>
          {kind === 'login' && (
            <>
              <label>
                {t.t('settings.vault.identifierTypeField')}
                <select
                  name="identifier_type"
                  className="app-dialog-input"
                  defaultValue={item?.identifier_type ?? 'email'}
                >
                  {(['email', 'username', 'phone'] as const).map(value => (
                    <option key={value} value={value}>
                      {t.t(`settings.vault.identifierTypes.${value}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t.t('settings.vault.identifierField')}
                <input
                  name="identifier"
                  className="app-dialog-input"
                  defaultValue={item?.identifier ?? ''}
                  required
                />
              </label>
            </>
          )}
          {fields[kind].map(([key, caption, required]) => (
            <label key={key}>
              {t.t(caption)} {!required && t.t('settings.vault.optional')}
              <input
                name={key}
                className="app-dialog-input"
                autoComplete="new-password"
                type={['password', 'otp_secret', 'card_number', 'cvc'].includes(key) ? 'password' : 'text'}
                placeholder={
                  item
                    ? t.t('settings.vault.keepSecretPlaceholder')
                    : key === 'otp_secret'
                      ? t.t('settings.vault.otpPlaceholder')
                      : ''
                }
                required={!item && required}
              />
            </label>
          ))}
          {item?.has_otp && (
            <label>
              <input type="checkbox" name="clear_otp" /> {t.t('common.remove')} ·{' '}
              {t.t('settings.vault.otpField')}
            </label>
          )}
          {kind === 'login' && <p className="s-note">{t.t('settings.vault.otpHint')}</p>}
        </fieldset>
        {problem && (
          <p role="alert" className="app-dialog-error">
            {problem}
          </p>
        )}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" onClick={close} disabled={busy}>
            {t.t('common.cancel')}
          </button>
          <button className="app-dialog-button" data-variant="primary" type="submit" disabled={busy}>
            {t.t(
              busy
                ? 'settings.vault.saving'
                : item
                  ? 'settings.vault.editConfirm'
                  : 'settings.vault.addConfirm',
            )}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

const list = async (client: WireClient) => (await client.call('vault.list')).items
const listSources = async (client: WireClient) =>
  // main keeps the managers (needs_unlock); the local vault is the card above.
  (await client.call('vault.sources')).sources.filter(source => source.needs_unlock)

type Inventory<T> = ReturnType<typeof useInventory<T>>

const Credentials = ({
  profile,
  inventory,
  sources,
}: {
  readonly profile: string
  readonly inventory: Inventory<readonly VaultItem[]>
  readonly sources: readonly VaultSource[]
}) => {
  const { backends, t, toasts } = useServices()
  const [edit, setEdit] = useState<VaultItem | null | undefined>(undefined)
  const [remove, setRemove] = useState<VaultItem | null>(null)
  return (
    <div className="s-vault">
      <Section
        title={t.t('features.settingsPages.vault.credentials')}
        description={t.t('features.settingsPages.vault.credentialsDesc')}
        aside={
          inventory.value?.length ? t.t('settings.vault.count', { n: inventory.value.length }) : undefined
        }
      >
        {inventory.error && (
          <div role="alert">
            {inventory.error} <Button onClick={() => void inventory.refresh()}>{t.t('common.retry')}</Button>
          </div>
        )}
        {/* main RedesignVault: one card, the empty line or the rows, ending in "+ Add". */}
        <Card>
          {inventory.value?.length === 0 && (
            <div className="s-empty-row">{t.t('settings.vault.emptyDesc')}</div>
          )}
          {inventory.value?.map(item => (
            <SettingRow
              key={item.id}
              label={item.label}
              badge={
                item.has_otp ? (
                  <span className="s-pill">{t.t('settings.vault.twoFactorBadge')}</span>
                ) : undefined
              }
              description={[item.origin, item.identifier].filter(Boolean).join(' · ')}
              control={
                // main VaultCredentialRow: a manager's login names its manager; a local item (or one from a
                // backend that sends no `backend`) edits.
                item.backend && item.backend !== 'local' ? (
                  <span className="s-pill">
                    {sources.find(source => source.name === item.backend)?.display_name ?? item.backend}
                  </span>
                ) : (
                  <>
                    <Button
                      size="sm"
                      disabled={inventory.disabled}
                      label={t.t('settings.vault.editAction')}
                      onClick={() => setEdit(item)}
                    >
                      {t.t('settings.vault.editAction')}
                    </Button>
                    <Button
                      size="sm"
                      disabled={inventory.disabled}
                      label={t.t('settings.vault.deleteAction')}
                      onClick={() => setRemove(item)}
                    >
                      {t.t('common.remove')}
                    </Button>
                  </>
                )
              }
            />
          ))}
          {inventory.value !== null && inventory.value !== undefined && (
            <button
              className="s-add-row"
              disabled={inventory.disabled}
              onClick={() => setEdit(null)}
              type="button"
            >
              <span aria-hidden>+</span> {t.t('settings.vault.add')}
            </button>
          )}
        </Card>
      </Section>
      {edit !== undefined && (
        <Editor
          profile={profile}
          item={edit}
          close={() => setEdit(undefined)}
          saved={() => {
            setEdit(undefined)
            void inventory.refresh()
            toasts.show({
              kind: 'success',
              message: t.t(edit ? 'settings.vault.updated' : 'settings.vault.added'),
            })
          }}
        />
      )}
      {remove && (
        <ConfirmDialog
          open
          onOpenChange={open => !open && setRemove(null)}
          title={t.t('settings.vault.deleteTitle')}
          description={t.t('settings.vault.deleteDescription', { label: remove.label })}
          confirmLabel={t.t('settings.vault.deleteConfirm')}
          busyLabel={t.t('common.loading')}
          failedLabel={t.t('settings.vault.loadFailed')}
          onConfirm={async () => {
            const client = await backends.client(profile)
            await client.call('vault.remove', { id: remove.id })
            await inventory.refresh()
          }}
        />
      )}
    </div>
  )
}

const sourceStatus = (source: VaultSource) =>
  !source.installed
    ? 'statusNotDetected'
    : !source.enabled
      ? 'statusOff'
      : source.unlocked
        ? 'statusUnlocked'
        : 'statusLocked'

const sourceLine = (source: VaultSource) =>
  !source.installed
    ? 'notInstalled'
    : !source.enabled
      ? 'disabledDesc'
      : source.unlocked
        ? 'unlockedDesc'
        : 'lockedDesc'

/** main VaultSourceRow: status pill, Lock or Unlock when on, the switch only when installed. */
const SourceRow = ({
  source,
  busy,
  lock,
  unlock,
  toggle,
}: {
  readonly source: VaultSource
  readonly busy: boolean
  readonly lock: () => void
  readonly unlock: () => void
  readonly toggle: (enabled: boolean) => void
}) => {
  const { t } = useServices()
  return (
    <SettingRow
      label={source.display_name}
      badge={
        <span className="s-pill" data-tone={source.enabled && source.unlocked ? 'good' : undefined}>
          {t.t(`settings.vault.sources.${sourceStatus(source)}`)}
        </span>
      }
      description={t.t(`settings.vault.sources.${sourceLine(source)}`, { name: source.display_name })}
      control={
        <>
          {source.enabled &&
            (source.unlocked ? (
              <Button size="sm" tone="ghost" disabled={busy} onClick={lock}>
                {t.t('settings.vault.sources.lock')}
              </Button>
            ) : (
              <Button size="sm" onClick={unlock}>
                {t.t('settings.vault.sources.unlock')}
              </Button>
            ))}
          {source.installed && (
            <Toggle checked={source.enabled} disabled={busy} label={source.display_name} onChange={toggle} />
          )}
        </>
      }
    />
  )
}

/** The master password lives only in this form: cleared on submit, on failure and on close. */
const Unlock = ({
  profile,
  source,
  close,
  unlocked,
}: {
  readonly profile: string
  readonly source: VaultSource
  readonly close: () => void
  readonly unlocked: () => void
}) => {
  const { backends, t } = useServices()
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const submit = async () => {
    if (busy || !password) return
    const typed = password
    setPassword('')
    setBusy(true)
    setProblem(null)
    try {
      const client = await backends.client(profile)
      await client.call('vault.unlock', { name: source.name, password: typed })
      unlocked()
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error))
    } finally {
      setBusy(false)
    }
  }
  return (
    <DialogFrame
      open
      onOpenChange={open => !open && !busy && close()}
      title={t.t('settings.vault.sources.unlockTitle', { name: source.display_name })}
      description={t.t('settings.vault.sources.unlockDescription')}
    >
      <form
        className="s-vault-form s-vault-unlock"
        onSubmit={event => {
          event.preventDefault()
          void submit()
        }}
      >
        <input
          className="app-dialog-input"
          type="password"
          name="master_password"
          autoComplete="current-password"
          aria-label={t.t('settings.vault.sources.masterPasswordPlaceholder')}
          placeholder={t.t('settings.vault.sources.masterPasswordPlaceholder')}
          disabled={busy}
          value={password}
          onChange={event => setPassword(event.target.value)}
        />
        {problem && (
          <p role="alert" className="app-dialog-error">
            {problem}
          </p>
        )}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" onClick={close} disabled={busy}>
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            type="submit"
            disabled={busy || !password}
          >
            {t.t(busy ? 'settings.vault.sources.unlocking' : 'settings.vault.sources.unlock')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

const Sources = ({
  profile,
  sources,
  refresh,
}: {
  readonly profile: string
  readonly sources: Inventory<readonly VaultSource[]>
  readonly refresh: () => void
}) => {
  const { backends, t, toasts } = useServices()
  const [unlocking, setUnlocking] = useState<VaultSource | null>(null)
  const [busy, setBusy] = useState(false)
  const act = async (change: (client: WireClient) => Promise<unknown>, failed?: string) => {
    if (busy) return
    setBusy(true)
    try {
      await change(await backends.client(profile))
    } catch (error) {
      toasts.show({
        kind: 'error',
        message: failed ?? (error instanceof Error ? error.message : String(error)),
      })
    } finally {
      setBusy(false)
      refresh()
    }
  }
  // main shows the group only once the read has landed with a manager in it.
  if (!sources.value?.length) return null
  return (
    <Section
      title={t.t('features.settingsPages.vault.managers')}
      description={t.t('features.settingsPages.vault.managersDesc')}
    >
      <Card>
        {sources.value.map(source => (
          <SourceRow
            key={source.name}
            source={source}
            busy={busy}
            lock={() => void act(client => client.call('vault.lock', { name: source.name }))}
            unlock={() => setUnlocking(source)}
            toggle={enabled =>
              void act(
                client => client.call('vault.source.set', { name: source.name, enabled }),
                t.t('settings.vault.sources.toggleFailed'),
              )
            }
          />
        ))}
      </Card>
      {unlocking && (
        <Unlock
          profile={profile}
          source={unlocking}
          close={() => setUnlocking(null)}
          unlocked={() => {
            toasts.show({
              kind: 'success',
              message: t.t('settings.vault.sources.unlocked', { name: unlocking.display_name }),
            })
            setUnlocking(null)
            refresh()
          }}
        />
      )}
    </Section>
  )
}

const Vault = ({ profile }: { readonly profile: string }) => {
  const items = useInventory(profile, list)
  const sources = useInventory(profile, listSources)
  // Unlocking, locking or turning a manager off changes which logins vault.list returns.
  const refresh = () => {
    void items.refresh()
    void sources.refresh()
  }
  return (
    <>
      <Credentials profile={profile} inventory={items} sources={sources.value ?? []} />
      <Sources profile={profile} sources={sources} refresh={refresh} />
    </>
  )
}

export const VaultPage = () => {
  const profile = useScopedConfig()
  return (
    <>
      <AppliesTo />
      <Vault profile={profile} key={profile} />
    </>
  )
}
