/**
 * The HUD's one bar: add files, the message box, the model and effort pills, the folded voice
 * menu, Send (portal) or Start voice (classic) or Stop, and the HUD's own Reset and Exit. It is
 * main's classic chat bar in HUD mode in both shells (`composer/controls.tsx`: the HUD is one
 * bar, so the model stays on it and the voice toggles fold into one menu), drawn from the
 * composer's shared parts: the attachments, the model and effort menus.
 */

import type { Attachment } from '@hermes/wire'
import { AudioLines, ChevronDown, Plus } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useEffect, useRef, useState, type ClipboardEvent } from 'react'

import { useServices } from '../app/services'
import { AttachmentStrip, dropHandlers, useAttachments } from '../composer/attachments'
import type { BusyAction } from '../composer/busy'
import { QueuePanel } from '../composer/queue-panel'
import { useSendRoute } from '../composer/use-send-route'
import type { ComposerProps } from '../conversation/chat-view'
import { useStore } from '../core/react'
import { MenuSurface } from '../menus/menu'
import { EffortMenu, ModelMenu, useEffort } from '../menus/model-menu'
import { effortShort, modelParts, providerName } from '../model/labels'
import { Codicon } from '../ui/icon'
import type { HudNotices } from './notices'

export interface HudComposerProps extends ComposerProps {
  /** The chat the bar sends into is already in the server (follow-up wording). */
  readonly inConversation: boolean
  readonly notices: HudNotices
  /** Back to the default size and place (`hud.reset`). */
  readonly onReset: () => void
  /** Leave HUD mode (`hud.close`). */
  readonly onExit: () => void
}

/** Put pasted text in as plain text at the caret (the box never takes the clipboard's markup). */
const pastePlain = (event: ClipboardEvent<HTMLDivElement>): void => {
  if (event.clipboardData.files.length > 0) return
  event.preventDefault()
  const text = event.clipboardData.getData('text/plain')
  const selection = window.getSelection()
  if (selection === null || selection.rangeCount === 0) return
  const range = selection.getRangeAt(0)
  range.deleteContents()
  const node = document.createTextNode(text)
  range.insertNode(node)
  range.setStartAfter(node)
  range.collapse(true)
  selection.removeAllRanges()
  selection.addRange(range)
}

/**
 * The resting placeholder, picked once per bar. The portal shell says a follow-up line inside a
 * chat; the classic bar keeps its starter (main picks on the runtime id, unbound at first paint).
 */
const usePlaceholder = (inConversation: boolean): string => {
  const { t, draw } = useServices()
  const [pick] = useState(() => draw('composer.placeholder'))
  const pool =
    inConversation && t.shell === 'portal'
      ? t.list('composer.followUpPlaceholders')
      : t.list('composer.newSessionPlaceholders')
  return pool[Math.floor(pick * pool.length)] ?? ''
}

/** Voice is not wired in this renderer yet: every voice entry point says so, as main does without speech-to-text. */
const useVoiceUnavailable = (notices: HudNotices): (() => void) => {
  const { t } = useServices()
  return () =>
    notices.show({
      key: 'voice-unavailable',
      title: t.t('notifications.voice.unavailable'),
      body: t.t('notifications.voice.configureSpeechToText'),
    })
}

/** The classic bar's pill chevron, an image to assistive tech as main draws it. */
const ShownChevron = () => <ChevronDown aria-hidden={false} className="hud-chevron" size={10} />

