/**
 * Portal composer controls include the draft in the message box, the `/` and `@` list over it,
 * and what Enter does with the draft. A line that starts with a command the app offers runs it
 * (`runs: "server"` through the chat, `/new` by the app itself) whatever the agent is doing; any
 * other draft is a prompt, sent the way the busy routing says (`busy.ts`). A prompt the server
 * refuses comes back into an empty box.
 */

import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'

import { contextPaths } from '../conversation/references'
import { useChatTab } from '../app/chat-profile'
import { useStore } from '../core/react'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import type { ComposerProps } from '../conversation/chat-view'
import type { Attachments } from './attachments'
import type { BusyAction } from './busy'
import { CompletionList, useChatFolder, useCompletion, type Completion } from './completion'
import { emptyDraft, insertText, outgoing, type Draft } from './draft'
import type { EditorHandle } from './editor'
import { skinCommand } from './skin'
import { answerHere, clientAction, commandOf, desktopCommands } from './slash'
import { useSendRoute, type SendRoute } from './use-send-route'
import { reportSlash } from '../telemetry/reports'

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
  submit(mode: BusyAction | null): void
  dictate(words: string, send: boolean): void
  /** Replace the box's contents with plain words. */
  setText(words: string): void
}

const textDraft = (words: string): Draft => insertText(emptyDraft, 0, words)

export const useComposer = (props: ComposerProps, attachments: Attachments): ComposerState => {
  const { onSend, onCommand, onStop, busy, card, live } = props
  const { workspace, t, toasts, skillDraft, slashCommands } = useServices()
  const tab = useChatTab()
  const { profile, buffer } = tab
  const focused = useStore(workspace.tabs.active, active => active === tab)
  const picked = useStore(skillDraft)
  const { newChat, context } = useCommands()
  const editor = useRef<EditorHandle>(null)
  const preparing = useRef(false)
  const anchor = useRef<HTMLDivElement>(null)
  const draft = useStore(buffer.state, s => s.draft)
  const [caret, setCaret] = useState<number | null>(null)
  const text = outgoing(draft).text
  const cwd = useChatFolder(live?.id ?? null, profile)
  const completion = useCompletion({
    draft,
    caret,
    profile,
    cwd,
    session: live?.id ?? null,
    apply: edit => editor.current?.replace(edit.from, edit.to, edit.insert),
  })
  const route = useSendRoute({
    busy,
    card,
    text,
    files: attachments.list.length + attachments.pending.length,
  })

  // When a split mounts, only the focused pane may claim an unowned keyboard.
  useEffect(() => {
    const active = document.activeElement
    if (focused && (active === null || active === document.body)) editor.current?.focus()
  }, [focused])

  useEffect(() => {
    if (
      !focused ||
      live !== null ||
      picked?.profile !== profile ||
      skillDraft.get() !== picked ||
      editor.current === null
    )
      return
    skillDraft.set(null)
    editor.current.set(insertText(buffer.state.get().draft, 0, `${picked.command} `))
    editor.current.focus()
  }, [buffer, focused, live, picked, profile, skillDraft])

  // Without the box (dictation shows in its place) the draft waits here for the box's return.
  const show = (next: Draft): void => {
    if (editor.current !== null) return editor.current.set(next)
    buffer.edit(next)
    setCaret(null)
  }

  const submit = (mode: BusyAction | null, reviewed?: Draft): void => {
    if (mode === 'stop') {
      onStop()
      return
    }
    if (buffer.uploads.state.get().length || buffer.unsaved.get()) return
    if (preparing.current) return
    const original = buffer.state.get()
    const sent = original.draft
    const line = outgoing(sent).text.trim()
    const files = original.files
    if (line === '' && files.length === 0) return
    // Until the session is ready and its exact request has been journaled,
    // closing the window still leaves the user's original draft on disk.
    preparing.current = true
    const clear = () => {
      preparing.current = false
      if (buffer.state.get() !== original) throw new Error('The draft changed. Review it before sending.')
      buffer.clear()
      setCaret(null)
    }
    const failed = (error: unknown) => {
      preparing.current = false
      toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    }
    const send = (command: ReturnType<typeof commandOf>) => {
      if (buffer.state.get() !== original) {
        preparing.current = false
        return
      }
      const skill = command?.category === 'Skills'
      if (command !== null) reportSlash(context.services.backends, profile, command.name)
      // A command main's desktop answers itself (no surface here, /model) is the chat's to answer.
      const here = files.length === 0 && command === null && answerHere(line) !== null
      if (here || (files.length === 0 && command !== null && !skill)) {
        try {
          clear()
        } catch (error) {
          failed(error)
          return
        }
        if (command === null) void onCommand(line)
        else if (clientAction(command) === 'new') newChat()
        else if (clientAction(command) === 'skin') void skinCommand(context.services, profile, line.slice(5))
        else if (command.name === 'backup') {
          const [, action, archiveProfile] = line.split(/\s+/)
          switch (action?.toLowerCase()) {
            case 'import':
              void context.transfer.pickImport()
              break
            case 'export':
              void context.transfer.pickExport(archiveProfile)
              break
            default:
              toasts.show({ kind: 'info', message: t.t('promptNotices.desktopCommands.backupUsage') })
          }
        } else void onCommand(line)
        return
      }
      // A recognition result may itself contain @file syntax. Only expand
      // paths the user could review before pressing Stop and send.
      const paths = contextPaths(reviewed ?? sent)
      const destination = (skill || paths.length > 0) && mode === 'steer' ? 'queue' : mode
      void onSend({
        text: line,
        attachments: files,
        skill,
        contextPaths: paths,
        ...(destination === null ? {} : { mode: destination }),
        prepared: clear,
        draft: sent,
        restore: (scope, request) => buffer.restoreOnce(scope, request, sent, files),
      }).catch(failed)
    }
    const command = commandOf(completion.commands, line)
    const catalog = slashCommands(profile, cwd)
    // A pasted "/skill words" skips autocomplete. Resolve it before dispatching the first turn.
    if (line.startsWith('/') && command === null && catalog.state.get().value === null) {
      void catalog
        .load(profile)
        .then(() => send(commandOf(desktopCommands(catalog.state.get().value?.commands ?? []), line)))
    } else send(command)
  }

  return {
    editor,
    draft,
    anchor,
    text,
    route,
    completion,
    changed: (next, at) => {
      if (next !== buffer.state.get().draft) buffer.edit(next)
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
    dictate: (words, send) => {
      // The recording strip replaces the editor. Persist its words first,
      // then route the actual draft, never an empty Enter that stops a turn.
      const reviewed = buffer.state.get().draft
      if (words) buffer.dictate(words)
      if (!send) return
      const current = buffer.state.get()
      const line = outgoing(current.draft).text.trim()
      // A slash or argument recognized from audio can run a command.
      // Leave it visible for an explicit send.
      if (words && line.startsWith('/')) return
      if (line || current.files.length) submit(route.forDraft(line, current.files.length), reviewed)
    },
    setText: words => show(textDraft(words)),
  }
}

export { CompletionList }
