/**
 * The portal shell's composer bar: add files, the message box with its rotating placeholder,
 * the model and effort pills, dictation and voice. The draft is a `DraftSlot` (drafts.ts).
 */

import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { effortShort, modelParts, providerName } from '../model/labels'
import { agentName } from '../shell/portal/chats-panel'
import { Codicon } from '../ui/icon'
import './portal-composer.css'

const DEFAULT_EFFORT = 'medium'

export const NewChatComposer = () => {
  const { t, models, config, backends } = useServices()
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useStore(config.state, state => {
    const value = state.value?.values['agent.reasoning_effort']
    return typeof value === 'string' && value !== '' ? value : DEFAULT_EFFORT
  })
  const [text, setText] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => box.current?.focus(), [])
  const agent = agentName(backends.home())
  const placeholder = t.list('composer.portalPlaceholders', { agent })[0] ?? ''
  const model = current === null ? null : modelParts(current.model)

  return (
    <div className="portal-composer">
      <button aria-label={t.t('composer.addFilesOrLinks')} className="portal-composer-add" type="button">
        <Codicon name="add" />
      </button>
      <div className="portal-composer-field">
        {text === '' && (
          <span aria-hidden className="portal-composer-placeholder">
            {placeholder}
          </span>
        )}
        <textarea
          aria-label={t.t('composer.messageHermes')}
          className="portal-composer-input"
          onChange={event => setText(event.currentTarget.value)}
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
        <button aria-label={t.t('composer.talkToHermes')} className="portal-composer-voice" type="button">
          <Codicon name="pulse" />
        </button>
      </div>
      <span className="sr-only" role="status" />
    </div>
  )
}
