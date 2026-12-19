/**
 * A failed turn's card, as main draws it (`assistant-message.tsx` TurnErrorCard): what failed in
 * plain words, one action that fixes it and at most one more, and the raw error with Copy details
 * one click away. The words and the actions come from `failure.ts`; this file only draws them and
 * binds each action to what this window can do.
 */

import { X } from 'lucide-react'
import { useContext, useId, useState } from 'react'

import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { providerName } from '../model/labels'
import { settingsRoute } from '../settings/tabs'
import { SquareAlert } from '../ui/square-alert'
import {
  cardActions,
  cardKey,
  cardSeverity,
  diagnostics,
  modelForCopy,
  providerSettingsUrl,
  resetClock,
  scheduledRetryDelayMs,
  SETUP_GUIDE_URLS,
  surfaceOf,
  type FailureAction,
  type FailureSurface,
} from './failure'
import type { Block, PromptBlock } from './project'
import { EditAsk, RerunContext } from './prompt-row'
import { ThreadSession } from './thread-session'
import './failure-card.css'

type TurnEndBlock = Extract<Block, { kind: 'turn-end' }>

type Translator = ReturnType<typeof useServices>['t']

/** A catalog entry under `assistant.thread` named at run time; `fallback` when the catalog has none. */
const say = (
  t: Translator,
  path: string,
  args: Readonly<Record<string, string>>,
  fallback: string,
): string => {
  const key = `assistant.thread.${path}`
  return t.has(key) ? t.t(key, args) : fallback
}

const cardText = (
  t: Translator,
  surface: FailureSurface | null,
  now: number,
): { readonly title: string; readonly body: string } => {
  const provider = surface?.provider
    ? providerName(surface.provider)
    : t.t('assistant.thread.errorGenericProvider')
  const args = { provider, model: modelForCopy(surface) }
  if (surface?.layer === 'auth' && surface.authKind === 'oauth')
    return {
      title: t.t('assistant.thread.errorAuthKinds.oauth.title', args),
      body: t.t('assistant.thread.errorOauthExpired', args),
    }
  if (surface?.layer === 'auth' && surface.authKind === 'api_key')
    return {
      title: t.t('assistant.thread.errorAuthKinds.api_key.title', args),
      body: t.t('assistant.thread.errorAuthKinds.api_key.body', args),
    }
  if (
    (surface?.code === 'rate_limit' || surface?.code === 'upstream_rate_limit') &&
    surface.resetsAt !== undefined &&
    scheduledRetryDelayMs(surface.resetsAt, now) !== null
  )
    return {
      title: say(t, `errorCodes.${surface.code}.title`, args, provider),
      body: t.t('assistant.thread.errorRateLimitResetBody', { provider, time: resetClock(surface.resetsAt) }),
    }
  const key = cardKey(surface)
  const generic = {
    title: t.t('assistant.thread.errorLayers.generic'),
    body: t.t('assistant.thread.errorLayerBodies.generic'),
  }
  if ('code' in key) {
    const body = say(t, `errorCodes.${key.code}.body`, args, generic.body)
    return {
      title: say(t, `errorCodes.${key.code}.title`, args, generic.title),
      body: surface?.retryable === false ? say(t, `errorCodes.${key.code}.bodyNoRetry`, args, body) : body,
    }
  }
  return {
    title: say(t, `errorLayers.${key.layer}`, {}, generic.title),
    body: surface?.message || say(t, `errorLayerBodies.${key.layer}`, {}, generic.body),
  }
}

/** The card for a failed turn; `prompt` is the turn's own prompt (what Retry and Edit act on). */
export const FailureCard = ({
  block,
  prompt,
}: {
  readonly block: TurnEndBlock
  readonly prompt: PromptBlock | null
}) => {
  const services = useServices()
  const { t, clock, bridge } = services
  const now = clock()
  const at = block.at
  const surface =
    block.failure === null ? null : surfaceOf(block.failure, block.error, at ?? Math.floor(now / 1000))
  const errorText = block.error ?? block.failure?.message ?? ''
  const { title, body } = cardText(t, surface, now)
  const severity = cardSeverity(surface, now)
  const { primary, secondary } = cardActions(surface, now)
  const [open, setOpen] = useState(false)
  const [dismissed, setDismissed] = useState(false)
  const detailsId = useId()
  if (dismissed) return null
  const details = diagnostics({ errorText, failedAt: at, surface, appVersion: bridge.boot.version })
  return (
    <div className="aui-error-card" data-severity={severity} data-slot="aui_error-card" role="alert">
      <div className="aui-error-card-head">
        <SquareAlert className="aui-error-card-icon" />
        <div className="aui-error-card-text">
          <div className="aui-error-card-title">{title}</div>
          <div className="aui-error-card-body">{body}</div>
        </div>
      </div>
      <div className="aui-error-card-row">
        <div className="aui-error-card-actions">
          {primary !== null && (
            <ActionButton action={primary} prompt={prompt} surface={surface} variant="primary" />
          )}
          {secondary !== undefined && (
            <ActionButton action={secondary} prompt={prompt} surface={surface} variant="link" />
          )}
        </div>
        <button
          aria-controls={detailsId}
          aria-expanded={open}
          className="aui-error-card-toggle"
          onClick={() => setOpen(!open)}
          type="button"
        >
          {t.t(open ? 'assistant.thread.errorHideDetails' : 'assistant.thread.errorDetails')}
        </button>
      </div>
      <div className="aui-error-details" data-slot="aui_error-details" hidden={!open} id={detailsId}>
        {errorText !== '' && (
          <div className="aui-error-details-slab">
            <code className="aui-error-details-raw" data-selectable-text="true">
              {errorText}
            </code>
            <button
              aria-label={t.t('assistant.thread.errorCopyRaw')}
              className="aui-error-copy-glyph"
              onClick={() => bridge.send('clipboard.writeText', { text: errorText })}
              type="button"
            />
          </div>
        )}
        <div className="aui-error-details-links">
          <button
            className="aui-error-details-link"
            onClick={() => bridge.send('clipboard.writeText', { text: details })}
            type="button"
          >
            {t.t('assistant.thread.errorDetailsCopy')}
          </button>
        </div>
      </div>
      {severity === 'degraded' && (
        <button
          aria-label={t.t('assistant.thread.dismissError')}
          className="aui-error-card-close"
          onClick={() => setDismissed(true)}
          type="button"
        >
          <X aria-hidden className="size-4" />
        </button>
      )}
    </div>
  )
}

