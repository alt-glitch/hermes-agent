// Loads locale files and gives a translator for one locale and shell.
//
// A locale file (apps/desktop/locales/<locale>.json) holds `messages`, the full nested catalog as
// the classic shell shows it, and `portal`, a flat map of the keys the portal shell words
// differently. A translator reads a stack of such files, last one first; within a file the portal
// shell reads `portal` before `messages`. A bundled locale is one complete file. A partial file
// (`"partial": true`, or a language pack in the same shape) is layered over English.

import { formatMessage, formatMessageParts, type MessageArgs, type MessagePart } from './format'
import type { ListKey, MessageKey } from './types'

export type Shell = 'classic' | 'portal'

export const BUNDLED_LOCALES = ['en', 'zh', 'zh-hant', 'ja', 'ar', 'ru', 'fr', 'de', 'es'] as const
export type BundledLocale = (typeof BUNDLED_LOCALES)[number]

export type Leaf = string | readonly string[]
export interface MessageTree {
  readonly [key: string]: Leaf | MessageTree
}

export interface LocaleFile {
  readonly locale: string
  readonly partial?: boolean
  readonly messages: MessageTree
  readonly portal?: Readonly<Record<string, Leaf>>
}

export interface Translator {
  readonly locale: string
  readonly shell: Shell
  /** The message for `key`, formatted with `args`; the key itself when no file has it. */
  t(key: MessageKey, args?: MessageArgs): string
  /** The same, split at placeholders whose argument is absent, for a UI that puts an element
   *  there (`{branch}` in `sidebar.projects.branchOff`). */
  parts(key: MessageKey, args?: MessageArgs): MessagePart[]
  /** Every message of a list key, each formatted with `args`; empty when no file has it. */
  list(key: ListKey, args?: MessageArgs): string[]
  /** A key built at run time (`composer.commandDescs./new`) that some file holds as one message. */
  has(key: string): key is MessageKey
}

const flattened = new WeakMap<MessageTree, ReadonlyMap<string, Leaf>>()

/** Dotted key → leaf. Keys may themselves contain dots (`keybinds.actions["session.slot.1"]`). */
export function flatten(tree: MessageTree): ReadonlyMap<string, Leaf> {
  let flat = flattened.get(tree)
  if (!flat) {
    const out = new Map<string, Leaf>()
    const walk = (node: MessageTree, prefix: string) => {
      for (const [k, v] of Object.entries(node)) {
        const key = prefix + k
        if (typeof v === 'string' || Array.isArray(v)) out.set(key, v as Leaf)
        else walk(v as MessageTree, `${key}.`)
      }
    }
    walk(tree, '')
    flat = out
    flattened.set(tree, flat)
  }
  return flat
}

/** A translator over `files` (later files win) for `locale`'s number and plural rules. */
export function createTranslator(locale: string, files: readonly LocaleFile[], shell: Shell): Translator {
  const tables: ReadonlyMap<string, Leaf>[] = []
  for (const file of files.toReversed()) {
    if (shell === 'portal' && file.portal) tables.push(new Map(Object.entries(file.portal)))
    tables.push(flatten(file.messages))
  }
  const resolve = (key: string): Leaf | undefined => {
    for (const table of tables) {
      const v = table.get(key)
      if (v !== undefined) return v
    }
    return undefined
  }
  return {
    locale,
    shell,
    t: (key, args) => {
      const v = resolve(key)
      return typeof v === 'string' ? formatMessage(v, args, locale) : key
    },
    parts: (key, args) => {
      const v = resolve(key)
      return typeof v === 'string' ? formatMessageParts(v, args, locale) : [key]
    },
    list: (key, args) => {
      const v = resolve(key)
      return Array.isArray(v) ? v.map(m => formatMessage(m, args, locale)) : []
    },
    has: (key): key is MessageKey => typeof resolve(key) === 'string',
  }
}

const FILES: Record<string, () => Promise<{ default: unknown }>> = {
  en: () => import('../../locales/en.json'),
  zh: () => import('../../locales/zh.json'),
  'zh-hant': () => import('../../locales/zh-hant.json'),
  ja: () => import('../../locales/ja.json'),
  ar: () => import('../../locales/ar.json'),
  ru: () => import('../../locales/ru.json'),
  fr: () => import('../../locales/fr.json'),
  de: () => import('../../locales/de.json'),
  es: () => import('../../locales/es.json'),
  ko: () => import('../../locales/ko.json'),
  pt: () => import('../../locales/pt.json'),
}

export const isBundledLocale = (locale: string): locale is BundledLocale =>
  (BUNDLED_LOCALES as readonly string[]).includes(locale)

/** The shipped files to layer for `locale`: its own complete file, English under a partial
 *  file, or English alone for a language the app ships nothing for. */
export async function loadLocaleFiles(locale: string): Promise<LocaleFile[]> {
  const read = async (id: string): Promise<LocaleFile> => {
    const file = FILES[id] ?? FILES['en']
    if (file === undefined) throw new Error('the English locale file is missing')
    return (await file()).default as LocaleFile
  }
  if (!FILES[locale]) return [await read('en')]
  const own = await read(locale)
  return own.partial ? [await read('en'), own] : [own]
}

/** A translator for `locale` in `shell`, with language packs (same shape, partial) on top. */
export async function loadTranslator(
  locale: string,
  shell: Shell,
  packs: readonly LocaleFile[] = [],
): Promise<Translator> {
  return createTranslator(locale, [...(await loadLocaleFiles(locale)), ...packs], shell)
}
