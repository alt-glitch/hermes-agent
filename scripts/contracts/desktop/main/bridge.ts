// The fake Electron preload bridge (`window.hermesDesktop`) for main's renderer.
//
// `installFakeBridge` runs in the page through `page.addInitScript`, before any page script, so it
// must not reference anything outside its own body: Playwright serializes the function's source.
// Every member the renderer touches is reported through the `__judgeBridgeLog` binding, so the
// judge can list what main's renderer asks of the bridge and which of those the fake lacks.
//
// Answers come from `cfg`, built from the scenario by ./wire.ts. REST goes to the judge server's
// `/__judge/api` endpoint, which answers from the same scenario.
//
// Between pages (README: "Several windows") the bridge plays main's Electron process: what main's
// preload sends to `ipcMain` for another window goes out through the runner's `__judgeRelay`
// binding to every other page, and arrives in each page's `__judgeDeliver`, which keeps only what
// main's process forwards to that window kind (main.ts `hermes:quick-entry:*`). A window request
// (`openSessionWindow`, `hud.open`) goes to the runner, which opens the page when a step asks.

export interface BridgeConfig {
  /** Origin of the judge server (static files, REST, gateway socket). */
  origin: string
  /** Profile the window's backend runs as. */
  profile: string
  /** Desktop version shown in About / updates. */
  version: string
  /** localStorage seeded before the first page script, keyed by storage key. */
  localStorage: Record<string, string>
  /** Default project directory shown in settings. */
  defaultProjectDir: string
  /** Files the agent's machine holds, by absolute path (`data:` URL or text). */
  files: Record<string, string>
  /** Recent chats main's process relays to the Quick Entry window (newest first). */
  recentSessions: { id: string; title: string }[]
  /** Which page of the scenario this is (`first`, or the name an `open` step gave it). */
  page: string
}

