/**
 * Builds the saved connections and the per-profile backends that dial their target, which
 * depend on each other: the backends ask the connections where to dial, and a change of
 * connection makes the backends dial again.
 */

import { app, safeStorage, session } from 'electron'
import { homedir } from 'node:os'
import type { BackendStatus, ConnectionsView, ProfileId } from '@hermes/desktop-ipc'
import { localDialer } from '../backend.ts'
import { Backends } from '../backends.ts'
import type { ChildRegistry } from '../children.ts'
import type { Located } from '../locate.ts'
import type { Logger } from '../log.ts'
import type { Startup } from '../startup.ts'
import type { Doc } from '../shared-file.ts'
import type { UpdateGate } from '../updates/hold.ts'
import { OAuthWindows } from './oauth-window.ts'
import { Connections } from './service.ts'
import { SSH_DEFAULTS, SshTunnels } from './ssh.ts'
import type { SshOptions } from './ssh.ts'
import { ConnectionStore } from './store.ts'

export interface WireInput {
  readonly startup: Startup
  readonly userData: string
  readonly children: ChildRegistry
  readonly log: Logger
  readonly env: NodeJS.ProcessEnv
  readonly locate: () => Located | null
  readonly primary: ProfileId
  readonly onStatus: (status: BackendStatus) => void
  /** A ready backend stopped answering. */
  readonly onExit: (profile: ProfileId) => void
  readonly forgetProfile: (gateway: string) => Promise<void>
  readonly onConnections: (view: ConnectionsView) => void
  readonly protectEdits: () => boolean
  /** Holds local dials while a `hermes update` replaces the install. */
  readonly gate: UpdateGate
  /** config.yaml `desktop.ssh_*`, once something reads them. */
  readonly ssh?: SshOptions
  /** The main window's id: only it relays between machines (`connections.dial`). */
  readonly mainWindow?: () => number | null
}

export function wireConnections(input: WireInput): {
  readonly connections: Connections
  readonly backends: Backends
  readonly oauthWindows: OAuthWindows
} {
  const { startup, children, log, env } = input
  const oauthWindows = new OAuthWindows()
  const connections: Connections = new Connections({
    store: new ConnectionStore({
      root: startup.hermesHome,
      userData: input.userData,
      decrypt: openSealed,
      log: message => log.info('connections', message),
    }),
    override:
      startup.remote !== null
        ? { kind: 'env', url: startup.remote.url.replace(/\/+$/, ''), token: startup.remote.token ?? '' }
        : startup.args.local
          ? { kind: 'local' }
          : null,
    local: localDialer({ children, log, env, locate: input.locate, gate: input.gate }),
    ssh: new SshTunnels({ children, log, env, options: input.ssh ?? SSH_DEFAULTS }),
    portalUrl: startup.portalUrl,
    authorize: oauthWindows.authorize,
    forgetSession: partition => oauthWindows.forget(partition),
    home: homedir(),
    log,
    profile: () => input.primary,
    forgetProfile: input.forgetProfile,
    onChanged: input.onConnections,
    protectEdits: input.protectEdits,
    redial: () => backends.retarget(),
    ...(input.mainWindow ? { mainWindow: input.mainWindow } : {}),
  })
  const backends = new Backends(
    input.primary,
    { log, target: () => connections.target(), onExit: input.onExit },
    input.onStatus,
  )
  const wireHeaders = () =>
    session.defaultSession.webRequest.onBeforeSendHeaders(
      { urls: ['<all_urls>'], types: ['webSocket'] },
      (details, done) => {
        const headers = connections.handshakes.take(details.url)
        done(headers ? { requestHeaders: { ...details.requestHeaders, ...headers } } : {})
      },
    )
  if (app.isReady()) wireHeaders()
  else app.once('ready', wireHeaders)
  return { connections, backends, oauthWindows }
}

/** A secret an older build sealed with the OS keychain; '' when it will not open here. */
function openSealed(secret: Doc): string {
  if (secret['encoding'] !== 'safeStorage' || typeof secret['value'] !== 'string') return ''
  try {
    return safeStorage.decryptString(Buffer.from(secret['value'], 'base64'))
  } catch {
    return ''
  }
}
