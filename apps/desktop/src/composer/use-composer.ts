/**
 * What both shells' composers share: the draft in the message box, the `/` and `@` list over it,
 * and what Enter does with the draft. A line that starts with a command the app offers runs it
 * (`runs: "server"` through the chat, `/new` by the app itself) whatever the agent is doing; any
 * other draft is a prompt, sent the way the busy routing says (`busy.ts`). A prompt the server
 * refuses comes back into an empty box.
 */

import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import type { ComposerProps } from '../conversation/chat-view'
import type { Attachments } from './attachments'
import type { BusyAction } from './busy'
import { CompletionList, useChatFolder, useCompletion, type Completion } from './completion'
import { emptyDraft, insertText, isEmptyDraft, outgoing, type Draft } from './draft'
import type { EditorHandle } from './editor'
import { clientAction, commandOf } from './slash'
import { useSendRoute, type SendRoute } from './use-send-route'

export interface ComposerState {
  readonly editor: RefObject<EditorHandle | null>
  /** The draft now (the box's `initial` when it mounts again). */
  readonly draft: Draft
  /** The composer's outer box: the completion list sits against it. */
  readonly anchor: RefObject<HTMLDivElement | null>
  /** The words the box holds, chips as the text they stand for. */
  readonly text: string
  readonly route: SendRoute
  readonly completion: Completion
  /** The box changed (the editor's `onChange`). */
  changed(draft: Draft, caret: number | null): void
  /** The box's keys: the list's first, then Enter sends. */
  keyDown(event: KeyboardEvent): void
  /** Send what the box holds (or `words` in its place) the way `mode` says. */
  submit(mode: BusyAction | null, words?: string): void
  /** Replace the box's contents with plain words. */
  setText(words: string): void
}

const textDraft = (words: string): Draft => insertText(emptyDraft, 0, words)

export const useComposer = (props: ComposerProps, attachments: Attachments): ComposerState => {
  const { onSend, onCommand, onStop, busy, card, live } = props
  const { newChatDraft, t, toasts } = useServices()
  const { newChat, context } = useCommands()
  const editor = useRef<EditorHandle>(null)
  const anchor = useRef<HTMLDivElement>(null)
  const [draft, setDraft] = useState<Draft>(emptyDraft)
  const [caret, setCaret] = useState<number | null>(null)
  const current = useRef<Draft>(emptyDraft)
  const text = outgoing(draft).text
  const cwd = useChatFolder(live?.id ?? null)
  const completion = useCompletion({
    draft,
    caret,
    profile: null,
    cwd,
    apply: edit => editor.current?.replace(edit.from, edit.to, edit.insert),
  })
  const route = useSendRoute({ busy, card, text, files: attachments.list.length })

  // The new chat's tab shows what its composer holds (main).
  useEffect(() => {
    if (live === null) newChatDraft.set(text)
  }, [newChatDraft, live, text])

  // Without the box (dictation shows in its place) the draft waits here for the box's return.
  const show = (next: Draft): void => {
    if (editor.current !== null) return editor.current.set(next)
    current.current = next
    setDraft(next)
    setCaret(null)
  }

  const submit = (mode: BusyAction | null, words?: string): void => {
    if (mode === 'stop') {
      onStop()
      return
    }
    const sent = words === undefined ? current.current : textDraft(words)
    const line = outgoing(sent).text.trim()
    const files = attachments.list
    if (line === '' && files.length === 0) return
    const command = files.length === 0 ? commandOf(completion.commands, line) : null
    show(emptyDraft)
    if (command !== null) {
      if (clientAction(command) === 'new') newChat()
      else if (command.name === 'backup') {
        const [, action, profile] = line.split(/\s+/)
        switch (action?.toLowerCase()) {
          case 'import':
            void context.transfer.pickImport()
            break
          case 'export':
            void context.transfer.pickExport(profile)
            break
          default:
            toasts.show({ kind: 'info', message: t.t('promptNotices.desktopCommands.backupUsage') })
        }
      } else void onCommand(line)
      return
    }
    attachments.clear()
    void onSend(line, files, mode).then(ok => {
      if (!ok && isEmptyDraft(current.current)) show(sent)
      return undefined
    })
  }

  return {
    editor,
    draft,
    anchor,
    text,
    route,
    completion,
    changed: (next, at) => {
      current.current = next
      setDraft(next)
      setCaret(at)
    },
    keyDown: event => {
      if (completion.keyDown(event)) {
        event.preventDefault()
        return
      }
      if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
      event.preventDefault()
      submit(route.enter)
    },
    submit,
    setText: words => show(textDraft(words)),
  }
}

export { CompletionList }
