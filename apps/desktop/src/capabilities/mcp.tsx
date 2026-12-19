/** A configured server can run a command on the agent host. Opening the page or
 * inspecting a card never connects. Only the user's explicit test starts a probe. */
import type { McpProbe, McpServer, McpServers, McpServerStatus, WireClient } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useInstallLink } from '../app/deep-link-relay'
import type { ServerDraft } from '../app/deep-links'
import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '../ui/dialog'
import { Switch } from '../ui/switch'
import type { Inventory } from './inventory'
import { McpAdd } from './mcp-add'
import { McpTools } from './mcp-tools'

export type McpPanel =
  /** `revision` null: whatever is current when the dialog opens (the page was opened for this server). */
  { readonly name: string; readonly revision: string | null } | { readonly add: ServerDraft | null }

/** The MCP dialogs a Connections card or Add your own opens; `useInstallLink` opens the add review a
 *  `hermes://mcp/install` link asked for, and `server` the server an MCP health toast named. */
export const useMcpPanel = (profile: string, server?: string) => {
  const link = useInstallLink(profile, 'connectors')
  return useState<McpPanel | null>(
    link?.tab === 'connectors' ? { add: link.server } : server ? { name: server, revision: null } : null,
  )
}

export const McpDialog = ({
  profile,
  catalog,
  panel,
  open,
}: {
  readonly profile: string
  readonly catalog: Inventory<McpServers>
  readonly panel: McpPanel
  readonly open: (panel: McpPanel | null) => void
}) => {
  const { t } = useServices()
  const listing = catalog.value
  if (!listing) return null
  const { servers, revision } = listing
  const selected = 'name' in panel ? servers.find(row => row.name === panel.name) : null
  const write = async (operation: (client: WireClient) => Promise<unknown>) => {
    if (await catalog.write(operation)) open(null)
  }
  return (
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
            onAdd={(params, bearer) =>
              void write(async client => {
                await client.call('mcp.add', params)
                if (!bearer) return
                // main's add dialog: the server first, then its token into the agent's .env (only a
                // reference reaches config.yaml), against the revision the add made.
                const { revision: added } = await client.call('mcp.list')
                await client.call('mcp.set_key', { name: params.name, revision: added, value: bearer })
              })
            }
          />
        ) : !selected || (panel.revision !== null && panel.revision !== revision) ? (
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
            toggle={enabled => {
              // The switch keeps the dialog open: it follows its own write to the revision that
              // write made, so only someone else's change reads as a conflict.
              let next = ''
              void catalog
                .write(async client => {
                  await client.call('mcp.enable', { name: selected.name, revision, enabled })
                  next = (await client.call('mcp.list')).revision
                })
                .then(done => done && next && open({ name: selected.name, revision: next }))
            }}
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
  )
}

interface DetailProps {
  readonly profile: string
  readonly server: McpServer
  readonly revision: string
  readonly disabled: boolean
  readonly write: (operation: (client: WireClient) => Promise<unknown>) => Promise<void>
  /** Turns the server on or off for new chats; the dialog stays open on the new state. */
  readonly toggle: (enabled: boolean) => void
  readonly refresh: () => Promise<void>
}

/** What the agent's own conversations last saw of this server (`mcp.status`: never a probe of its own). */
const useRuntime = (profile: string, name: string, revision: string): McpServerStatus | null => {
  const { backends } = useServices()
  const [row, setRow] = useState<McpServerStatus | null>(null)
  useEffect(() => {
    let live = true
    void (async () => {
      const { servers } = await (await backends.client(profile)).call('mcp.status')
      if (live) setRow(servers.find(item => item.name === name) ?? null)
    })().catch(() => undefined) // an older backend without the method: no status line
    return () => {
      live = false
    }
  }, [backends, profile, name, revision]) // read again after a switch or edit (a new revision)
  return row
}

/** The status line's words: lazy, configured and unknown states have nothing to say yet. */
const runtimeCopy = (row: McpServerStatus | null) => {
  if (row?.needs_auth) return 'settings.mcp.statusNeedsAuth'
  switch (row?.status) {
    case 'connected':
      return 'connectors.connected'
    case 'connecting':
      return 'settings.mcp.statusConnecting'
    case 'failed':
      return 'settings.mcp.statusError'
    case 'disabled':
      return 'settings.mcp.statusOff'
    default:
      return null
  }
}

