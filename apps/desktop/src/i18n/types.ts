// Catalog keys, derived from the English file: the file is the only statement of the shape.

import type en from '../../locales/en.json'

export type Messages = (typeof en)['messages']

/** Dotted paths of the leaves of `T` whose value is `Leaf`. */
type KeysOf<T, Leaf, P extends string = ''> = {
  [K in keyof T & string]: T[K] extends Leaf
    ? `${P}${K}`
    : T[K] extends string | readonly unknown[]
      ? never
      : KeysOf<T[K], Leaf, `${P}${K}.`>
}[keyof T & string]

/** A key whose value is one message. */
export type MessageKey = KeysOf<Messages, string>

/** A key whose value is a list of messages (rotating placeholders, bullet lists). */
export type ListKey = KeysOf<Messages, readonly string[]>
