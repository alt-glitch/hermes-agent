/**
 * The portal shell's composer bar: add files, the message box with its rotating placeholder,
 * the model and effort pills, dictation and voice. The draft is a `DraftSlot` (drafts.ts).
 */

import type { Attachment } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { effortShort, modelParts, providerName } from '../model/labels'
import { agentName } from '../shell/portal/chats-panel'
import { Codicon } from '../ui/icon'
import { AttachMenu, AttachmentStrip, dropHandlers, useAttachments } from './attachments'
import './portal-composer.css'

const DEFAULT_EFFORT = 'medium'

export interface ComposerProps {
  /** Send the text and files; resolves false when it was refused (both stay). */
  readonly onSend: (text: string, attachments: readonly Attachment[]) => Promise<boolean>
  /** The agent is working: the voice button becomes Stop. */
  readonly busy: boolean
  readonly onStop: () => void
}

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
    <span className="sr-only" role="status">
      {busy || said ? t.t('composer.hermesWorking') : ''}
    </span>
  )
}

export const PortalComposer = ({ onSend, busy, onStop }: ComposerProps) => {
  const { t, models, config, backends } = useServices()
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useStore(config.state, state => {
    const value = state.value?.values['agent.reasoning_effort']
    return typeof value === 'string' && value !== '' ? value : DEFAULT_EFFORT
  })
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

  return (
    <div className="portal-composer" {...dropHandlers(attachments)}>
      <AttachmentStrip attachments={attachments} />
      <AttachMenu
        attachments={attachments}
        className="portal-composer-add"
        onLink={url => setText(typed => (typed === '' ? url : `${typed} ${url}`))}
      />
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
            const outgoing = text.trim()
            const files = attachments.list
            if (outgoing === '' && files.length === 0) return
            setText('')
            attachments.clear()
            void onSend(outgoing, files).then(sent =>
              sent ? undefined : setText(typed => (typed === '' ? outgoing : typed)),
            )
          }}
          ref={box}
          rows={1}
          value={text}
        />
      </div>
      <div className="portal-composer-tools">
        {current !== null && model !== null && (
          <button
            aria-label={`Model · ${providerName(current.provider)}: ${current.model}`}
            className="portal-composer-pill portal-composer-model"
            type="button"
          >
            {model.name}
          </button>
        )}
        <button
          aria-label={`${t.t('shell.modelOptions.effort')}: ${effortShort(effort)}`}
          className="portal-composer-pill"
          type="button"
        >
          {effortShort(effort)}
          <Codicon name="chevron-down" />
        </button>
        <button aria-label={t.t('composer.dictate')} className="portal-composer-icon" type="button">
          <Codicon name="mic" />
        </button>
        <button
          aria-label={t.t('composer.voiceOptions')}
          className="portal-composer-icon portal-composer-chevron"
          type="button"
        >
          <Codicon name="chevron-down" />
        </button>
        {busy ? (
          <button
            aria-label={t.t('composer.stop')}
            className="portal-composer-voice"
            onClick={onStop}
            type="button"
          >
            <Codicon name="debug-stop" />
          </button>
        ) : (
          <button aria-label={t.t('composer.talkToHermes')} className="portal-composer-voice" type="button">
            <Codicon name="pulse" />
          </button>
        )}
      </div>
      <WorkingStatus busy={busy} />
    </div>
  )
}
