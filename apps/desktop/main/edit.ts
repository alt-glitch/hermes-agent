/**
 * The trusted half of the renderer's context menu (`ipc/features/edit.ts`): Chromium's edit
 * commands on the caller's page, its spell checker (seeded with the system locale), and copying
 * the image where the menu was opened.
 */

import { app, session } from 'electron'
import type { WebContents } from 'electron'
import type { Caller, HandlersOf } from '@hermes/desktop-ipc'
import type { editChannels } from '../ipc/features/edit.ts'
import { push } from './ipc.ts'

export interface EditDeps {
  /** The page of a window of ours, or null. */
  readonly contentsOf: (caller: Caller) => WebContents | null
  readonly isOurs: (contents: WebContents) => boolean
}

export class Editing {
  readonly #deps: EditDeps
  readonly #pointer = new WeakMap<WebContents, { readonly x: number; readonly y: number }>()

  constructor(deps: EditDeps) {
    this.#deps = deps
    app.on('web-contents-created', (_event, contents) => {
      contents.on('context-menu', (_e, params) => {
        if (!this.#deps.isOurs(contents)) return
        this.#pointer.set(contents, { x: params.x, y: params.y })
        if (params.isEditable && params.misspelledWord !== '') {
          push(contents, 'edit.spelling', {
            word: params.misspelledWord,
            suggestions: params.dictionarySuggestions,
          })
        }
      })
    })
  }

  /** Chromium's own dictionaries follow the system language (macOS uses its native checker). */
  seedLanguages(): void {
    const available = session.defaultSession.availableSpellCheckerLanguages
    const wanted = [app.getLocale(), app.getLocale().split('-')[0] ?? '', 'en-US']
    const chosen = wanted.find(language => available.includes(language))
    if (chosen !== undefined) session.defaultSession.setSpellCheckerLanguages([chosen])
  }

  handlers(): HandlersOf<typeof editChannels> {
    const page = (caller: Caller): WebContents => {
      const contents = this.#deps.contentsOf(caller)
      if (contents === null) throw new Error('That window is gone.')
      return contents
    }
    return {
      'edit.run': ({ action }, caller) => {
        const contents = page(caller)
        if (action === 'copyImage') {
          const at = this.#pointer.get(contents)
          if (at !== undefined) contents.copyImageAt(at.x, at.y)
        } else if (action === 'pasteAsPlainText') contents.pasteAndMatchStyle()
        else contents[action]()
      },
      'edit.spell': ({ action, word }, caller) => {
        const contents = page(caller)
        if (action === 'replace') contents.replaceMisspelling(word)
        else if (action === 'learn') contents.session.addWordToSpellCheckerDictionary(word)
        else contents.session.removeWordFromSpellCheckerDictionary(word)
      },
    }
  }
}
