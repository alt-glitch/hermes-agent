/** A configured server can run a command on the agent host. Opening the page or
 * inspecting a card never connects. Only the user's explicit test starts a probe. */
import type { McpProbe, McpServer, McpServers, WireClient } from '@hermes/wire'
import { useState } from 'react'

import { useInstallLink } from '../app/deep-link-relay'
import type { ServerDraft } from '../app/deep-links'
import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '../ui/dialog'
import { Codicon } from '../ui/icon'
import { Switch } from '../ui/switch'
import type { Inventory } from './inventory'
import { McpAdd } from './mcp-add'
import { McpTools } from './mcp-tools'

interface Props {
  readonly profile: string
  readonly catalog: Inventory<McpServers>
  readonly needle: string
  readonly hosted: boolean
}

type Panel = { name: string; revision: string } | { add: ServerDraft | null }

export const Mcp = ({ catalog, profile, needle, hosted }: Props) => {
  const { t } = useServices()
  const link = useInstallLink(profile, 'connectors')
  const [panel, open] = useState<Panel | null>(link?.tab === 'connectors' ? { add: link.server } : null)
  const [off, setOff] = useState(false)
  const listing = catalog.value
  if (!listing) return null
  const { servers, revision } = listing
  const shown = servers.filter(
    row =>
      (!off || !row.enabled) &&
      [row.name, row.target, row.transport].some(s => s.toLowerCase().includes(needle)),
  )
  const selected = panel && 'name' in panel ? servers.find(row => row.name === panel.name) : null
  const write = async (operation: (client: WireClient) => Promise<unknown>) => {
    if (await catalog.write(operation)) open(null)
  }
  return (
    <>
      <div className="cap-filters">
        <select
          className="me-auto"
          value={off ? 'off' : 'all'}
          aria-label={t.t('settings.mcp.allServers')}
          onChange={e => setOff(e.currentTarget.value === 'off')}
        >
          <option value="all">
            {t.t('settings.mcp.allServers')} ({servers.length})
          </option>
          <option value="off">
            {t.t('connectorsPage.segment.off')} ({servers.filter(row => !row.enabled).length})
          </option>
        </select>
        <Button disabled={catalog.disabled} onClick={() => open({ add: null })}>
          <Codicon name="add" />
          {t.t('connectorsPage.add.action')}
        </Button>
      </div>
      {!shown.length && !hosted && (
        <p>{t.t(servers.length ? 'connectorsPage.page.noMatchTitle' : 'connectorsPage.page.emptyTitle')}</p>
      )}
      <div className="cap-grid">
        {shown.map(server => {
          const { name, enabled, oauth, signed_in, problem, target, transport } = server
          const state = !enabled
            ? 'serverOff'
            : problem
              ? 'serverError'
              : oauth && !signed_in
                ? 'serverNeedsAuth'
                : 'serverOn'
          return (
            <article key={name} className="cap-card" data-server={name}>
              <button type="button" className="cap-open" onClick={() => open({ name, revision })}>
                <span>
                  {t.t('connectorsPage.card.kindCustom')} · {transport.toUpperCase()}
                </span>
                <strong>{name}</strong>
                <span>{target}</span>
                {problem && <span className="text-destructive">{problem}</span>}
              </button>
              <div className="cap-actions">
                <small>{t.t(`connectorsPage.card.state.${state}`)}</small>
                <Switch
                  size="xs"
                  checked={enabled}
                  aria-label={name}
                  disabled={catalog.disabled}
                  onCheckedChange={value =>
                    void write(client => client.call('mcp.enable', { name, revision, enabled: value }))
                  }
                />
              </div>
            </article>
          )
        })}
      </div>
      {panel && (
        <Dialog
          open
          onOpenChange={value => {
            if (!value) open(null)
          }}
        >
          <DialogContent closeLabel={t.t('common.close')} className="max-w-[min(92vw,36rem)]">
            {'add' in panel ? (
              <McpAdd
                draft={panel.add}
                profile={profile}
                revision={revision}
                disabled={catalog.disabled}
                onAdd={params => void write(client => client.call('mcp.add', params))}
              />
            ) : !selected || panel.revision !== revision ? (
              <>
                <DialogTitle>{panel.name}</DialogTitle>
                <DialogDescription>{t.t('connectorsPage.tools.conflictTitle')}</DialogDescription>
                <Button onClick={() => open(selected ? { name: selected.name, revision } : null)}>
                  {t.t('connectorsPage.tools.conflictReload')}
                </Button>
              </>
            ) : (
              <Details
                server={selected}
                profile={profile}
                revision={revision}
                disabled={catalog.disabled}
                write={write}
                refresh={catalog.refresh}
              />
            )}
            {catalog.error && (
              <p role="alert" className="cap-error">
                {catalog.error}
              </p>
            )}
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}

interface DetailProps {
  readonly profile: string
  readonly server: McpServer
  readonly revision: string
  readonly disabled: boolean
  readonly write: (operation: (client: WireClient) => Promise<unknown>) => Promise<void>
  readonly refresh: () => Promise<void>
}

const Details = ({ profile, server, revision, disabled, write, refresh }: DetailProps) => {
  const { t, backends, bridge } = useServices()
  const [result, setResult] = useState<McpProbe | null>(null)
  const [pending, setPending] = useState(false)
  const [waiting, setWaiting] = useState(false)
  const [error, setError] = useState('')
  const [removing, setRemoving] = useState(false)
  const { name, transport, target, problem, oauth, signed_in } = server
  const ref = { name, revision }
  const connect = async (action: 'probe' | 'login') => {
    setError('')
    setPending(true)
    setResult(null)
    try {
      const client = await backends.client(profile)
      if (action === 'probe') setResult(await client.call('mcp.probe', ref))
      else {
        const { url } = await client.call('mcp.login', ref)
        if (!(await bridge.invoke('shell.openExternal', { url })))
          throw new Error(t.t('connectors.connectError'))
        setWaiting(true)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
      await refresh()
    } finally {
      setPending(false)
    }
  }
  if (removing)
    return (
      <>
        <DialogTitle>{t.t('connectorsPage.dialog.removeServerTitle', { name })}</DialogTitle>
        <DialogDescription>
          Remove this server and its saved sign-in from {profile}. Environment variables are kept.
        </DialogDescription>
        <DialogFooter>
          <Button variant="outline" onClick={() => setRemoving(false)}>
            {t.t('common.cancel')}
          </Button>
          <Button
            variant="destructive"
            disabled={disabled}
            onClick={() => void write(client => client.call('mcp.remove', ref))}
          >
            {t.t('common.confirm')}
          </Button>
        </DialogFooter>
      </>
    )
  const busy = disabled || pending
  return (
    <>
      <DialogTitle>{name}</DialogTitle>
      <DialogDescription className="wrap-anywhere">
        {profile} · {transport.toUpperCase()} · {target}
      </DialogDescription>
      {problem && (
        <p className="cap-error" role="alert">
          {problem}
        </p>
      )}
      {error && (
        <p className="cap-error" role="alert">
          {error}
        </p>
      )}
      {waiting && !signed_in && (
        <div className="flex items-center gap-2 text-xs" role="status">
          {t.t('connectorsPage.card.reason.finishSignIn')}
          <Button variant="outline" disabled={busy} onClick={() => void refresh()}>
            {t.t('connectors.refresh')}
          </Button>
        </div>
      )}
      {oauth && signed_in && <p className="text-xs">{t.t('settings.mcp.authenticatedTitle')}</p>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy || !!problem} onClick={() => void connect('probe')}>
          {t.t(pending ? 'settings.mcp.statusConnecting' : 'settings.mcp.test')}
        </Button>
        {oauth && !signed_in && (
          <Button variant="outline" disabled={busy || !!problem} onClick={() => void connect('login')}>
            {t.t('settings.mcp.authenticate')}
          </Button>
        )}
        {oauth && signed_in && (
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => void write(client => client.call('mcp.logout', ref))}
          >
            {t.t('connectorsPage.dialog.disconnect')}
          </Button>
        )}
        <Button
          variant="destructiveOutline"
          className="ms-auto"
          disabled={busy}
          onClick={() => setRemoving(true)}
        >
          {t.t('settings.mcp.remove')}
        </Button>
      </div>
      {result && (
        <McpTools
          server={server}
          revision={revision}
          result={result}
          disabled={busy}
          save={params => void write(client => client.call('mcp.filter', params))}
        />
      )}
    </>
  )
}
