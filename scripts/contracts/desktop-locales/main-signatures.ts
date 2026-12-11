// Reads `main`'s declared types for every function-valued copy entry: parameter names and
// parameter types, through the TypeScript checker of the checkout. The dump uses them to build
// sample arguments that reach every branch, and the converter uses the names as the message's
// named arguments. Read-only over `main`.

import { createRequire } from 'node:module'

export type Desc =
  | { k: 'number' }
  | { k: 'string' }
  | { k: 'boolean' }
  | { k: 'undefined' }
  | { k: 'null' }
  | { k: 'lit'; v: string | number | boolean }
  | { k: 'union'; of: Desc[] }
  | { k: 'object'; props: Record<string, Desc>; optional: string[] }
  | { k: 'array'; of: Desc }
  | { k: 'unknown'; text: string }

export interface Param {
  name: string
  type: Desc
  optional: boolean
  /** The parameter is an object binding pattern in the declaration (`({ a, b }) => …`). */
  destructured: boolean
}

/** Type expression per source namespace, written against the checkout's `src/`. */
export const SOURCE_TYPES: Record<string, string> = {
  '': `import('@/i18n/types').Translations`,
  'features.agentSettings': `ReturnType<typeof import('@/app/agent-settings/copy').agentSettingsCopy>`,
  'features.agentDirectory': `ReturnType<typeof import('@/app/agent-settings/directory-copy').agentDirectoryCopy>`,
  'features.agentOverviewActions': `ReturnType<typeof import('@/app/agent-settings/overview-actions-copy').useOverviewActionsCopy>`,
  'features.agentOverview': `ReturnType<typeof import('@/app/agent-settings/overview-copy').agentOverviewCopy>`,
  'features.agentSettingsEditor': `ReturnType<typeof import('@/app/agent-settings/settings-copy').agentSettingsEditorCopy>`,
  'features.agentSettingsLayout': `ReturnType<typeof import('@/app/agent-settings/settings-layout-copy').useAgentSettingsLayoutCopy>`,
  'features.connections': `ReturnType<typeof import('@/app/capabilities/connectors/redesign/connections-copy').connectionsCopy>`,
  'features.capabilitiesPage': `Required<ReturnType<typeof import('@/app/capabilities/page-copy').useCapabilitiesPageCopy>>`,
  'features.agentCapability': `ReturnType<typeof import('@/app/capabilities/ui/agent-capability-copy').agentCapabilityCopy>`,
  'features.chatItems': `ReturnType<typeof import('@/app/chat/items/chat-items-copy').chatItemsCopy>`,
  'features.hiddenAgent': `ReturnType<typeof import('@/app/chat/sidebar/hidden-agent-copy').useHiddenAgentCopy>`,
  'features.portalBranch': `ReturnType<typeof import('@/app/chat/sidebar/portal/portal-branch-copy').portalBranchCopyFor>`,
  'features.portalPinnedEmpty': `{ title: string; hint: string }`,
  'features.portalProjects': `ReturnType<typeof import('@/app/chat/sidebar/portal/portal-projects-copy').portalProjectsCopy>`,
  'features.newSession': `ReturnType<typeof import('@/app/chat/sidebar/simplified-new-session-copy').useNewSessionCopy>`,
  'features.discovery': `ReturnType<typeof import('@/app/discovery/discovery-copy').discoveryCopy>`,
  'features.firstTime': `ReturnType<typeof import('@/app/discovery/first-time-copy').firstTimeCopy>`,
  'features.usageStats': `ReturnType<typeof import('@/app/discovery/usage-stats-copy').usageStatsCopy>`,
  'features.library': `ReturnType<typeof import('@/app/library/library-copy').libraryCopy>`,
  'features.pageFrame': `ReturnType<typeof import('@/app/overlays/page-frame-copy').usePageFrameCopy>`,
  'features.designSystem': `ReturnType<typeof import('@/app/redesign/design-system/design-system-copy').designSystemCopy>`,
  'features.portalStatusBar': `ReturnType<typeof import('@/app/redesign/portal-status-bar-copy').usePortalStatusBarCopy>`,
  'features.routines': `ReturnType<typeof import('@/app/routines/routines-copy').routinesCopy>`,
  'features.appearanceAdvanced': `ReturnType<typeof import('@/app/settings/appearance-advanced-copy').appearanceAdvancedCopy>`,
  'features.readingWidth': `ReturnType<typeof import('@/app/settings/appearance-advanced-copy').readingWidthLabels>`,
  'features.appearanceOverview': `ReturnType<typeof import('@/app/settings/appearance-overview-copy').appearanceOverviewCopy>`,
  'features.appearanceTheme': `ReturnType<typeof import('@/app/settings/appearance-theme-copy').appearanceThemeCopy>`,
  'features.cloudMachines': `ReturnType<typeof import('@/app/settings/cloud-machines-copy').cloudMachinesCopy>`,
  'features.settingsNavigation': `ReturnType<typeof import('@/app/settings/redesign-navigation-copy').redesignNavigationCopy>`,
  'features.settingsHome': `ReturnType<typeof import('@/app/settings/settings-home-copy').settingsHomeCopy>`,
  'features.settingsPages': `ReturnType<typeof import('@/app/settings/settings-pages-copy').settingsPagesCopy>`,
  'features.modelPicker': `ReturnType<typeof import('@/app/shell/model-picker/copy').modelPickerCopy>`,
  'plugins.hermesBots': `import('@/plugins/hermes-bots/i18n-messages').BotsMessages`,
  'plugins.kanban': `typeof import('@/plugins/kanban/i18n').en`
}

