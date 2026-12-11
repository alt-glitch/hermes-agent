/**
 * The portal shell's composer bar: add files, the message box with its rotating placeholder,
 * the model and effort pills, dictation and voice. The draft is a `DraftSlot` (drafts.ts).
 */

import { Layers3 } from 'lucide-react'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { effortShort, modelParts, providerName } from '../model/labels'
import { agentName } from '../shell/portal/chats-panel'
import { EffortMenu, ModelMenu, useEffort } from '../menus/model-menu'
import { Codicon } from '../ui/icon'
import { PixelIcon } from '../ui/pixel-icon'
import type { ComposerProps } from '../conversation/chat-view'
import { AttachMenu, AttachmentStrip, dropHandlers, useAttachments } from './attachments'
import { DictationStrip, useDictation } from './dictation'
import { typingElsewhere } from './focus'
import { QueuePanel } from './queue-panel'
import { ComposerEditor } from './editor'
import { CompletionList, useComposer } from './use-composer'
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

export const PortalComposer = (props: ComposerProps) => {
  const { busy, onStop, live } = props
  const { t, models, backends } = useServices()
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useEffort()
  const attachments = useAttachments(null)
  const composer = useComposer(props, attachments)
  const { editor, text, route, submit, setText } = composer
  // An opened chat takes the keyboard, as main's does (a row just clicked hands it to the composer);
  // a field the user is typing in elsewhere (a search box, a dialog) keeps it.
  useEffect(() => {
    if (!typingElsewhere(document.activeElement)) editor.current?.focus()
  }, [editor])
  const agent = agentName(backends.home())
  const placeholder = t.list('composer.portalPlaceholders', { agent })[0] ?? ''
  const model = current === null ? null : modelParts(current.model)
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
    <div className="portal-composer" ref={composer.anchor} {...dropHandlers(attachments)}>
      {live !== null && <QueuePanel busy={busy} live={live} onEdit={setText} />}
      <AttachmentStrip attachments={attachments} />
      <AttachMenu
        attachments={attachments}
        className="portal-composer-add"
        onLink={url => setText(text === '' ? url : `${text} ${url}`)}
      />
      {dictation.status === 'idle' ? (
        <div className="portal-composer-field">
          {text === '' && (
            <span aria-hidden className="portal-composer-placeholder">
              {placeholder}
            </span>
          )}
          <ComposerEditor
            ariaLabel={t.t('composer.messageHermes')}
            className="portal-composer-input"
            initial={composer.draft}
            onChange={composer.changed}
            onKeyDown={composer.keyDown}
            ref={editor}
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
      <CompletionList anchor={composer.anchor} completion={composer.completion} />
    </div>
  )
}