const ActionButton = ({
  action,
  prompt,
  surface,
  variant,
}: {
  readonly action: FailureAction
  readonly prompt: PromptBlock | null
  readonly surface: FailureSurface | null
  readonly variant: 'primary' | 'link'
}) => {
  const services = useServices()
  const { t, bridge, navigate, workspace, clock } = services
  const tab = useChatTab()
  const live = useContext(ThreadSession)
  const rerun = useContext(RerunContext)
  const editAsk = useContext(EditAsk)
  const link = variant === 'link'
  const provider = surface?.provider
    ? providerName(surface.provider)
    : t.t('assistant.thread.errorGenericProvider')
  const button = (label: string, run: () => void) => (
    <button
      className={link ? 'aui-error-btn aui-error-btn-ghost' : 'aui-error-btn aui-error-btn-secondary'}
      data-action={action}
      onClick={run}
      type="button"
    >
      {label}
    </button>
  )
  const external = (url: string) => () => void bridge.invoke('shell.openExternal', { url }).catch(() => false)
  const settings = (view: Parameters<typeof settingsRoute>[0], page?: string) => () =>
    navigate(settingsRoute(view, page))
  const from = prompt?.stored ?? null
  const again =
    prompt !== null && from !== null ? () => void rerun(from, prompt.text, prompt.attachments) : null
  switch (action) {
    case 'retry':
      return again === null ? null : button(t.t('assistant.thread.errorRetry'), again)
    case 'retry_at_reset':
      // A scheduled retry needs a clock that outlives the card; until then the reset time is in the body.
      return surface?.resetsAt === undefined || again === null
        ? null
        : scheduledRetryDelayMs(surface.resetsAt, clock()) === null
          ? null
          : button(
              t.t('assistant.thread.errorRetryAtResetShort', { time: resetClock(surface.resetsAt) }),
              again,
            )
    case 'update_api_key':
      return button(t.t('assistant.thread.errorUpdateApiKey'), settings('providers', 'keys'))
    case 'sign_in_again':
      return button(t.t('assistant.thread.errorSignInAgain', { provider }), settings('providers'))
    case 'switch_provider':
      return button(t.t('assistant.thread.errorSwitchProvider'), () => tab.models.set(true))
    case 'open_model_settings':
      return button(t.t('assistant.thread.errorOpenModelSettings'), settings('config:model'))
    case 'choose_model':
      return button(
        t.t(link ? 'assistant.thread.errorChooseModelLink' : 'assistant.thread.errorChooseModel'),
        () => tab.models.set(true),
      )
    case 'compress':
      return live === null
        ? null
        : button(t.t('assistant.thread.errorCompressConversation'), () => void live.command('/compress'))
    case 'start_new_session':
      return button(
        t.t(link ? 'assistant.thread.errorStartNewChatLink' : 'assistant.thread.errorStartNewSession'),
        () => workspace.tabs.newChat(tab.profile),
      )
    case 'edit_message':
      return editAsk === null || prompt?.stored === null || prompt === null
        ? null
        : button(t.t('assistant.thread.editMessage'), () => editAsk.set(prompt.key))
    case 'continue':
      return live === null
        ? null
        : button(
            t.t('assistant.thread.errorContinue'),
            () => void live.send({ text: 'continue', attachments: [] }),
          )
    case 'open_provider_settings': {
      const url = providerSettingsUrl(surface)
      return url === undefined
        ? null
        : button(t.t('assistant.thread.errorOpenProviderSettings', { provider }), external(url))
    }
    case 'open_setup_guide_tls':
    case 'open_setup_guide_local':
      return button(
        t.t(link ? 'assistant.thread.errorSetupGuideLink' : 'assistant.thread.errorOpenSetupGuide'),
        external(action === 'open_setup_guide_tls' ? SETUP_GUIDE_URLS.tls : SETUP_GUIDE_URLS.local),
      )
    case 'open_billing':
      // main: Hermes knows where Nous bills; a third-party provider's billing page it does not.
      return (surface?.provider || 'nous').toLowerCase() === 'nous'
        ? button(t.t('assistant.thread.errorOpenBillingSettings'), settings('billing'))
        : null
    case 'open_hermes_folder':
      // main shows it only where the window can open the profile's folder (no such channel yet).
      return null
  }
}
