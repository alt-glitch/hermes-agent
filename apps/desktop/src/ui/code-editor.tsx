/**
 * The code editor (main's `components/chat/code-editor.tsx`): CodeMirror for spot edits, its
 * CodeMirror half (`code-editor-view.ts`) loaded the first time an editor mounts. It owns its
 * buffer: `initialValue` and `filePath` are read once, so a caller loads another file or discards
 * edits by remounting (a new `key`); the caller follows the text through `onChange`.
 * `framed` is main's standalone chrome for prose (SOUL.md): a rounded border, no gutter, wrapping.
 */

import { useEffect, useRef } from 'react'

import { cn } from './cn'
import type { Editor } from './code-editor-view'

export interface CodeEditorProps {
  readonly filePath: string
  readonly initialValue: string
  readonly dark: boolean
  readonly onChange: (value: string) => void
  /** Mod+S or Mod+Enter. */
  readonly onSave?: () => void
  /** Esc. */
  readonly onCancel?: () => void
  /** Edits blocked (a save in flight) without unmounting. */
  readonly disabled?: boolean
  readonly framed?: boolean
  readonly className?: string
}

export const CodeEditor = (props: CodeEditorProps) => {
  const { dark, disabled = false, framed = false, className } = props
  const host = useRef<HTMLDivElement>(null)
  const editor = useRef<Editor | null>(null)
  // The callbacks of the latest render, for an editor made once.
  const latest = useRef(props)
  useEffect(() => {
    latest.current = props
  })
  useEffect(() => {
    let gone = false
    const mount = async (): Promise<void> => {
      const { mountEditor } = await import('./code-editor-view')
      const parent = host.current
      if (gone || parent === null) return
      // Read at mount, not at the first render: the look may have changed while CodeMirror loaded.
      const now = latest.current
      editor.current = mountEditor({
        parent,
        doc: now.initialValue,
        filePath: now.filePath,
        framed,
        dark: now.dark,
        readOnly: now.disabled ?? false,
        onChange: value => latest.current.onChange(value),
        onSave: () => latest.current.onSave?.(),
        onCancel: () => {
          const cancel = latest.current.onCancel
          cancel?.()
          return cancel !== undefined
        },
      })
    }
    void mount()
    return () => {
      gone = true
      editor.current?.destroy()
      editor.current = null
    }
  }, [framed])
  useEffect(() => editor.current?.setDark(dark), [dark])
  useEffect(() => editor.current?.setReadOnly(disabled), [disabled])
  if (!framed) return <div className={cn('h-full min-h-0 overflow-hidden', className)} ref={host} />
  return (
    <div
      className={cn(
        'flex h-full min-h-0 flex-col overflow-hidden rounded-md border border-(--ui-stroke-tertiary)',
        className,
      )}
    >
      {/* The padding is on CodeMirror's mount node, outside its DOM, so its own padding cannot undo it. */}
      <div className="min-h-0 flex-1 overflow-hidden p-2" ref={host} />
    </div>
  )
}
