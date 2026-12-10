// Loads `main`'s desktop copy modules from a checkout with dependencies installed and exposes one
// uniform view of them: for each namespace, the value `main` renders at a dotted path for a
// (locale, shell). Read-only over `main`; nothing here is shipped.
//
// `useI18n()` reads React context, so the copy hooks that only exist as hooks are loaded with
// that one call swapped for a global the dump sets (a load-time transform; the checkout is
// never edited).

export const BUNDLED = ['en', 'zh', 'zh-hant', 'ja', 'ar', 'ru', 'fr', 'de', 'es'] as const
export type Locale = (typeof BUNDLED)[number]
export type Shell = 'classic' | 'portal'
export const SHELLS: readonly Shell[] = ['classic', 'portal']

type Tree = Record<string, unknown>

export interface Source {
  /** Dotted prefix of this source's keys in the new catalog ('' for the base catalog). */
  ns: string
  kind: 'base' | 'feature' | 'plugin'
  /** Module path under `src/` (for reports). */
  file: string
  /** The English tree whose leaves are this source's keys. */
  template: () => Tree
  /** The leaf value `main` resolves for `path` (relative to `ns`) in (locale, shell): a string, an
   *  array or a function. `undefined` when nothing resolves. */
  value: (locale: string, shell: Shell, path: string) => unknown
  /** What `main` renders for `path` called with `args` (functions) or read (other leaves). */
  render: (locale: string, shell: Shell, path: string, args: unknown[] | null) => unknown
  /** Leaves `main` shows in English for this locale because the locale supplies nothing. */
  untranslated: (locale: string) => Set<string>
  /** Leaves the portal shell rewords in English that this locale's own portal wording lacks. */
  portalGaps: (locale: string) => string[]
}

export const isRecord = (v: unknown): v is Tree => typeof v === 'object' && v !== null && !Array.isArray(v)

/** Leaf paths of a tree: strings, arrays and functions are leaves; records recurse. */
export function leafPaths(tree: unknown, prefix = ''): string[] {
  if (!isRecord(tree)) return prefix ? [prefix] : []
  const out: string[] = []
  for (const [k, v] of Object.entries(tree)) {
    const p = prefix ? `${prefix}\u0000${k}` : k
    if (isRecord(v)) out.push(...leafPaths(v, p))
    else out.push(p)
  }
  return out
}

/** Paths are kept as NUL-joined segments internally (some keys contain dots). */
export const segs = (path: string) => path.split('\u0000')
export const dotted = (path: string) => path.replaceAll('\u0000', '.')

function at(tree: unknown, path: string): unknown {
  let cur: unknown = tree
  for (const s of segs(path)) {
    if (!isRecord(cur)) return undefined
    cur = cur[s]
  }
  return cur
}

function call(value: unknown, args: unknown[] | null): unknown {
  return typeof value === 'function' ? (value as (...a: unknown[]) => unknown)(...(args ?? [])) : value
}

/** Leaves whose value object is the very English object (a fallback by reference), or absent. */
function fallbackLeaves(localeTree: unknown, enTree: unknown, prefix = ''): string[] {
  if (localeTree === enTree) return leafPaths(enTree, prefix)
  if (!isRecord(enTree)) {
    if (localeTree === undefined || (typeof enTree === 'function' && localeTree === enTree)) return [prefix]
    return []
  }
  const out: string[] = []
  for (const [k, v] of Object.entries(enTree)) {
    const p = prefix ? `${prefix}\u0000${k}` : k
    out.push(...fallbackLeaves(isRecord(localeTree) ? localeTree[k] : undefined, v, p))
  }
  return out
}

