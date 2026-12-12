/**
 * The portal shell's composer bar: add files, the message box with its rotating placeholder,
 * the model and effort pills, dictation and voice. The draft is a `DraftSlot` (drafts.ts).
 */

import { Layers3 } from 'lucide-react'
import { useEffect, useState } from 'react'

import { useVoiceControls, VoiceStrip, VoiceOptionsMenu } from '../voice/controls'
import { useChatTab } from '../app/chat-profile'
import { useStore } from '../core/react'
import { useServices } from '../app/services'
import { effortShort, modelParts, providerName } from '../model/labels'
import { useAgentName } from '../profiles/agent-name'
import { EffortMenu, ModelMenu, useModelPicker } from '../menus/model-menu'
import { Codicon } from '../ui/icon'
import { Button } from '../ui/button'
import { PixelIcon } from '../ui/pixel-icon'
import type { ComposerProps } from '../conversation/chat-view'
import { AttachMenu, AttachmentStrip, dropHandlers, useAttachments } from './attachments'
import { DictationStrip, useDictation } from './dictation'
import type { RestoredDraftNotice } from './gone'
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

const RestoredDraft = ({
  notice,
  clear,
}: {
  readonly notice: RestoredDraftNotice
  readonly clear: () => void
}) => {
  const { t, toasts } = useServices()
  if (!useStore(notice.visible)) return null
  return (
    <div className="composer-status" data-slot="composer-restored-draft" role="status">
      <div className="composer-queue-row">
        <span className="composer-queue-text">{t.t('composer.restoredDraftNotice')}</span>
        <Button
          variant="ghost"
          size="xs"
          onClick={() => {
            try {
              if (notice.undo()) clear()
            } catch (error) {
              toasts.show({
                kind: 'error',
                message: error instanceof Error ? error.message : t.t('common.error'),
              })
            }
          }}
        >
          {t.t('composer.restoredDraftUndo')}
        </Button>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={t.t('common.close')}
          onClick={() => notice.visible.set(false)}
        >
          <Codicon name="close" />
        </Button>
      </div>
    </div>
  )
}
export const PortalComposer = (props: ComposerProps) => {
  const { busy, onStop, live } = props
  const { t, workspace } = useServices()
  const tab = useChatTab()
  const restored = live === null ? workspace.tabs.restored.get(tab) : null
  const active = useStore(workspace.tabs.active, current => current.key === tab.key)
  const picker = useModelPicker(props.profile, live)
  const { current, effort } = picker
  const attachments = useAttachments()
  const blocked = attachments.pending.length > 0 || attachments.unsaved !== null
  const composer = useComposer(props, attachments)
  const { editor, text, route, submit, setText } = composer
  const agent = useAgentName(props.profile)
  const placeholder = t.list('composer.portalPlaceholders', { agent })[0] ?? ''
  const model = current === null ? null : modelParts(current.model)
  const joined = (words: string): string => (text.trim() === '' ? words : `${text.trimEnd()} ${words}`)
  const dictation = useDictation({
    text: words => setText(joined(words)),
    send: words => submit(route.enter, joined(words)),
  })
  const voice = useVoiceControls(props, dictation)
  if (voice.active)
    return (
      <div className="portal-composer">
        <VoiceStrip />
      </div>
    )
  const micLabel =
    dictation.status === 'recording'
      ? t.t('composer.stopDictation')
      : dictation.status === 'transcribing'
        ? t.t('composer.transcribingDictation')
        : t.t('composer.dictate')

  return (
    <div
      data-tour={active ? 'composer' : undefined}
      className="portal-composer"
      ref={composer.anchor}
      {...dropHandlers(attachments)}
    >
      {restored && <RestoredDraft notice={restored} clear={() => setText('')} />}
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
            tour={active}
            picker={picker}
            className="portal-composer-pill portal-composer-model"
            label={`Model · ${providerName(current.provider)}: ${current.model}`}
          >
            {model.name}
          </ModelMenu>
        )}
        <EffortMenu
          picker={picker}
          key={picker.key}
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
        <VoiceOptionsMenu className="portal-composer-icon portal-composer-chevron">
          <Codicon name="chevron-down" />
        </VoiceOptionsMenu>
        {route.steer && (
          <button
            aria-label={t.t('composer.steer')}
            disabled={blocked}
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
            disabled={blocked}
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
            disabled={blocked}
            className="portal-composer-voice portal-composer-send"
            onClick={() => submit(null)}
            type="button"
          >
            <Codicon name="arrow-up" />
          </button>
        ) : (
          <button
            aria-label={t.t('composer.talkToHermes')}
            className="portal-composer-voice"
            disabled={!voice.available}
            onClick={voice.toggle}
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