/** `key → parameters` for every callable leaf under each namespace (keys are NUL-joined paths
 *  prefixed by the namespace, as in `main-sources.ts`). Also returns tuple element labels. */
export function readSignatures(root: string): {
  params: Record<string, Param[]>
  tuples: Record<string, (string | null)[]>
} {
  const require = createRequire(`${root}/package.json`)
  const ts = require('typescript') as typeof import('typescript')

  const configPath = `${root}/tsconfig.json`
  const config = ts.readConfigFile(configPath, ts.sys.readFile)
  const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, root)
  const entry = `${root}/src/__locale_dump_signatures__.ts`
  const names = Object.keys(SOURCE_TYPES)
  const text = names.map((ns, i) => `export declare const s${i}: ${SOURCE_TYPES[ns]}`).join('\n')

  const host = ts.createCompilerHost(parsed.options)
  const getSourceFile = host.getSourceFile.bind(host)
  host.getSourceFile = (file, lang, ...rest) =>
    file === entry ? ts.createSourceFile(file, text, lang) : getSourceFile(file, lang, ...rest)
  const fileExists = host.fileExists.bind(host)
  host.fileExists = file => file === entry || fileExists(file)

  const program = ts.createProgram([entry], { ...parsed.options, noEmit: true, types: [] }, host)
  const checker = program.getTypeChecker()
  const sf = program.getSourceFile(entry)!
  const diags = program.getSemanticDiagnostics(sf)
  if (diags.length) {
    throw new Error(diags.map(d => ts.flattenDiagnosticMessageText(d.messageText, '\n')).join('\n'))
  }

  const describe = (type: import('typescript').Type, depth = 0): Desc => {
    const f = type.flags
    if (depth > 6) return { k: 'unknown', text: checker.typeToString(type) }
    if (type.isUnion()) {
      // boolean is `true | false` inside unions; fold it back.
      const parts = type.types
      const hasTrue = parts.some(t => t.flags & ts.TypeFlags.BooleanLiteral && checker.typeToString(t) === 'true')
      const hasFalse = parts.some(t => t.flags & ts.TypeFlags.BooleanLiteral && checker.typeToString(t) === 'false')
      const rest = parts.filter(t => !(t.flags & ts.TypeFlags.BooleanLiteral && hasTrue && hasFalse))
      const of = rest.map(t => describe(t, depth + 1))
      if (hasTrue && hasFalse) of.push({ k: 'boolean' })
      return of.length === 1 ? of[0] : { k: 'union', of }
    }
    if (f & ts.TypeFlags.NumberLiteral) return { k: 'lit', v: (type as import('typescript').NumberLiteralType).value }
    if (f & ts.TypeFlags.StringLiteral) return { k: 'lit', v: (type as import('typescript').StringLiteralType).value }
    if (f & ts.TypeFlags.BooleanLiteral) return { k: 'lit', v: checker.typeToString(type) === 'true' }
    if (f & ts.TypeFlags.Number) return { k: 'number' }
    if (f & ts.TypeFlags.String) return { k: 'string' }
    if (f & ts.TypeFlags.Boolean) return { k: 'boolean' }
    if (f & ts.TypeFlags.Undefined || f & ts.TypeFlags.Void) return { k: 'undefined' }
    if (f & ts.TypeFlags.Null) return { k: 'null' }
    if (checker.isArrayType(type) || checker.isTupleType(type)) {
      const args = checker.getTypeArguments(type as import('typescript').TypeReference)
      return { k: 'array', of: describe(args[0], depth + 1) }
    }
    if (f & ts.TypeFlags.Object && !type.getCallSignatures().length) {
      const props: Record<string, Desc> = {}
      const optional: string[] = []
      for (const p of checker.getPropertiesOfType(type)) {
        const pt = checker.getTypeOfSymbol(p)
        props[p.name] = describe(checker.getNonNullableType(pt) === pt ? pt : pt, depth + 1)
        if (p.flags & ts.SymbolFlags.Optional) optional.push(p.name)
      }
      return { k: 'object', props, optional }
    }
    return { k: 'unknown', text: checker.typeToString(type) }
  }

  const params: Record<string, Param[]> = {}
  const tuples: Record<string, (string | null)[]> = {}
  const walk = (raw: import('typescript').Type, prefix: string, depth: number) => {
    if (depth > 12) return
    let type = checker.getNonNullableType(raw)
    // `string | ((…) => string)` leaves: the callable member carries the parameters.
    if (type.isUnion()) type = type.types.find(t => t.getCallSignatures().length) ?? type
    const sigs = type.getCallSignatures()
    if (sigs.length) {
      const sig = sigs[0]
      params[prefix] = sig.getParameters().map(sym => {
        const decl = sym.valueDeclaration as import('typescript').ParameterDeclaration | undefined
        const t = checker.getTypeOfSymbol(sym)
        return {
          name: sym.name,
          type: describe(t),
          optional: Boolean(decl && (decl.questionToken || decl.initializer)) || Boolean(decl?.dotDotDotToken),
          destructured: Boolean(decl && ts.isObjectBindingPattern(decl.name))
        }
      })
      return
    }
    if (checker.isTupleType(type)) {
      const target = (type as import('typescript').TypeReference).target as import('typescript').TupleType
      const labels = target.labeledElementDeclarations?.map(d => (d && ts.isNamedTupleMember(d) ? d.name.text : null))
      tuples[prefix] = labels ?? checker.getTypeArguments(type as import('typescript').TypeReference).map(() => null)
      return
    }
    // Arrays and string-keyed records: their members are described under the `*` segment.
    if (checker.isArrayType(type)) {
      walk(checker.getTypeArguments(type as import('typescript').TypeReference)[0], `${prefix}\u0000*`, depth + 1)
      return
    }
    if (type.flags & (ts.TypeFlags.Object | ts.TypeFlags.Intersection)) {
      for (const p of checker.getPropertiesOfType(type)) {
        walk(checker.getTypeOfSymbol(p), prefix ? `${prefix}\u0000${p.name}` : p.name, depth + 1)
      }
      const index = checker.getIndexTypeOfType(type, ts.IndexKind.String)
      if (index) walk(index, `${prefix}\u0000*`, depth + 1)
    }
  }

  names.forEach((ns, i) => {
    const sym = checker.getExportsOfModule(checker.getSymbolAtLocation(sf)!).find(s => s.name === `s${i}`)!
    const t = checker.getTypeOfSymbol(sym)
    walk(t, ns ? ns.split('.').join('\u0000') : '', 0)
  })
  return { params, tuples }
}

/** The entry for `key` (NUL-joined): exact, else the most specific `*` pattern that matches. */
export function lookup<T>(table: Record<string, T>, key: string): T | undefined {
  if (key in table) return table[key]
  const parts = key.split('\u0000')
  let best: { score: number; value: T } | undefined
  for (const [pattern, value] of Object.entries(table)) {
    const ps = pattern.split('\u0000')
    if (ps.length !== parts.length || !ps.every((p, i) => p === '*' || p === parts[i])) continue
    const score = ps.filter(p => p !== '*').length
    if (!best || score > best.score) best = { score, value }
  }
  return best?.value
}
