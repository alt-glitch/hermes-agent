/** CodeMirror owns selection, undo, composition, keyboard behavior and the
 * editor document. Key this view by document identity to open another file. */
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import {
  bracketMatching,
  defaultHighlightStyle,
  indentOnInput,
  LanguageDescription,
  syntaxHighlighting,
} from '@codemirror/language'
import { languages } from '@codemirror/language-data'
import { Compartment, EditorState } from '@codemirror/state'
import { drawSelection, EditorView, keymap, lineNumbers } from '@codemirror/view'
import { useEffect, useEffectEvent, useRef, useState } from 'react'

interface Props {
  readonly filename: string
  readonly initial: string
  readonly onChange: (next: string) => void
  readonly onSave: () => void
  readonly readOnly: boolean
}

export const CodeEditor = ({ filename, initial, onChange, onSave, readOnly }: Props) => {
  const host = useRef<HTMLDivElement>(null)
  const current = useRef<EditorView | null>(null)
  const [original] = useState(initial)
  const [mode] = useState(() => new Compartment())
  const changed = useEffectEvent(onChange)
  const save = useEffectEvent(() => {
    if (!readOnly) onSave()
  })
  useEffect(() => {
    if (!host.current) return undefined
    const language = new Compartment()
    const separator = original.includes('\r\n') ? '\r\n' : '\n'
    const state = EditorState.create({
      doc: original,
      extensions: [
        EditorState.lineSeparator.of(separator),
        history(),
        lineNumbers(),
        drawSelection(),
        indentOnInput(),
        bracketMatching(),
        keymap.of([
          ...defaultKeymap,
          ...historyKeymap,
          indentWithTab,
          {
            key: 'Mod-s',
            run: () => {
              save()
              return true
            },
          },
          {
            key: 'Mod-Enter',
            run: () => {
              save()
              return true
            },
          },
        ]),
        language.of([]),
        syntaxHighlighting(defaultHighlightStyle),
        mode.of(EditorState.readOnly.of(false)),
        EditorView.updateListener.of(update => {
          if (update.docChanged) changed(update.state.sliceDoc())
        }),
        EditorView.theme({
          '&': { height: '100%', color: 'var(--foreground)' },
          '.cm-scroller': { overflow: 'auto', fontFamily: '"JetBrains Mono", monospace', fontSize: '12px' },
          '.cm-gutters': {
            color: 'var(--ui-text-tertiary)',
            background: 'var(--ui-bg-chrome)',
            border: 'none',
          },
          '.cm-content': { caretColor: 'var(--foreground)' },
          '.cm-cursor': { borderLeftColor: 'var(--foreground)' },
        }),
      ],
    })
    const view = new EditorView({ parent: host.current, state })
    current.current = view
    const description = LanguageDescription.matchFilename(languages, filename)
    if (description)
      void description.load().then(
        extension => {
          if (view === current.current) view.dispatch({ effects: language.reconfigure(extension) })
          return undefined
        },
        () => undefined,
      )
    view.focus()
    return () => {
      current.current = null
      view.destroy()
    }
  }, [filename, original, mode])
  useEffect(() => {
    current.current?.dispatch({ effects: mode.reconfigure(EditorState.readOnly.of(readOnly)) })
  }, [readOnly, mode, filename])
  return <div ref={host} className="min-h-0 flex-1 overflow-hidden" />
}
