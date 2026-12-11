/**
 * The CodeMirror half of the code editor (`code-editor.tsx` loads this file the first time an
 * editor mounts, so nothing of CodeMirror is in the window's first chunk). Main's small surface for
 * spot edits, not an IDE: line numbers (none when framed), history, selection, bracket matching,
 * auto-indent, and the file's language, its grammar loaded by file name on demand. Mod+S and
 * Mod+Enter save, Esc cancels; the light or dark theme changes without losing the cursor.
 */

import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, indentOnInput, LanguageDescription } from '@codemirror/language'
import { languages } from '@codemirror/language-data'
import { Compartment, EditorState } from '@codemirror/state'
import { drawSelection, EditorView, keymap, lineNumbers } from '@codemirror/view'

import { githubEditorTheme } from './code-editor-theme'

export interface EditorOptions {
  readonly parent: HTMLElement
  readonly doc: string
  readonly dark: boolean
  readonly readOnly: boolean
  /** Prose (SOUL.md, skills, memories): no gutter, no line inset, long lines wrap. */
  readonly framed: boolean
  readonly filePath: string
  onChange(value: string): void
  onSave(): void
  /** Esc; false: Esc does what CodeMirror does with it. */
  onCancel(): boolean
}

export interface Editor {
  setDark(dark: boolean): void
  setReadOnly(readOnly: boolean): void
  focus(): void
  destroy(): void
}

// Main's geometry, so the editor sits where its read view did: mono 0.7rem on 1.25rem rows,
// a 2.25rem gutter, a 0.625rem line inset.
const MONO = 'var(--font-mono)'
const ROW = '1.25rem'
const SIZE = '0.7rem'

const LAYOUT = EditorView.theme({
  '&': { WebkitFontSmoothing: 'antialiased', backgroundColor: 'transparent', height: '100%' },
  '.cm-content': { fontFamily: MONO, fontSize: SIZE, fontWeight: '400', lineHeight: ROW, padding: '0' },
  '.cm-gutters': {
    backgroundColor: 'transparent',
    border: 'none',
    color: 'color-mix(in oklab, var(--muted-foreground) 55%, transparent)',
    fontFamily: MONO,
    fontSize: SIZE,
  },
  // Two classes, to beat CodeMirror's own `.cm-lineNumbers .cm-gutterElement`.
  '.cm-lineNumbers .cm-gutterElement': {
    boxSizing: 'border-box',
    fontVariantNumeric: 'tabular-nums',
    lineHeight: ROW,
    minWidth: '2.25rem',
    padding: '0 0.5rem 0 0',
    textAlign: 'right',
  },
  '.cm-line': { fontFamily: MONO, fontSize: SIZE, lineHeight: ROW, padding: '0 0.625rem' },
  '.cm-scroller': { fontFamily: MONO, fontSize: SIZE, lineHeight: ROW, overflow: 'auto' },
})

const FRAMED = [EditorView.lineWrapping, EditorView.theme({ '.cm-line': { padding: '0' } })]

const baseName = (path: string): string => path.split(/[\\/]/).findLast(part => part !== '') ?? path

export const mountEditor = (options: EditorOptions): Editor => {
  const language = new Compartment()
  const theme = new Compartment()
  const readOnly = new Compartment()
  const save = (): boolean => {
    options.onSave()
    return true
  }
  const view = new EditorView({
    parent: options.parent,
    state: EditorState.create({
      doc: options.doc,
      extensions: [
        options.framed ? [] : lineNumbers(),
        history(),
        drawSelection(),
        indentOnInput(),
        bracketMatching(),
        keymap.of([
          ...defaultKeymap,
          ...historyKeymap,
          indentWithTab,
          { key: 'Mod-s', preventDefault: true, run: save },
          { key: 'Mod-Enter', preventDefault: true, run: save },
          { key: 'Escape', run: () => options.onCancel() },
        ]),
        language.of([]),
        theme.of(githubEditorTheme(options.dark)),
        readOnly.of(EditorState.readOnly.of(options.readOnly)),
        EditorView.updateListener.of(update => {
          if (update.docChanged) options.onChange(update.state.doc.toString())
        }),
        LAYOUT,
        options.framed ? FRAMED : [],
      ],
    }),
  })
  let destroyed = false
  const description = LanguageDescription.matchFilename(languages, baseName(options.filePath))
  if (description !== null)
    void description.load().then(support => {
      if (!destroyed) view.dispatch({ effects: language.reconfigure(support) })
      return support
    })
  view.focus()
  return {
    setDark: dark => view.dispatch({ effects: theme.reconfigure(githubEditorTheme(dark)) }),
    setReadOnly: value => view.dispatch({ effects: readOnly.reconfigure(EditorState.readOnly.of(value)) }),
    focus: () => view.focus(),
    destroy: () => {
      destroyed = true
      view.destroy()
    },
  }
}
