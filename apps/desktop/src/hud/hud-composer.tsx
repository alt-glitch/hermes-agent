/**
 * The HUD's one bar: add files, the message box, the model and effort pills, the folded voice
 * menu, Send (portal) or Start voice (classic) or Stop, and the HUD's own Reset and Exit. It is
 * main's classic chat bar in HUD mode in both shells (`composer/controls.tsx`: the HUD is one
 * bar, so the model stays on it and the voice toggles fold into one menu), drawn from the
 * composer's shared parts: the attachments, the model and effort menus.
 */

import { composing } from '../core/ime'
import type { Attachment } from '@hermes/wire'
import { IconChevronDown, IconWaveSine } from '@tabler/icons-react'
import { AudioLines, Plus } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useEffect, useRef, useState, type ClipboardEvent } from 'react'

import { useServices } from '../app/services'
import { AttachmentStrip, dropHandlers, useAttachments } from '../composer/attachments'
import type { BusyAction } from '../composer/busy'
import { QueuePanel } from '../composer/queue-panel'
import { useSendRoute } from '../composer/use-send-route'
import { DictationPreview, useDictation, type Dictation } from '../composer/dictation'
import type { ComposerProps } from '../conversation/chat-view'
import { MenuSurface } from '../menus/menu'
import { EffortMenu, ModelMenu, useModelPicker } from '../menus/model-menu'
import { effortShort, modelParts, providerName } from '../model/labels'
import { Codicon } from '../ui/icon'
import { useVoiceControls, VoiceItems, VoiceOptionsMenu, VoiceStrip } from '../voice/controls'

export interface HudComposerProps extends ComposerProps {
  /** The chat the bar sends into is already in the server (follow-up wording). */
  readonly inConversation: boolean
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

/** The classic bar's pill chevron (main's tabler glyph), an image to assistive tech as main draws it. */
const ShownChevron = () => <IconChevronDown className="hud-chevron" size={10} />

/** The HUD folds dictation, conversation and reading into a single menu. */
const VoiceMenu = ({
  dictation,
  voice,
}: {
  readonly dictation: Dictation
  readonly voice: ReturnType<typeof useVoiceControls>
}) => {
  const { t } = useServices()
  const label =
    dictation.status === 'recording'
      ? t.t('composer.stopDictation')
      : dictation.status === 'transcribing'
        ? t.t('composer.transcribingDictation')
        : t.t('composer.voiceDictation')
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        aria-label={t.t('composer.voiceControls')}
        className="hud-icon"
        data-dictation={dictation.status}
        type="button"
      >
        <Codicon name="mic" />
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="menu-panel" side="bottom" sideOffset={6}>
        <DropdownMenu.Item className="menu-item" disabled={!voice.available} onSelect={voice.toggle}>
          <AudioLines aria-hidden className="menu-icon" size={14} />
          <span className="menu-label">{t.t('composer.startVoice')}</span>
        </DropdownMenu.Item>
        <DropdownMenu.Separator className="menu-separator" />
        <DropdownMenu.Item
          className="menu-item"
          disabled={dictation.status === 'transcribing'}
          onSelect={dictation.toggle}
        >
          <Codicon className="menu-icon" name="mic" />
          <span className="menu-label">{label}</span>
        </DropdownMenu.Item>
        <VoiceItems />
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

export const HudComposer = ({
  profile,
  onSend,
  openForVoice,
  busy,
  onStop,
  live,
  card,
  inConversation,
  onReset,
  onExit,
}: HudComposerProps) => {
  const { t, toasts } = useServices()
  const portal = t.shell === 'portal'
  const picker = useModelPicker(profile, live)
  const { current, effort } = picker
  const attachments = useAttachments()
  const placeholder = usePlaceholder(inConversation)
  const box = useRef<HTMLDivElement>(null)
  const [typed, setTyped] = useState('')
  const preparing = useRef(false)
  // The HUD is summoned to type into: the box takes the keyboard as it opens.
  useEffect(() => box.current?.focus(), [])

  const route = useSendRoute({
    busy,
    card,
    text: typed,
    files: attachments.list.length + attachments.pending.length,
  })
  const payload = route.payload
  const send = (mode: BusyAction | null): void => {
    if (mode === 'stop') {
      onStop()
      return
    }
    const element = box.current
    if (element === null || attachments.uploads.state.get().length) return
    const outgoing = (element.innerText ?? '').trim()
    const files: readonly Attachment[] = attachments.list
    if (outgoing === '' && files.length === 0) return
    if (preparing.current) return
    preparing.current = true
    const clear = () => {
      preparing.current = false
      if (element.innerText.trim() !== outgoing)
        throw new Error('The draft changed. Review it before sending.')
      attachments.clear()
      element.textContent = ''
      setTyped('')
    }
    void onSend({
      text: outgoing,
      attachments: files,
      ...(mode === null ? {} : { mode }),
      prepared: clear,
      restore: () => {
        // A detached HUD or a newer draft cannot take the rejected prompt.
        if (!element.isConnected || element.textContent || files.length) return false
        element.textContent = outgoing
        setTyped(outgoing)
        return true
      },
    }).catch((error: unknown) => {
      preparing.current = false
      toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    })
  }
  const stopShown = busy && !payload
  const edit = (words: string): void => {
    if (box.current === null) return
    box.current.textContent = words
    setTyped(words)
    box.current.focus()
  }
  const typedNow = (): string => (box.current?.innerText ?? '').trim()
  const joined = (words: string): string => (typedNow() === '' ? words : `${typedNow()} ${words}`)
  const dictation = useDictation({
    text: words => edit(joined(words)),
    send: words => {
      edit(joined(words))
      send(route.enter)
    },
  })

  const voice = useVoiceControls({ busy, live, openForVoice }, dictation)
  return (
    <div className="hud-bar" data-hud-bar {...dropHandlers(attachments)}>
      {live !== null && (
        <QueuePanel
          busy={busy}
          live={live}
          onEdit={edit}
          restored={words => edit([words, typedNow()].filter(Boolean).join(' '))}
        />
      )}
      <div className="hud-bar-surface">
        <AttachmentStrip attachments={attachments} />
        <DictationPreview dictation={dictation} />
        {voice.active && (
          <div className="hud-bar-row">
            <VoiceStrip />
          </div>
        )}
        <div className="hud-bar-row" style={voice.active ? { display: 'none' } : undefined}>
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
                if (event.key !== 'Enter' || event.shiftKey || composing(event.nativeEvent)) return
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
                picker={picker}
                className="hud-pill"
                label={`Model · ${providerName(current.provider)}: ${current.model}`}
              >
                <span>{modelParts(current.model).name}</span>
                {!portal && <ShownChevron />}
              </ModelMenu>
            )}
            <EffortMenu
              picker={picker}
              key={picker.key}
              className="hud-pill"
              label={`${t.t('shell.modelOptions.effort')}: ${effortShort(effort)}`}
            >
              <span>{effortShort(effort)}</span>
              {portal ? <Codicon name="chevron-down" /> : <ShownChevron />}
            </EffortMenu>
            <VoiceMenu dictation={dictation} voice={voice} />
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
                disabled={!payload || attachments.pending.length > 0}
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
                  disabled={!voice.available}
                  onClick={voice.toggle}
                  type="button"
                >
                  {/* An image to assistive tech, as main's classic bar draws it. */}
                  <IconWaveSine size={14} />
                </button>
                <VoiceOptionsMenu className="hud-icon hud-engine" engine>
                  <IconChevronDown size={12} />
                </VoiceOptionsMenu>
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