export async function loadMain(root: string): Promise<Source[]> {
  const src = `${root}/src`
  const g = globalThis as { __HERMES_DUMP_I18N__?: { locale: string } }

  Bun.plugin({
    name: 'desktop-locales-dump',
    setup(build) {
      build.onLoad({ filter: /\/src\/i18n\/context\.tsx$/ }, async args => {
        const text = await Bun.file(args.path).text()
        const patched = text.replace(
          'return useContext(I18nContext)',
          'return (globalThis as any).__HERMES_DUMP_I18N__ ?? useContext(I18nContext)'
        )
        if (patched === text) throw new Error('useI18n changed shape; update the dump stub')
        return { contents: patched, loader: 'tsx' }
      })
      // Vite-only asset globs some transitive modules use: no assets are needed for copy.
      build.onLoad({ filter: /\/apps\/desktop\/src\/.*(?<!context)\.tsx?$/ }, async args => {
        const text = await Bun.file(args.path).text()
        return {
          contents: text.replaceAll('import.meta.glob', '((..._: unknown[]) => ({}))'),
          loader: args.path.endsWith('x') ? 'tsx' : 'ts'
        }
      })
    }
  })

  const withLocale = <T>(locale: string, f: () => T): T => {
    const prev = g.__HERMES_DUMP_I18N__
    g.__HERMES_DUMP_I18N__ = { locale }
    try {
      return f()
    } finally {
      g.__HERMES_DUMP_I18N__ = prev
    }
  }

  const imp = (p: string) => import(`${src}/${p}`)

  // ---- base catalog: bundled locale, redesign overlay in the portal shell (registry.ts)
  const registry = await imp('i18n/registry.ts')
  const catalog = await imp('i18n/catalog.ts')
  const overrides: Record<string, Tree> = {}
  for (const l of BUNDLED) {
    if (l === 'en') continue
    const mod = await imp(`i18n/${l}.ts`)
    const name = `${l === 'zh-hant' ? 'zhHant' : l}Overrides`
    if (!isRecord(mod[name])) throw new Error(`missing ${name}`)
    overrides[l] = mod[name]
  }
  const enBase: Tree = catalog.TRANSLATIONS.en
  const redesign = await imp('i18n/redesign/index.ts')
  const overlayGaps = (overlays: Record<string, unknown>, l: string) => {
    if (l === 'en') return []
    const have = new Set(leafPaths(overlays[l] ?? {}))
    return leafPaths(overlays.en).filter(p => !have.has(p))
  }
  const baseTree = (locale: string, shell: Shell): Tree =>
    registry.resolveTranslations(locale, shell === 'portal' ? 'redesign' : 'classic')

  const sources: Source[] = [
    {
      ns: '',
      kind: 'base',
      file: 'i18n/*.ts + i18n/redesign/*.ts',
      template: () => enBase,
      value: (l, s, p) => at(baseTree(l, s), p),
      render: (l, s, p, a) => call(at(baseTree(l, s), p), a),
      untranslated: l => {
        if (l === 'en') return new Set()
        const have = new Set(leafPaths(overrides[l]))
        return new Set(leafPaths(enBase).filter(p => !have.has(p)))
      },
      portalGaps: l => overlayGaps(redesign.REDESIGN_OVERLAYS, l)
    }
  ]

  // ---- feature-local copy modules (shell-independent: none reads the presentation)
  const feature = (ns: string, file: string, get: (locale: string) => unknown) => {
    const tree = (l: string) => withLocale(l, () => get(l)) as Tree
    sources.push({
      ns,
      kind: 'feature',
      file,
      template: () => tree('en'),
      value: (l, _s, p) => at(tree(l), p),
      render: (l, _s, p, a) => call(at(tree(l), p), a),
      untranslated: l => (l === 'en' ? new Set() : new Set(fallbackLeaves(tree(l), tree('en')))),
      portalGaps: () => []
    })
  }

  const m = async (p: string) => imp(p)
  const agentSettings = await m('app/agent-settings/copy.ts')
  feature('features.agentSettings', 'app/agent-settings/copy.ts', agentSettings.agentSettingsCopy)
  const directory = await m('app/agent-settings/directory-copy.ts')
  feature('features.agentDirectory', 'app/agent-settings/directory-copy.ts', directory.agentDirectoryCopy)
  const overviewActions = await m('app/agent-settings/overview-actions-copy.ts')
  feature('features.agentOverviewActions', 'app/agent-settings/overview-actions-copy.ts', () =>
    overviewActions.useOverviewActionsCopy()
  )
  const overview = await m('app/agent-settings/overview-copy.ts')
  feature('features.agentOverview', 'app/agent-settings/overview-copy.ts', overview.agentOverviewCopy)
  const editor = await m('app/agent-settings/settings-copy.ts')
  feature('features.agentSettingsEditor', 'app/agent-settings/settings-copy.ts', editor.agentSettingsEditorCopy)
  const layout = await m('app/agent-settings/settings-layout-copy.ts')
  feature('features.agentSettingsLayout', 'app/agent-settings/settings-layout-copy.ts', () =>
    layout.useAgentSettingsLayoutCopy()
  )
  const connections = await m('app/capabilities/connectors/redesign/connections-copy.ts')
  feature('features.connections', 'app/capabilities/connectors/redesign/connections-copy*.ts', connections.connectionsCopy)
  const capPage = await m('app/capabilities/page-copy.ts')
  feature('features.capabilitiesPage', 'app/capabilities/page-copy.ts', () => capPage.useCapabilitiesPageCopy(false))
  const capability = await m('app/capabilities/ui/agent-capability-copy.ts')
  feature('features.agentCapability', 'app/capabilities/ui/agent-capability-copy.ts', capability.agentCapabilityCopy)
  const chatItems = await m('app/chat/items/chat-items-copy.ts')
  feature('features.chatItems', 'app/chat/items/chat-items-copy.ts', chatItems.chatItemsCopy)
  const hiddenAgent = await m('app/chat/sidebar/hidden-agent-copy.ts')
  feature('features.hiddenAgent', 'app/chat/sidebar/hidden-agent-copy.ts', () => hiddenAgent.useHiddenAgentCopy())
  const branch = await m('app/chat/sidebar/portal/portal-branch-copy.ts')
  feature('features.portalBranch', 'app/chat/sidebar/portal/portal-branch-copy.ts', branch.portalBranchCopyFor)
  const pinned = await m('app/chat/sidebar/portal/portal-pinned-empty.tsx')
  feature('features.portalPinnedEmpty', 'app/chat/sidebar/portal/portal-pinned-empty.tsx', () => {
    // The component renders <p>{title}</p><p>{hint}</p>; read the two texts off its element tree.
    const el = pinned.PortalPinnedEmpty() as { props: { children: unknown[] } }
    const body = el.props.children[1] as { props: { children: { props: { children: string } }[] } }
    const [title, hint] = body.props.children.map(p => p.props.children)
    return { title, hint }
  })
  const projects = await m('app/chat/sidebar/portal/portal-projects-copy.ts')
  feature('features.portalProjects', 'app/chat/sidebar/portal/portal-projects-copy.ts', projects.portalProjectsCopy)
  const newSession = await m('app/chat/sidebar/simplified-new-session-copy.ts')
  feature('features.newSession', 'app/chat/sidebar/simplified-new-session-copy.ts', () =>
    newSession.useNewSessionCopy()
  )
  const discovery = await m('app/discovery/discovery-copy.ts')
  feature('features.discovery', 'app/discovery/discovery-copy.ts', discovery.discoveryCopy)
  const firstTime = await m('app/discovery/first-time-copy.ts')
  feature('features.firstTime', 'app/discovery/first-time-copy.ts', firstTime.firstTimeCopy)
  const usage = await m('app/discovery/usage-stats-copy.ts')
  feature('features.usageStats', 'app/discovery/usage-stats-copy.ts', usage.usageStatsCopy)
  const library = await m('app/library/library-copy.ts')
  feature('features.library', 'app/library/library-copy.ts', library.libraryCopy)
  const pageFrame = await m('app/overlays/page-frame-copy.ts')
  feature('features.pageFrame', 'app/overlays/page-frame-copy.ts', () => pageFrame.usePageFrameCopy())
  const designSystem = await m('app/redesign/design-system/design-system-copy.ts')
  feature('features.designSystem', 'app/redesign/design-system/design-system-copy.ts', designSystem.designSystemCopy)
  const statusBar = await m('app/redesign/portal-status-bar-copy.ts')
  feature('features.portalStatusBar', 'app/redesign/portal-status-bar-copy.ts', () =>
    statusBar.usePortalStatusBarCopy()
  )
  const routines = await m('app/routines/routines-copy.ts')
  feature('features.routines', 'app/routines/routines-copy.ts', routines.routinesCopy)
  const advanced = await m('app/settings/appearance-advanced-copy.ts')
  feature('features.appearanceAdvanced', 'app/settings/appearance-advanced-copy.ts', advanced.appearanceAdvancedCopy)
  feature('features.readingWidth', 'app/settings/appearance-advanced-copy.ts', advanced.readingWidthLabels)
  const appearanceOverview = await m('app/settings/appearance-overview-copy.ts')
  feature(
    'features.appearanceOverview',
    'app/settings/appearance-overview-copy.ts',
    appearanceOverview.appearanceOverviewCopy
  )
  const theme = await m('app/settings/appearance-theme-copy.ts')
  feature('features.appearanceTheme', 'app/settings/appearance-theme-copy.ts', theme.appearanceThemeCopy)
  const cloud = await m('app/settings/cloud-machines-copy.ts')
  feature('features.cloudMachines', 'app/settings/cloud-machines-copy.ts', cloud.cloudMachinesCopy)
  const nav = await m('app/settings/redesign-navigation-copy.ts')
  feature('features.settingsNavigation', 'app/settings/redesign-navigation-copy.ts', nav.redesignNavigationCopy)
  const home = await m('app/settings/settings-home-copy.ts')
  feature('features.settingsHome', 'app/settings/settings-home-copy.ts', home.settingsHomeCopy)
  const pages = await m('app/settings/settings-pages-copy.ts')
  feature('features.settingsPages', 'app/settings/settings-pages-copy.ts', pages.settingsPagesCopy)
  const picker = await m('app/shell/model-picker/copy.ts')
  feature('features.modelPicker', 'app/shell/model-picker/copy.ts', picker.modelPickerCopy)

  // ---- plugin bundles, resolved the way `usePluginI18n` does (plugin-i18n.ts)
  const pluginI18n = await imp('i18n/plugin-i18n.ts')
  const bots = await m('plugins/hermes-bots/i18n.ts')
  const botsWording = await m('plugins/hermes-bots/redesign-wording.ts')
  const kanban = await m('plugins/kanban/i18n.ts')
  const plugin = (ns: string, id: string, file: string, bundles: Record<string, Tree>, redesign?: Record<string, Tree>) => {
    pluginI18n.registerPluginLocales(id, bundles, redesign ? { redesign } : {})
    const layered = (l: string, s: Shell): unknown => {
      const base = bundles[l]
      const layer = s === 'portal' ? redesign?.[l] : undefined
      if (!layer) return base
      return mergePlugin(base ?? {}, layer)
    }
    const leaf = (v: unknown) => (typeof v === 'string' || typeof v === 'function' ? v : undefined)
    sources.push({
      ns,
      kind: 'plugin',
      file,
      template: () => bundles.en,
      value: (l, s, p) => leaf(at(layered(l, s), p)) ?? leaf(at(layered('en', s), p)),
      render: (l, s, p, a) =>
        pluginI18n.translatePlugin(id, l, dotted(p), a ?? [], s === 'portal' ? 'redesign' : 'classic'),
      untranslated: l => {
        if (l === 'en') return new Set()
        return new Set(leafPaths(bundles.en).filter(p => leaf(at(bundles[l], p)) === undefined))
      },
      portalGaps: l => (redesign ? overlayGaps(redesign, l) : [])
    })
  }
  plugin('plugins.hermesBots', 'hermes-bots', 'plugins/hermes-bots/*', bots.BOTS_LOCALES, botsWording.BOTS_REDESIGN_WORDING)
  plugin('plugins.kanban', 'kanban', 'plugins/kanban/i18n.ts', kanban.KANBAN_LOCALES)

  return sources
}

function mergePlugin(base: Tree, over: Tree): Tree {
  const out: Tree = { ...base }
  for (const [k, v] of Object.entries(over)) {
    const prev = out[k]
    out[k] = isRecord(prev) && isRecord(v) ? mergePlugin(prev, v) : v
  }
  return out
}
