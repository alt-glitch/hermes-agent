// The word-form helpers `main`'s copy functions call (`RU_NOUN(count, one, few, many)` and kin),
// taken from `main`'s own modules so the converter can run them. Read-only over `main`.

import { createRequire } from 'node:module'

import type { Helpers } from './convert.ts'

/** Helper name → module under `src/` that defines it (exported or module-local). */
const HELPERS: Record<string, string> = {
  RU_NOUN: 'i18n/ru_plural.ts',
  RU_PLURAL: 'i18n/ru_plural.ts',
  russianNoun: 'plugins/hermes-bots/group-chat-locales.ts',
  arabicBots: 'plugins/hermes-bots/group-chat-locales.ts',
  arabicAgents: 'plugins/hermes-bots/redesign-wording.ts',
  plural: 'app/routines/routines-copy.ts',
  ruPlural: 'app/capabilities/connectors/redesign/connections-copy-intl.ts',
  resultWord: 'i18n/ru_catalog.ts'
}

export async function loadHelpers(root: string): Promise<Helpers> {
  const ts = createRequire(`${root}/package.json`)('typescript') as typeof import('typescript')
  const out: Helpers = {}
  for (const [name, file] of Object.entries(HELPERS)) {
    const path = `${root}/src/${file}`
    const mod = (await import(path)) as Record<string, unknown>
    if (typeof mod[name] === 'function') {
      out[name] = mod[name] as Helpers[string]
      continue
    }
    // Module-local: compile the declaration on its own (each one is self-contained).
    const sf = ts.createSourceFile(path, await Bun.file(path).text(), ts.ScriptTarget.Latest, true)
    let decl: string | undefined
    for (const s of sf.statements) {
      if (ts.isFunctionDeclaration(s) && s.name?.text === name) decl = s.getText()
      if (ts.isVariableStatement(s)) {
        for (const d of s.declarationList.declarations) {
          if (ts.isIdentifier(d.name) && d.name.text === name) decl = `const ${d.getText()}`
        }
      }
    }
    if (!decl) throw new Error(`helper ${name} not found in ${file}`)
    const js = ts.transpileModule(decl, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
    out[name] = new Function(`${js}\nreturn ${name}`)() as Helpers[string]
  }
  return out
}
