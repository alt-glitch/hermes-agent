/** A browser sign-in owns its account id. Closing or cancelling drops any in-flight response. */
import type { ConnectorAccount, ConnectorInfo, ConnectorProgress, WireClient } from '@hermes/wire'
import { useEffect, useEffectEvent, useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'

interface Props {
  readonly app: ConnectorInfo
  readonly rows: readonly ConnectorAccount[]
  readonly client: WireClient
  readonly disabled: boolean
  readonly setup: boolean
  readonly refresh: () => Promise<void>
  readonly write: (commit: (client: WireClient) => Promise<unknown>) => Promise<boolean>
}

type Edit = { kind: 'add' } | { kind: 'rename' | 'remove'; before: ConnectorAccount }
const accountName = (row: ConnectorAccount) => row.alias || row.label || row.connection_id
const display = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const HostedAccounts = ({ app, rows, client, disabled, setup, refresh, write }: Props) => {
  const { bridge, t } = useServices()
  const [edit, setEdit] = useState<Edit | null>(null)
  const [alias, setAlias] = useState('')
  const [pending, setPending] = useState<ConnectorProgress | null>(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  const [retired, setRetired] = useState(false)
  const old = rows.filter(row => row.retired).length
  const begin = (next: Edit | null) => {
    setError('')
    setAlias('')
    setEdit(next)
    setDone(false)
  }
  const finish = useEffectEvent((message: string) => {
    setPending(null)
    setError(message)
    setDone(!message)
    void refresh()
  })
  useEffect(() => {
    const id = pending?.connection_id
    if (!pending || !id) return
    let stopped = false
    let timer: number
    const deadline = Date.now() + 600_000
    const check = async () => {
      if (Date.now() >= deadline) {
        finish(t.t('connectors.timeout'))
        return
      }
      const result = await client.call('connectors.operation.status', {
        connector: app.slug,
        connection_id: id,
      })
      if (stopped) return
      if (result.state === 'pending') schedule(result.retry_seconds)
      else
        finish(result.state === 'connected' ? '' : result.detail || t.t('connectorsPage.dialog.connectEnded'))
    }
    const schedule = (seconds: number) => {
      timer = window.setTimeout(
        () => {
          void check().catch(reason => {
            if (!stopped) finish(display(reason))
          })
        },
        Math.min(deadline - Date.now(), seconds * 1000),
      )
    }
    schedule(pending.retry_seconds)
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [app.slug, client, pending, t])
  const start = async (repair?: ConnectorAccount) => {
    setError('')
    setDone(false)
    const ok = await write(async target => {
      const result = await target.call('connectors.connect', {
        connector: app.slug,
        alias: repair ? null : alias || null,
        repair: repair ?? null,
        setup,
      })
      if (result.state === 'failed') throw new Error(result.detail || t.t('connectors.connectError'))
      if (result.state === 'connected') setDone(true)
      else setPending(result)
    })
    if (ok) setEdit(null)
  }
  const submit = async () => {
    if (!edit || edit.kind === 'add') return start()
    const { before } = edit
    const ok = await write(target =>
      edit.kind === 'remove'
        ? target.call('connectors.accounts.remove', { before })
        : target.call('connectors.accounts.rename', { before, alias }),
    )
    if (ok) begin(null)
  }
  const open = async () => {
    if (!pending?.url) return
    try {
      if (!(await bridge.invoke('shell.openExternal', { url: pending.url })))
        throw new Error(t.t('connectors.connectError'))
      setError('')
    } catch (reason) {
      setError(display(reason))
    }
  }
  const invalid = (alias !== '' || edit?.kind === 'rename') && !/^[a-z0-9][a-z0-9-]{0,31}$/.test(alias)
  const taken = alias !== '' && rows.some(row => !row.retired && row.alias === alias)
  const gone =
    edit && edit.kind !== 'add' && !rows.some(row => row.connection_id === edit.before.connection_id)
  const status = (row: ConnectorAccount) => {
    if (row.retired) return t.t('connectorsPage.accounts.status.retired')
    switch (row.status) {
      case 'active':
        return t.t('connectors.connected')
      case 'expired':
        return t.t('connectorsPage.accounts.status.expired')
      case 'revoked':
        return t.t('connectorsPage.accounts.status.revoked')
      case 'inactive':
        return t.t('connectorsPage.accounts.status.inactive')
      case 'failed':
        return t.t('connectorsPage.accounts.status.failed')
      default:
        return t.t('connectorsPage.accounts.status.pending')
    }
  }
  return (
    <div className="grid gap-3 text-xs">
      {error && (
        <p role="alert" className="cap-error">
          {error}
        </p>
      )}
      {done && <p role="status">{t.t('connectors.directory.receiptConnected', { apps: app.name })}</p>}
      {pending ? (
        <div className="grid gap-2">
          <p role="status">{t.t('connectors.directory.finishInBrowser')}</p>
          {pending.url && (
            <Button data-open-connector onClick={() => void open()}>
              {t.t('connectors.openInBrowser')}
            </Button>
          )}
          <Button
            variant="outline"
            onClick={() => {
              setPending(null)
              setError('')
              void refresh()
            }}
          >
            {t.t(pending.connection_id ? 'connectorsPage.card.verb.stopWaiting' : 'common.refresh')}
          </Button>
        </div>
      ) : edit?.kind === 'remove' ? (
        <>
          <strong>
            {t.t('connectorsPage.accounts.removeTitle', { name: accountName(edit.before), app: app.name })}
          </strong>
          <p>{t.t('connectorsPage.accounts.removeBody')}</p>
          {gone && <p role="alert">{t.t('connectorsPage.accounts.renameGone')}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" disabled={disabled} onClick={() => begin(null)}>
              {t.t('common.cancel')}
            </Button>
            <Button
              data-remove-connector
              variant="destructive"
              disabled={disabled || !!gone}
              onClick={() => void submit()}
            >
              {t.t('common.remove')}
            </Button>
          </div>
        </>
      ) : edit ? (
        <form
          className="grid gap-2"
          onSubmit={event => {
            event.preventDefault()
            void submit()
          }}
        >
          <label className="grid gap-1">
            {edit.kind === 'add'
              ? t.t('connectorsPage.accounts.aliasLabel')
              : t.t('connectorsPage.accounts.renameLabel', { name: accountName(edit.before) })}
            <input
              className="rounded border border-border p-2"
              name="alias"
              value={alias}
              maxLength={32}
              disabled={disabled}
              onChange={event => setAlias(event.currentTarget.value)}
            />
          </label>
          <p>{t.t('connectorsPage.accounts.aliasHint')}</p>
          {setup && (
            <p>
              Connecting creates or reuses a Nous account for this agent. You authorize the app in your
              browser.
            </p>
          )}
          {(invalid || taken || gone) && (
            <p role="alert" className="cap-error">
              {t.t(
                gone
                  ? 'connectorsPage.accounts.renameGone'
                  : taken
                    ? 'connectorsPage.accounts.aliasTaken'
                    : 'connectorsPage.accounts.aliasInvalid',
              )}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" disabled={disabled} variant="outline" onClick={() => begin(null)}>
              {t.t('common.cancel')}
            </Button>
            <Button type="submit" disabled={disabled || !!gone || invalid || taken}>
              {t.t(edit.kind === 'rename' ? 'common.save' : 'common.connect')}
            </Button>
          </div>
        </form>
      ) : (
        <>
          {rows.length > 0 && <strong>{t.t('connectorsPage.accounts.heading')}</strong>}
          {rows
            .filter(row => !row.retired || retired)
            .map(row => (
              <div
                key={row.connection_id}
                className="flex flex-wrap items-center gap-2"
                data-account={accountName(row)}
              >
                <div className="me-auto grid gap-1 wrap-anywhere">
                  <strong>{accountName(row)}</strong>
                  <span>
                    {row.alias && row.label ? row.label + ' · ' : ''}
                    {status(row)}
                  </span>
                </div>
                {!row.retired && (
                  <>
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={disabled}
                      onClick={() => begin({ kind: 'rename', before: row })}
                    >
                      {t.t('connectorsPage.accounts.rename')}
                    </Button>
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={disabled || !app.enabled}
                      onClick={() => void start(row)}
                    >
                      {t.t('connectorsPage.card.verb.reconnect')}
                    </Button>
                  </>
                )}
                <Button
                  size="xs"
                  variant="destructiveOutline"
                  disabled={disabled}
                  onClick={() => begin({ kind: 'remove', before: row })}
                >
                  {t.t('common.remove')}
                </Button>
              </div>
            ))}
          {!!old && (
            <Button size="xs" variant="ghost" aria-expanded={retired} onClick={() => setRetired(!retired)}>
              {t.t('connectorsPage.accounts.retiredCount', { count: old })}
            </Button>
          )}
          <Button
            data-add-connector
            disabled={disabled || !app.enabled}
            onClick={() => begin({ kind: 'add' })}
          >
            {t.t(rows.length > old ? 'connectorsPage.accounts.addAnother' : 'common.connect')}
          </Button>
        </>
      )}
    </div>
  )
}