const VoiceMenu = ({ onUnavailable }: { readonly onUnavailable: () => void }) => {
  const { t } = useServices()
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger aria-label={t.t('composer.voiceControls')} className="hud-icon" type="button">
        <Codicon name="mic" />
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="menu-panel" side="bottom" sideOffset={6}>
        <DropdownMenu.Item className="menu-item" onSelect={onUnavailable}>
          <AudioLines aria-hidden className="menu-icon" size={14} />
          <span className="menu-label">{t.t('composer.startVoice')}</span>
        </DropdownMenu.Item>
        <DropdownMenu.Separator className="menu-separator" />
        <DropdownMenu.Item className="menu-item" onSelect={onUnavailable}>
          <Codicon className="menu-icon" name="mic" />
          <span className="menu-label">{t.t('composer.voiceDictation')}</span>
        </DropdownMenu.Item>
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

const EngineMenu = ({ onUnavailable }: { readonly onUnavailable: () => void }) => {
  const { t } = useServices()
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        aria-label={t.t('composer.voiceEngine')}
        className="hud-icon hud-engine"
        type="button"
      >
        <ChevronDown aria-hidden={false} size={12} />
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="menu-panel" side="bottom" sideOffset={6}>
        <DropdownMenu.Item className="menu-item" onSelect={onUnavailable}>
          <span className="menu-label">{t.t('composer.voiceEngineChained')}</span>
        </DropdownMenu.Item>
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

export const HudComposer = ({
  onSend,
  busy,
  onStop,
  live,
  card,
  inConversation,
  notices,
  onReset,
  onExit,
}: HudComposerProps) => {
  const { t, models } = useServices()
  const portal = t.shell === 'portal'
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useEffort()
  const attachments = useAttachments(null)
  const placeholder = usePlaceholder(inConversation)
  const voiceUnavailable = useVoiceUnavailable(notices)
  const box = useRef<HTMLDivElement>(null)
  const [typed, setTyped] = useState('')
  // The HUD is summoned to type into: the box takes the keyboard as it opens.
  useEffect(() => box.current?.focus(), [])

  const route = useSendRoute({ busy, card, text: typed, files: attachments.list.length })
  const payload = route.payload
  const send = (mode: BusyAction | null): void => {
    if (mode === 'stop') {
      onStop()
      return
    }
    const element = box.current
    if (element === null) return
    const outgoing = (element.innerText ?? '').trim()
    const files: readonly Attachment[] = attachments.list
    if (outgoing === '' && files.length === 0) return
    element.textContent = ''
    setTyped('')
    attachments.clear()
    void onSend(outgoing, files, mode).then(sent => {
      if (!sent && (element.textContent ?? '') === '') {
        element.textContent = outgoing
        setTyped(outgoing)
      }
      return undefined
    })
  }
  const stopShown = busy && !payload

  return (
    <div className="hud-bar" data-hud-bar {...dropHandlers(attachments)}>
      {live !== null && (
        <QueuePanel
          busy={busy}
          live={live}
          onEdit={words => {
            if (box.current === null) return
            box.current.textContent = words
            setTyped(words)
            box.current.focus()
          }}
        />
      )}
      <div className="hud-bar-surface">
        <AttachmentStrip attachments={attachments} />
        <div className="hud-bar-row">
          <button
            // main's chat bar names this button in English in every language (use-chat-bar-state.ts).
            aria-label="Add context"
            className="hud-icon hud-add"
            onClick={() => void attachments.pick()}
            type="button"
          >
            {portal ? <Plus aria-hidden size={20} strokeWidth={1.5} /> : <Codicon name="add" />}
          </button>
          <div className="hud-field">
            <div
              aria-label={t.t('composer.message')}
              aria-placeholder={placeholder}
              className="hud-input"
              contentEditable
              data-composer-input
              data-placeholder={placeholder}
              onInput={event => setTyped(event.currentTarget.textContent ?? '')}
              onKeyDown={event => {
                if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
                event.preventDefault()
                send(route.enter)
              }}
              onPaste={pastePlain}
              ref={box}
              role="textbox"
              suppressContentEditableWarning
            />
          </div>
          <div className="hud-tools">
            {current !== null && (
              <ModelMenu
                className="hud-pill"
                label={`Model · ${providerName(current.provider)}: ${current.model}`}
              >
                <span>{modelParts(current.model).name}</span>
                {!portal && <ShownChevron />}
              </ModelMenu>
            )}
            <EffortMenu
              className="hud-pill"
              label={`${t.t('shell.modelOptions.effort')}: ${effortShort(effort)}`}
            >
              <span>{effortShort(effort)}</span>
              {portal ? <Codicon name="chevron-down" /> : <ShownChevron />}
            </EffortMenu>
            <VoiceMenu onUnavailable={voiceUnavailable} />
            {stopShown ? (
              <button
                aria-label={t.t('composer.stop')}
                className={portal ? 'hud-icon hud-send' : 'hud-primary'}
                onClick={onStop}
                type="button"
              >
                <span aria-hidden className="hud-stop-glyph" />
              </button>
            ) : portal || payload ? (
              <button
                aria-label={t.t('composer.send')}
                className={portal ? 'hud-icon hud-send' : 'hud-primary'}
                disabled={!payload}
                onClick={() => send(route.enter)}
                onMouseDown={event => event.preventDefault()}
                type="button"
              >
                <Codicon name={portal ? 'newline' : 'arrow-up'} />
              </button>
            ) : (
              <span className="hud-voice-pair">
                <button
                  aria-label={t.t('composer.startVoice')}
                  className="hud-primary"
                  onClick={voiceUnavailable}
                  type="button"
                >
                  {/* An image to assistive tech, as main's classic bar draws it. */}
                  <AudioLines aria-hidden={false} size={14} />
                </button>
                <EngineMenu onUnavailable={voiceUnavailable} />
              </span>
            )}
            <button
              aria-label={t.t('titlebar.resetHudLayout')}
              className="hud-icon"
              onClick={onReset}
              title={t.t('titlebar.resetHudLayout')}
              type="button"
            >
              <Codicon name="discard" />
            </button>
            <button
              aria-label={t.t('titlebar.exitHud')}
              className="hud-icon"
              onClick={onExit}
              title={t.t('titlebar.exitHud')}
              type="button"
            >
              <Codicon name="screen-normal" />
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
