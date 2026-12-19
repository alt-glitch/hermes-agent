/**
 * Editing in a page: the renderer draws its own context menu (translated with the rest of the
 * app) and asks main for what only Chromium can do: the edit commands, the spell checker's
 * facts for the word under the pointer, its custom dictionary, and copying the image there.
 */

import * as s from '../schema.ts'
import { out, push, send } from '../define.ts'

export interface Spelling {
  /** The misspelled word under the pointer in an editable field. */
  readonly word: string
  readonly suggestions: readonly string[]
}

// One word: letters, marks, digits; apostrophes and hyphens only inside.
export const spellWord = s.string({
  min: 1,
  max: 64,
  pattern: /^[\p{L}\p{M}\p{N}](?:[\p{L}\p{M}\p{N}'’-]*[\p{L}\p{M}\p{N}])?$/u,
})

export const editChannels = {
  'edit.run': send(
    s.object({
      action: s.literal(
        'undo',
        'redo',
        'cut',
        'copy',
        'paste',
        'pasteAsPlainText',
        'delete',
        'selectAll',
        'copyImage',
      ),
    }),
  ),
  /** Replace the misspelling with `word`, or add `word` to (or remove it from) the dictionary. */
  'edit.spell': send(s.object({ action: s.literal('replace', 'learn', 'forget'), word: spellWord })),
  'edit.spelling': push(out<Spelling>()),
} as const