export function installFakeBridge(cfg: BridgeConfig): void {
  const w = window as unknown as Record<string, unknown>
  const log = (kind: string, path: string) => {
    const binding = w.__judgeBridgeLog as ((kind: string, path: string) => void) | undefined

    try {
      binding?.(kind, path)
    } catch {
      // The binding is best effort; a closed page drops it.
    }
  }

  // Seed storage once per page load, before the renderer reads it. A key already present was
  // written by the renderer in an earlier load of this same context and wins.
  try {
    const seeded = sessionStorage.getItem('__judge_seeded')

    if (!seeded) {
      for (const [key, value] of Object.entries(cfg.localStorage)) {
        localStorage.setItem(key, value)
      }

      sessionStorage.setItem('__judge_seeded', '1')
    }
  } catch {
    // Storage disabled: nothing to seed.
  }

  const noop = () => undefined
  const unsubscribe = () => noop
  const resolved = <T>(value: T) => () => Promise.resolve(value)
  const wsBase = cfg.origin.replace(/^http/, 'ws')
  // A page after the first tags its gateway socket, so a push reaches each page following a session.
  const pageQuery = cfg.page === 'first' ? '' : `&judge_page=${encodeURIComponent(cfg.page)}`

  // ---- the fake Electron process between windows
  const kind = new URLSearchParams(window.location.search).get('win') ?? 'main'
  /** Hand a message to the other pages; resolves with how many pages heard it. */
  const relay = (channel: string, payload: unknown): Promise<number> => {
    const door = w.__judgeRelay as ((channel: string, payload: unknown) => Promise<number>) | undefined

    return door ? door(channel, payload).then(heard => heard ?? 0, () => 0) : Promise.resolve(0)
  }
  const listeners = new Map<string, Set<(payload: unknown) => void>>()
  const listen =
    <T>(channel: string) =>
    (callback: (payload: T) => void) => {
      const set = listeners.get(channel) ?? new Set()
      set.add(callback as (payload: unknown) => void)
      listeners.set(channel, set)

      return () => set.delete(callback as (payload: unknown) => void)
    }
  const emit = (channel: string, payload: unknown) => {
    for (const callback of [...(listeners.get(channel) ?? [])]) {
      callback(payload)
    }
  }
  // Main's process forwards each message to one window kind (main.ts: the primary window takes
  // Quick Entry submits; the Quick Entry window takes acknowledgements and state pushes).
  const RECEIVER: Record<string, string> = {
    'quickEntry.ack': 'quick',
    'quickEntry.state': 'quick',
    'quickEntry.submit': 'main'
  }
  const pendingSubmits = new Map<string, (result: unknown) => void>()
  let submits = 0
  w.__judgeDeliver = (channel: string, payload: unknown) => {
    if (RECEIVER[channel] !== kind) {
      return
    }

    if (channel === 'quickEntry.ack') {
      const { correlationId, result } = payload as { correlationId: string; result: unknown }
      const resolve = pendingSubmits.get(correlationId)
      pendingSubmits.delete(correlationId)
      resolve?.(result)

      return
    }

    emit(channel, payload)
  }
  const connection = (profile?: null | string) => ({
    baseUrl: cfg.origin,
    connectionId: 'local',
    isFullscreen: false,
    isMaximized: false,
    logs: [],
    mode: 'local',
    nativeOverlayWidth: 0,
    profile: profile || cfg.profile,
    source: 'local',
    token: 'judge-token',
    wsUrl: `${wsBase}/api/ws?token=judge-token${pageQuery}`
  })

  const api = async (request: { path: string; method?: string; body?: unknown; profile?: null | string }) => {
    const response = await fetch(`${cfg.origin}/__judge/api`, {
      body: JSON.stringify({
        body: request.body ?? null,
        method: request.method ?? 'GET',
        path: request.path,
        profile: request.profile ?? null
      }),
      headers: { 'content-type': 'application/json' },
      method: 'POST'
    })
    const answer = (await response.json()) as { status: number; body: unknown }

    if (answer.status >= 400) {
      const error = new Error(`${answer.status}: ${JSON.stringify(answer.body)}`) as Error & { statusCode?: number }
      error.statusCode = answer.status
      throw error
    }

    return answer.body
  }

  // The machine's shared UI preferences live on the judge server so they survive reloads. The
  // snapshot must be synchronous (the preload hands it over before the app loads), hence the
  // synchronous request.
  const readPreferences = (): Record<string, string> => {
    try {
      const xhr = new XMLHttpRequest()
      xhr.open('GET', `${cfg.origin}/__judge/prefs`, false)
      xhr.send()

      return JSON.parse(xhr.responseText) as Record<string, string>
    } catch {
      return {}
    }
  }
  let preferences = { exists: true, generation: 'judge', revision: 1, values: readPreferences() as Record<string, unknown> }
  const preferenceListeners = new Set<(snapshot: typeof preferences) => void>()

  const updateStatus = {
    available: false,
    behind: 0,
    branch: 'main',
    channel: 'stable',
    checkedAt: null,
    current: cfg.version,
    error: null,
    latest: cfg.version,
    supported: true
  }

  const bridge: Record<string, unknown> = {
    api,
    applyConnectionConfig: resolved({ envOverride: false, mode: 'local', profile: null }),
    cancelBootstrap: resolved({ cancelled: false, ok: true }),
    claimAmbientCue: resolved(false),
    claimStartupLatency: resolved(null),
    cloud: {
      agentSignIn: resolved({ ok: false }),
      cancelLogin: resolved({ cancelled: false }),
      discover: resolved({ agents: [], ok: true, signedIn: false }),
      login: resolved({ cancelled: true, ok: false, signedIn: false }),
      loginUrl: resolved({ url: null }),
      logout: resolved({ ok: true, signedIn: false }),
      status: resolved({ signedIn: false })
    },
    continueBootstrapLocal: resolved({ ok: true }),
    fetchLinkTitle: resolved(''),
    findInPage: resolved({ count: 0 }),
    // The HUD window and the toggles for it in every other window.
    hud: {
      beginMove: noop,
      close: resolved({ ok: true }),
      endMove: noop,
      moveBy: noop,
      nativeDrag: false,
      onChanged: unsubscribe,
      onCursor: unsubscribe,
      onGameOverlay: unsubscribe,
      onGoto: unsubscribe,
      open: (request?: { sessionId?: null | string }) => {
        void relay('window.open', { path: request?.sessionId ? `/${encodeURIComponent(request.sessionId)}` : '/', window: 'hud' })

        return Promise.resolve({ ok: true })
      },
      resetLayout: resolved({ ok: true }),
      setBounds: noop,
      setFrost: resolved({ ok: true }),
      setIgnoreMouse: noop,
      setSession: noop
    },
    // Quick Entry: main's process replays its cached connection state to a quick window at once.
    quickEntry: {
      ackSubmit: (correlationId: string, result: unknown) => void relay('quickEntry.ack', { correlationId, result }),
      dismiss: noop,
      getSettings: resolved({ enabled: true, error: null, registered: true, shortcut: 'CommandOrControl+Shift+Space' }),
      onLateResult: unsubscribe,
      onShown: unsubscribe,
      onState: (callback: (state: { connected: boolean; sessions: { id: string; title: string }[] }) => void) => {
        callback({ connected: true, sessions: cfg.recentSessions })

        return listen<{ connected: boolean; sessions: { id: string; title: string }[] }>('quickEntry.state')(callback)
      },
      onSubmit: listen('quickEntry.submit'),
      pushState: (state: unknown) => void relay('quickEntry.state', state),
      setSettings: (patch: { enabled?: boolean; shortcut?: string }) =>
        Promise.resolve({ enabled: patch.enabled ?? true, error: null, registered: true, shortcut: patch.shortcut ?? 'CommandOrControl+Shift+Space' }),
      // main.ts `hermes:quick-entry:submit`: to the primary window by correlation id, answered by its
      // `ackSubmit`. Alone (no primary page open) it answers as before: accepted.
      submit: (payload: { target?: string; text?: string } | string) => {
        const text = typeof payload === 'string' ? payload.trim() : (payload?.text ?? '').trim()
        const target = typeof payload === 'object' && payload?.target ? payload.target : 'current'
        const correlationId = `judge-qe-${(submits += 1)}`

        return new Promise(resolve => {
          pendingSubmits.set(correlationId, resolve)
          void relay('quickEntry.submit', { correlationId, target, text }).then(heard => {
            if (!heard) {
              pendingSubmits.delete(correlationId)
              resolve({ ok: true })
            }
          })
        })
      }
    },
    // The wake-word indicator window exists only while it shows: it opens capturing.
    wakeIndicator: {
      getState: resolved('capturing'),
      onState: unsubscribe,
      setState: noop
    },
    getBootProgress: resolved({ error: null, fakeMode: false, message: 'Ready', phase: 'ready', progress: 100 }),
    getBootstrapState: resolved({
      active: false,
      bundled: false,
      completedAt: null,
      error: null,
      log: [],
      manifest: null,
      setupChoice: null,
      stages: {},
      startedAt: null,
      unsupportedPlatform: null
    }),
    getConnection: (profile?: null | string) => Promise.resolve(connection(profile)),
    getConnectionConfig: resolved({ envOverride: false, mode: 'local', profile: null }),
    getConnectionFor: (payload: { profile?: null | string }) => Promise.resolve(connection(payload?.profile)),
    getGatewayWsUrl: () => Promise.resolve(connection().wsUrl),
    getGatewayWsUrlFor: () => Promise.resolve(connection().wsUrl),
    getPathForFile: () => '',
    getProfileRoutes: (profiles: string[]) =>
      Promise.resolve((profiles || []).map(profile => ({ connectionId: 'local', profile }))),
    getRecentLogs: resolved({ lines: [], path: '/judge/logs/desktop.log' }),
    getSyncStatus: resolved(null),
    getVersion: resolved({ appVersion: cfg.version, hermesVersion: cfg.version, version: cfg.version }),
    notify: resolved(false),
    onBackendExit: unsubscribe,
    onBootProgress: unsubscribe,
    onBootstrapEvent: unsubscribe,
    onFoundInPage: unsubscribe,
    onPreviewFileChanged: unsubscribe,
    openExternal: resolved(undefined),
    // main.ts `spawnSecondaryWindow` (buildSessionWindowUrl): `?win=secondary#/<session id>`.
    openSessionWindow: (sessionId: string) => {
      void relay('window.open', { path: `/${encodeURIComponent(sessionId)}`, window: 'secondary' })

      return Promise.resolve({ ok: true })
    },
    openWindow: resolved({ ok: false, error: 'judge' }),
    probeConnectionConfig: resolved({ ok: false }),
    profile: {
      get: resolved({ profile: cfg.profile }),
      getDefault: resolved(null),
      onDefaultChanged: unsubscribe,
      remember: (name: null | string) => Promise.resolve({ profile: name }),
      set: (name: null | string) => Promise.resolve({ profile: name }),
      setDefault: (route: unknown) => Promise.resolve(route)
    },
    readClipboard: resolved(''),
    readFileDataUrl: (path: string) =>
      Promise.resolve(
        cfg.files[path]?.startsWith('data:')
          ? cfg.files[path]
          : { error: 'ENOENT', message: `No such file: ${path}`, ok: false, path }
      ),
    readFileText: (path: string) =>
      Promise.resolve(
        cfg.files[path] !== undefined && !cfg.files[path].startsWith('data:')
          ? { byteSize: cfg.files[path].length, path, text: cfg.files[path] }
          : { error: 'ENOENT', message: `No such file: ${path}`, ok: false, path }
      ),
    readDir: resolved({ entries: [], ok: true }),
    repairBootstrap: resolved({ ok: true }),
    requestMicrophoneAccess: resolved(false),
    resetBootstrap: resolved({ ok: true }),
    revalidateConnection: resolved({ ok: true, rebuilt: false }),
    revealLogs: resolved({ ok: true, path: '/judge/logs' }),
    sanitizeWorkspaceCwd: (cwd?: null | string) =>
      Promise.resolve({ cwd: cwd || cfg.defaultProjectDir, sanitized: false }),
    saveClipboardImage: resolved(''),
    saveConnectionConfig: resolved({ envOverride: false, mode: 'local', profile: null }),
    saveImageBuffer: resolved(''),
    saveImageFromUrl: resolved(false),
    savePastedText: resolved(''),
    selectPaths: resolved([]),
    settings: {
      getDefaultProjectDir: resolved({
        defaultLabel: cfg.defaultProjectDir,
        dir: null,
        resolvedCwd: cfg.defaultProjectDir
      }),
      pickDefaultProjectDir: resolved({ canceled: true, dir: null }),
      setDefaultProjectDir: (dir: null | string) => Promise.resolve({ dir })
    },
    sshConfigHosts: resolved({ hosts: [], ok: true }),
    sshResolveHost: resolved({ ok: false }),
    stopFindInPage: resolved(undefined),
    stopPreviewFileWatch: resolved(true),
    terminal: {
      attach: resolved(false),
      cwd: resolved(null),
      dispose: resolved(true),
      onData: unsubscribe,
      onExit: unsubscribe,
      resize: resolved(true),
      start: resolved({ id: 'judge-terminal', pid: 0, shell: 'bash' }),
      write: resolved(true)
    },
    testConnectionConfig: resolved({ ok: false }),
    themes: {
      fetchMarketplace: resolved({ ok: false }),
      searchMarketplace: resolved([])
    },
    uiPreferences: {
      onChanged: (callback: (snapshot: typeof preferences) => void) => {
        preferenceListeners.add(callback)

        return () => preferenceListeners.delete(callback)
      },
      read: () => Promise.resolve(preferences),
      get snapshot() {
        return preferences
      },
      write: (payload: { values?: Record<string, null | string>; seed?: boolean }) => {
        const values: Record<string, unknown> = { ...preferences.values }

        for (const [key, value] of Object.entries(payload?.values ?? {})) {
          if (payload?.seed && key in values) {
            continue
          }

          if (value === null) {
            delete values[key]
          } else {
            values[key] = value
          }
        }

        preferences = { ...preferences, revision: preferences.revision + 1, values }
        void fetch(`${cfg.origin}/__judge/prefs`, { body: JSON.stringify(values), method: 'PUT' })

        return Promise.resolve(preferences)
      }
    },
    uninstall: {
      openAppsSettings: resolved(undefined),
      run: resolved({ ok: false }),
      summary: resolved({ items: [] })
    },
    updateHold: {
      quit: resolved({ ok: true }),
      recheck: resolved({ ok: true }),
      startAnyway: resolved({ ok: true })
    },
    updates: {
      apply: resolved({ ok: false }),
      check: resolved(updateStatus),
      onProgress: unsubscribe
    },
    watchPreviewFile: resolved({ error: 'judge', ok: false }),
    windowControls: {
      close: noop,
      custom: true,
      minimize: noop,
      toggleMaximize: noop
    },
    writeClipboard: resolved(true)
  }

  // Report every member read; absent members stay absent (an optional preload member the fake does
  // not provide behaves like an older preload that lacks it), and are reported as `missing`. Only
  // the bridge's own namespaces are watched, never the data they hand out, and each namespace keeps
  // one proxy so identity comparisons hold.
  const namespaces = new WeakSet<object>()
  const proxies = new WeakMap<object, Record<string, unknown>>()
  const markNamespaces = (object: Record<string, unknown>) => {
    namespaces.add(object)

    for (const key of Object.keys(object)) {
      const descriptor = Object.getOwnPropertyDescriptor(object, key)
      const value = descriptor && 'value' in descriptor ? descriptor.value : undefined

      if (value && typeof value === 'object' && !Array.isArray(value)) {
        markNamespaces(value as Record<string, unknown>)
      }
    }
  }
  markNamespaces(bridge)

  const watch = (target: Record<string, unknown>, prefix: string): Record<string, unknown> => {
    const known = proxies.get(target)

    if (known) {
      return known
    }

    const proxy = new Proxy(target, {
      get(object, key, receiver) {
        if (typeof key !== 'string' || key === 'then' || key === 'toJSON') {
          return Reflect.get(object, key, receiver)
        }

        const path = prefix ? `${prefix}.${key}` : key
        const value = Reflect.get(object, key, receiver)

        if (value === undefined) {
          log('missing', path)

          return undefined
        }

        log('read', path)

        if (value && typeof value === 'object' && namespaces.has(value)) {
          return watch(value as Record<string, unknown>, path)
        }

        return value
      }
    })
    proxies.set(target, proxy)

    return proxy
  }

  Object.defineProperty(window, 'hermesDesktop', {
    configurable: false,
    enumerable: true,
    value: watch(bridge, ''),
    writable: false
  })
}
