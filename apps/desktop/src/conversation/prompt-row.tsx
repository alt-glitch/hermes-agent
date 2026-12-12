/**
 * A prompt the user sent, as main draws it (`user-message.tsx`, `user-edit-composer.tsx`): the
 * bubble is a button that opens it for editing in place (Enter sends the edit, Escape or leaving
 * the field keeps the original); hovering shows when it was sent and Restore (or Stop, on the
 * prompt of the running turn). Restore asks first. Sending an edit and restoring both take the
 * conversation back to this prompt and run it again (`LiveSession.rerun`); an image it carried
 * shows as the image when this window has its bytes.
 */

import type { Attachment, MessageId } from '@hermes/wire'
import { createContext, useContext, useEffect, useRef, useState, type KeyboardEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { ConfirmDialog } from '../menus/dialogs'
import type { AttachmentView } from '../transcript/types'
import { Codicon } from '../ui/icon'
import { clockTime } from '../ui/time'
import type { PromptBlock } from './project'

/** Run a stored prompt again from its place, with these words (an edit) or its own. */
export type Rerun = (
  from: MessageId,
  text: string,
  attachments: readonly AttachmentView[],
) => Promise<string | null>

export const RerunContext = createContext<Rerun>(async () => null)

/** A stored attachment, sent again by its id (the server keeps it; its size is not needed). */
export const resent = (attachments: readonly AttachmentView[]): readonly Attachment[] =>
  attachments.map(a => ({ id: a.id, name: a.name, mime: a.mime, size: 0 }))

const Attachments = ({ attachments }: { readonly attachments: readonly AttachmentView[] }) => {
  const { previews } = useServices()
  const held = useStore(previews)
  if (attachments.length === 0) return null
  return (
    <div className="prompt-attachments">
      {attachments.map(file => {
        const src = file.mime.startsWith('image/') ? held.get(file.id) : undefined
        return src === undefined ? (
          <span className="prompt-attachment" key={file.id}>
            <Codicon name={file.mime.startsWith('image/') ? 'file-media' : 'file'} />
            <span>{file.name}</span>
          </span>
        ) : (
          <img alt={file.name} className="prompt-image" key={file.id} src={src} />
        )
      })}
    </div>
  )
}

/** The bubble opened for editing: a text field over the bubble, with Send edited message. */
const EditBubble = ({
  text,
  onSend,
  onCancel,
}: {
  readonly text: string
  readonly onSend: (text: string) => Promise<string | null>
  readonly onCancel: () => void
}) => {
  const { t } = useServices()
  const field = useRef<HTMLDivElement>(null)
  const [empty, setEmpty] = useState(text.trim() === '')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  useEffect(() => {
    const element = field.current
    if (element === null) return
    element.textContent = text
    element.focus()
    const range = document.createRange()
    range.selectNodeContents(element)
    range.collapse(false)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
  }, [text])
  const submit = async (): Promise<void> => {
    const value = field.current?.innerText.trim() ?? ''
    if (value === '' || busy) return
    setBusy(true)
    setFailure(null)
    try {
      const error = await onSend(value)
      if (error) setFailure(error)
      else onCancel()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally {
      setBusy(false)
    }
  }
  const keys = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape') {
      event.preventDefault()
      onCancel()
    } else if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void submit()
    }
  }
  return (
    <div className="prompt-edit">
      <div
        aria-label={t.t('assistant.thread.editMessage')}
        className="prompt-edit-field"
        contentEditable
        data-placeholder={t.t('assistant.thread.editMessage')}
        onBlur={event => {
          // Leaving the field for its own Send button is not leaving it.
          if (!event.currentTarget.parentElement?.contains(event.relatedTarget)) onCancel()
        }}
        onInput={event => setEmpty(event.currentTarget.innerText.trim() === '')}
        onKeyDown={keys}
        ref={field}
        role="textbox"
        suppressContentEditableWarning
      />
      <button
        aria-label={t.t('assistant.thread.sendEdited')}
        className="prompt-meta-button prompt-edit-send"
        disabled={empty || busy}
        onClick={() => void submit()}
        onPointerDown={event => event.preventDefault()}
        type="button"
      >
        <Codicon name="arrow-up" />
      </button>
      {failure && (
        <span role="alert" className="prompt-edit-error">
          {failure}
        </span>
      )}
    </div>
  )
}

/** Whether prompts are pinned, and the flip; null where the pin is not offered. */
export interface PinState {
  readonly pinned: boolean
  toggle(): void
}

const PromptPin = ({ pin }: { readonly pin: PinState }) => {
  const { t } = useServices()
  return (
    <button
      aria-label={t.t('assistant.thread.pinPrompts')}
      aria-pressed={pin.pinned}
      className="prompt-pin"
      onClick={pin.toggle}
      title={pin.pinned ? t.t('assistant.thread.unpinPrompts') : t.t('assistant.thread.pinPrompts')}
      type="button"
    >
      <Codicon name={pin.pinned ? 'pinned' : 'pin'} />
    </button>
  )
}

export const PromptRow = ({
  block,
  onStop,
  pin,
}: {
  readonly block: PromptBlock
  readonly onStop: () => void
  readonly pin: PinState | null
}) => {
  const { t, clock } = useServices()
  const rerun = useContext(RerunContext)
  const [editing, setEditing] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const from = block.stored
  return (
    <div className="prompt-row" data-editing={editing} data-pending={block.pending}>
      <div className="prompt-line">
        <div className="prompt-bubble-wrap">
          <Attachments attachments={block.attachments} />
          {editing && from !== null ? (
            <EditBubble
              onCancel={() => setEditing(false)}
              onSend={text => rerun(from, text, block.attachments)}
              text={block.text}
            />
          ) : (
            block.text !== '' && (
              <button
                aria-label={t.t('assistant.thread.editMessage')}
                className="prompt-bubble"
                onClick={() => {
                  // Finishing a drag-select is not a click to edit.
                  if (window.getSelection()?.isCollapsed === false) return
                  if (from !== null) setEditing(true)
                }}
                type="button"
              >
                <span className="prompt-text">{block.text}</span>
              </button>
            )
          )}
          {pin !== null && !editing && block.text !== '' && <PromptPin pin={pin} />}
        </div>
        {!editing && (
          <div className="prompt-meta">
            <time className="prompt-time">{clockTime(block.at, t.locale, clock())}</time>
            {block.running ? (
              <button
                aria-label={t.t('composer.stop')}
                className="prompt-meta-button"
                onClick={onStop}
                type="button"
              >
                <Codicon name="debug-stop" />
              </button>
            ) : (
              <button
                aria-label={t.t('assistant.thread.restoreCheckpoint')}
                className="prompt-meta-button"
                disabled={from === null || block.text.trim() === ''}
                onClick={() => setConfirming(true)}
                title={t.t('assistant.thread.restoreFromHere')}
                type="button"
              >
                <Codicon name="discard" />
              </button>
            )}
          </div>
        )}
      </div>
      <ConfirmDialog
        busyLabel={t.t('assistant.thread.restoreConfirm')}
        confirmLabel={t.t('assistant.thread.restoreConfirm')}
        description={t.t('assistant.thread.restoreBody')}
        failedLabel={t.t('assistant.thread.restoreBody')}
        onConfirm={async () => {
          if (from !== null) await rerun(from, block.text, block.attachments)
        }}
        onOpenChange={setConfirming}
        open={confirming}
        title={t.t('assistant.thread.restoreTitle')}
      />
    </div>
  )
}
