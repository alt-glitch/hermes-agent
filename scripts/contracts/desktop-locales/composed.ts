// Entries of `main` whose function convert.ts cannot read as it stands. Each keeps its words as a
// message in every locale: `rewrite` turns `main`'s function into an equivalent one the converter
// reads (the dump diff proves the result against `main` like every other entry); `params` declares
// the rewritten function's parameters, and `args` derives them from the entry's own arguments,
// which is what the UI passes. `why` is the note for whoever writes the call site.

import type { Param } from './main-signatures.ts'

export interface Composed {
  why: string
  rewrite: (src: string) => string
  /** Parameters of the rewritten function, when they differ from `main`'s. */
  params?: Param[]
  /** Arguments the message reads beyond `main`'s, computed from `main`'s. */
  args?: (a: Record<string, unknown>) => Record<string, unknown>
  /** `main`'s rendered value in the new shape (for the dump). */
  mainValue?: (v: unknown) => unknown
}

const num = (name: string): Param => ({ name, type: { k: 'number' }, optional: false, destructured: false })
const str = (name: string): Param => ({ name, type: { k: 'string' }, optional: false, destructured: false })
const bool = (name: string): Param => ({ name, type: { k: 'boolean' }, optional: false, destructured: false })

function must(m: RegExpExecArray | null, what: string): RegExpExecArray {
  if (!m) throw new Error(`composed rewrite: ${what} changed shape`)
  return m
}

/** `shown < total ? A : B` compares two arguments; the message selects on `partial` instead. */
const partialRewrite = (src: string) => {
  const m = must(/^\((\w+), (\w+)\) => \1 < \2 \?/.exec(src), 'shown < total')
  return `(${m[1]}, ${m[2]}, partial) => partial ?${src.slice(m[0].length)}`
}

export const COMPOSED: Record<string, Composed> = {
  'features.agentCapability.tools.offDesc': {
    why: 'Branches on shown < total (two arguments). Pass partial = shown < total with shown and total.',
    rewrite: partialRewrite,
    params: [num('shown'), num('total'), bool('partial')],
    args: a => ({ partial: (a.shown as number) < (a.total as number) })
  },
  'features.agentCapability.skills.builtInDesc': {
    why: 'Branches on shown < total (two arguments). Pass partial = shown < total with shown and total.',
    rewrite: partialRewrite,
    params: [num('shown'), num('total'), bool('partial')],
    args: a => ({ partial: (a.shown as number) < (a.total as number) })
  },
  'settings.plugins.installModal.skillsReady': {
    why: 'Takes the list of skill names. Pass count = names.length and first = names[0].',
    rewrite: src => {
      const m = must(/^\((\w+)\) => /.exec(src) ?? /^(\w+) => /.exec(src), 'skillsReady')
      const n = m[1]
      return `(count, first) => ${src
        .slice(m[0].length)
        .replaceAll(`${n}.length`, 'count')
        .replaceAll(`${n}[0]`, 'first')}`
    },
    params: [num('count'), str('first')],
    args: a => ({ count: (a.names as string[]).length, first: (a.names as string[])[0] })
  },
  'connectorsPage.tools.conflictBody': {
    why: 'Joins up to two optional clauses; rewritten as nested conditionals on theyOff and theyOn. Same arguments.',
    rewrite: src => {
      const m = must(
        /^\((\w+), (\w+)\) => \{\s*const they = \[\s*\1 > 0 \? (`(?:[^`$]|\$\{[^}]*\})*`) : "",\s*\2 > 0 \? (`(?:[^`$]|\$\{[^}]*\})*`) : ""\s*\]\.filter\(Boolean\);\s*return `\$\{they\.length > 0 \? `((?:[^`$])*)\$\{they\.join\(("[^"]*")\)\}((?:[^`$])*)` : ""\}((?:[^`$])*)`;\s*\}$/.exec(
          src.replace(/`\$\{([^`]*?)\}`/g, '`${$1}`')
        ),
        'conflictBody'
      )
      const [, off, on, a, b, pre, sep, post, tail] = m
      const sepText = JSON.parse(sep) as string
      const inner = (t: string) => t.slice(1, -1)
      return `(${off}, ${on}) => (${off} > 0 ? \`${pre}${inner(a)}\${${on} > 0 ? \`${sepText}${inner(b)}\` : ""}${post}\` : ${on} > 0 ? \`${pre}${inner(b)}${post}\` : "") + \`${tail}\``
    }
  },
  'sidebar.projects.branchOff': {
    why: 'main returns { before, after } around the branch name, which the UI renders as its own element. Now one message with a {branch} slot: format it to parts and put the element in the slot.',
    rewrite: src => {
      const m = must(/^\(\) => \(\{ after: ("(?:[^"\\]|\\.)*"), before: ("(?:[^"\\]|\\.)*") \}\)$/.exec(src), 'branchOff')
      return `(branch) => ${m[2]} + branch + ${m[1]}`
    },
    params: [str('branch')],
    mainValue: v => {
      const { before, after } = v as { before: string; after: string }
      return `${before}{branch}${after}`
    }
  }
}