const Details = ({ profile, server, revision, disabled, write, toggle, refresh }: DetailProps) => {
  const { t, backends, bridge } = useServices()
  const runtime = useRuntime(profile, server.name, revision)
  const said = runtimeCopy(runtime)
  const [result, setResult] = useState<McpProbe | null>(null)
  const [pending, setPending] = useState(false)
  // The sign-in in progress, polled by id until the browser comes back (main's mcp.servers.oauth.poll, every second).
  const [signIn, setSignIn] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [removing, setRemoving] = useState(false)
  const { name, transport, target, problem, oauth, signed_in, enabled } = server
  const latest = useRef(refresh)
  latest.current = refresh
  useEffect(() => {
    if (signIn === null) return
    let finished = false
    let failures = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    const settle = (message: string) => {
      finished = true
      setSignIn(null)
      setError(message)
      void latest.current()
    }
    const poll = async () => {
      try {
        const outcome = await (
          await backends.client(profile)
        ).call('mcp.login.poll', { name, session: signIn })
        failures = 0
        if (outcome.status !== 'pending') return settle(outcome.error)
      } catch (reason) {
        // A few lost polls are tolerated (main's maxPollFailures); then the person is told.
        if (++failures >= 5) return settle(reason instanceof Error ? reason.message : String(reason))
      }
      if (!finished) timer = setTimeout(() => void poll(), 1000)
    }
    timer = setTimeout(() => void poll(), 1000)
    return () => {
      clearTimeout(timer)
      // Closing the dialog (or a new sign-in) ends one still waiting: its listener closes (main cancels in finally).
      if (!finished) {
        finished = true
        void backends
          .client(profile)
          .then(client => client.call('mcp.login.cancel', { name, session: signIn }))
          .catch(() => undefined) // best effort: the backend forgets it after 15 minutes anyway
      }
    }
  }, [signIn, backends, profile, name])
  const ref = { name, revision }
  // A server an open conversation holds live: its tools come from that connection, opening nothing new (main's
  // cached probe when the page opens). Nothing is read for any other state: inspecting never connects.
  const connected = runtime?.status === 'connected'
  useEffect(() => {
    if (!connected) return
    let live = true
    void backends
      .client(profile)
      .then(client => client.call('mcp.probe', { name, revision }))
      .then(found => live && found.ok && setResult(previous => previous ?? found))
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [connected, backends, profile, name, revision])
  const connect = async (action: 'probe' | 'login') => {
    setError('')
    setPending(true)
    setResult(null)
    try {
      const client = await backends.client(profile)
      // An explicit test connects even while a conversation holds the server (main's refresh).
      if (action === 'probe') setResult(await client.call('mcp.probe', { ...ref, refresh: true }))
      else {
        const { url, session } = await client.call('mcp.login', ref)
        if (!(await bridge.invoke('shell.openExternal', { url }))) {
          await client.call('mcp.login.cancel', { name, session })
          throw new Error(t.t('connectors.connectError'))
        }
        setSignIn(session)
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
      {said && (
        <p
          className="text-xs"
          data-mcp-runtime={runtime?.needs_auth ? 'needs_auth' : runtime?.status}
          role="status"
        >
          {t.t(said)}
          {runtime?.status === 'connected' &&
            ` · ${t.t('catalog.toolsets.toolCount', { count: runtime.tools })}`}
        </p>
      )}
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
      {signIn !== null && (
        <div className="flex items-center gap-2 text-xs" data-mcp-signin="waiting" role="status">
          {t.t('connectorsPage.card.reason.finishSignIn')}
          <Button variant="outline" disabled={disabled} onClick={() => setSignIn(null)}>
            {t.t('common.cancel')}
          </Button>
        </div>
      )}
      <label className="flex items-center gap-2 text-xs">
        <Switch size="xs" checked={enabled} aria-label={name} disabled={disabled} onCheckedChange={toggle} />
        {t.t('features.connections.sheet.availableToAgents')}
      </label>
      {oauth && signed_in && <p className="text-xs">{t.t('settings.mcp.authenticatedTitle')}</p>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy || !!problem} onClick={() => void connect('probe')}>
          {t.t(pending ? 'settings.mcp.statusConnecting' : 'settings.mcp.test')}
        </Button>
        {oauth && !signed_in && (
          <Button
            variant="outline"
            disabled={busy || !!problem || signIn !== null}
            onClick={() => void connect('login')}
          >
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
