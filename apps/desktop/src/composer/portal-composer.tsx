/**
 * The portal shell's composer bar: add files, the message box with its rotating placeholder,
 * the model and effort pills, dictation and voice. The draft is a `DraftSlot` (drafts.ts).
 */

import { Layers3 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { effortShort, modelParts, providerName } from '../model/labels'
import { agentName } from '../shell/portal/chats-panel'
import { EffortMenu, ModelMenu, useEffort } from '../menus/model-menu'
import { Codicon } from '../ui/icon'
import { PixelIcon } from '../ui/pixel-icon'
import type { ComposerProps } from '../conversation/chat-view'
import { AttachMenu, AttachmentStrip, dropHandlers, useAttachments } from './attachments'
import type { BusyAction } from './busy'
import { DictationStrip, useDictation } from './dictation'
import { QueuePanel } from './queue-panel'
import { useSendRoute } from './use-send-route'
import './portal-composer.css'

/**
 * The composer's live region. It announces "Hermes is working" when a turn starts and, like
 * main's, keeps the words after the turn ends (a live region is not cleared on idle).
 */
const WorkingStatus = ({ busy }: { readonly busy: boolean }) => {
  const { t } = useServices()
  const [said, setSaid] = useState(false)
  useEffect(() => {
    if (busy) setSaid(true)
  }, [busy])
  return (
    <span aria-live="polite" className="sr-only" role="status">
      {busy || said ? t.t('composer.hermesWorking') : ''}
    </span>
  )
}

export const PortalComposer = ({ onSend, busy, onStop, live, card }: ComposerProps) => {
  const { t, models, backends } = useServices()
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useEffort()
  const [text, setText] = useState('')
  const attachments = useAttachments(null)
  const box = useRef<HTMLTextAreaElement>(null)
  // Take the keyboard only when nothing else has it (a list row the user just clicked keeps it).
  useEffect(() => {
    const active = document.activeElement
    if (active === null || active === document.body) box.current?.focus()
  }, [])
  const agent = agentName(backends.home())
  const placeholder = t.list('composer.portalPlaceholders', { agent })[0] ?? ''
  const model = current === null ? null : modelParts(current.model)
  const route = useSendRoute({ busy, card, text, files: attachments.list.length })
  const submit = (mode: BusyAction | null, words = text): void => {
    if (mode === 'stop') {
      onStop()
      return
    }
    const outgoing = words.trim()
    const files = attachments.list
    if (outgoing === '' && files.length === 0) return
    setText('')
    attachments.clear()
    void onSend(outgoing, files, mode).then(sent =>
      sent ? undefined : setText(typed => (typed === '' ? outgoing : typed)),
    )
    box.current?.focus()
  }

  // The new chat's tab shows what its composer holds (main).
  const { newChatDraft } = useServices()
  useEffect(() => {
    if (live === null) newChatDraft.set(text)
  }, [newChatDraft, live, text])
  const joined = (words: string): string => (text.trim() === '' ? words : `${text.trimEnd()} ${words}`)
  const dictation = useDictation({
    text: words => setText(joined(words)),
    send: words => submit(route.enter, joined(words)),
  })
  const micLabel =
    dictation.status === 'recording'
      ? t.t('composer.stopDictation')
      : dictation.status === 'transcribing'
        ? t.t('composer.transcribingDictation')
        : t.t('composer.dictate')

  return (
    <div className="portal-composer" {...dropHandlers(attachments)}>
      {live !== null && <QueuePanel busy={busy} live={live} onEdit={words => setText(words)} />}
      <AttachmentStrip attachments={attachments} />
      <AttachMenu
        attachments={attachments}
        className="portal-composer-add"
        onLink={url => setText(typed => (typed === '' ? url : `${typed} ${url}`))}
      />
      {dictation.status === 'idle' ? (
        <div className="portal-composer-field">
          {text === '' && (
            <span aria-hidden className="portal-composer-placeholder">
              {placeholder}
            </span>
          )}
          <textarea
            aria-label={t.t('composer.messageHermes')}
            className="portal-composer-input"
            data-composer-input
            onChange={event => setText(event.currentTarget.value)}
            onKeyDown={event => {
              if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
              event.preventDefault()
              submit(route.enter)
            }}
            ref={box}
            rows={1}
            value={text}
          />
        </div>
      ) : (
        <DictationStrip dictation={dictation} />
      )}
      <div className="portal-composer-tools">
        {current !== null && model !== null && (
          <ModelMenu
            className="portal-composer-pill portal-composer-model"
            label={`Model · ${providerName(current.provider)}: ${current.model}`}
          >
            {model.name}
          </ModelMenu>
        )}
        <EffortMenu
          className="portal-composer-pill"
          label={`${t.t('shell.modelOptions.effort')}: ${effortShort(effort)}`}
        >
          {effortShort(effort)}
          <Codicon name="chevron-down" />
        </EffortMenu>
        <button
          aria-label={micLabel}
          aria-pressed={dictation.status === 'recording'}
          className="portal-composer-icon portal-composer-mic"
          disabled={dictation.status === 'transcribing'}
          onClick={dictation.toggle}
          title={micLabel}
          type="button"
        >
          <Codicon name={dictation.status === 'recording' ? 'debug-stop' : 'mic'} />
        </button>
        <button
          aria-label={t.t('composer.voiceOptions')}
          className="portal-composer-icon portal-composer-chevron"
          disabled
          type="button"
        >
          <Codicon name="chevron-down" />
        </button>
        {route.steer && (
          <button
            aria-label={t.t('composer.steer')}
            className="portal-composer-icon"
            onClick={() => submit('steer')}
            title={t.t('composer.steer')}
            type="button"
          >
            <Codicon name="debug-step-over" />
          </button>
        )}
        {route.queue && (
          <button
            aria-label={t.t('composer.queueMessage')}
            className="portal-composer-icon portal-composer-queue"
            onClick={() => submit('queue')}
            title={t.t('composer.queueMessage')}
            type="button"
          >
            <Layers3 aria-hidden size={14} />
          </button>
        )}
        {busy ? (
          <button
            aria-label={t.t('composer.stop')}
            className="portal-composer-voice"
            onClick={onStop}
            type="button"
          >
            <Codicon name="debug-stop" />
          </button>
        ) : route.payload ? (
          <button
            aria-label={t.t('composer.send')}
            className="portal-composer-voice portal-composer-send"
            onClick={() => submit(null)}
            type="button"
          >
            <Codicon name="arrow-up" />
          </button>
        ) : (
          // Talk to Hermes waits on `voice.speak` (tools lead): drawn disabled.
          <button
            aria-label={t.t('composer.talkToHermes')}
            className="portal-composer-voice"
            disabled
            type="button"
          >
            <PixelIcon height={14} name="audio-waveform" width={14} />
          </button>
        )}
      </div>
      <WorkingStatus busy={busy} />
    </div>
  )
}
