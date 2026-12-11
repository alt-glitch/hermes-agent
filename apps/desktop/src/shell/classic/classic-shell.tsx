/**
 * The classic shell: titlebar tools, the sidebar, the workspace's tab strip over the open chat
 * (for now the new-chat intro and composer), the status bar, the window controls.
 */

import {
  IconChevronDown,
  IconHash,
  IconHome,
  IconMicrophone,
  IconPlus,
  IconShield,
  IconTerminal2,
  IconWaveSine,
} from '@tabler/icons-react'
import { Layers3 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import introCopy from '../../assets/intro-copy.jsonl' with { type: 'text' }
import { PageHost } from '../../app/pages'
import { useNewChatDraft, useTabTitle } from '../../sessions/tab-title'
import { AttachmentStrip, dropHandlers, useAttachments } from '../../composer/attachments'
import type { BusyAction } from '../../composer/busy'
import { useDictation } from '../../composer/dictation'
import { QueuePanel } from '../../composer/queue-panel'
import { useSendRoute } from '../../composer/use-send-route'
import { NewChat, OpenChat, type ComposerProps, type ComposerSlot } from '../../conversation/chat-view'
import { OVERLAY_PAGES } from '../../app/routes'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { effortShort, modelParts, providerName } from '../../model/labels'
import { EffortMenu, ModelMenu, useEffort } from '../../menus/model-menu'
import { Codicon } from '../../ui/icon'
import { WindowControls } from '../../ui/window-controls'
import { SetupLayer } from '../../onboarding/layer'
import { ClassicSidebar } from './sidebar'
import { BackendMenu } from '../../menus/backend-menu'
import { field, parseJson } from '@hermes/wire'

import { Commands, useCommands } from '../../commands/commands'
import { openHud } from '../../hud/handoff'
import { ToastStack } from '../../notify/toast-stack'
import './classic-shell.css'

/** The neutral personality's intro lines (product copy, English). */
const NEUTRAL_INTROS: readonly string[] = introCopy.split('\n').flatMap(line => {
  const record = line.trim() === '' ? undefined : parseJson(line)
  const body = field(record, 'body')
  return field(record, 'personality') === 'none' && typeof body === 'string' ? [body.trim()] : []
})

/** How far the fringes lean toward the pointer, as a share of the wing's width (main `wing.tsx`). */
const PULL = 0.006

/**
 * Main's wing: its green fringe leans toward the pointer and its red one away, so the split widens
 * as the pointer moves; it settles back when the pointer leaves, and holds still under reduced motion.
 */
const Wing = () => {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const wing = ref.current
    if (wing === null) return undefined
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')
    let frame = 0
    const rest = (): void => {
      cancelAnimationFrame(frame)
      delete wing.dataset['pulled']
      wing.style.removeProperty('--wing-pull-x')
      wing.style.removeProperty('--wing-pull-y')
    }
    const move = ({ clientX, clientY }: PointerEvent): void => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        const box = wing.getBoundingClientRect()
        const reach = box.width * PULL
        const lean = (offset: number, span: number): string =>
          `${(Math.max(-1, Math.min(1, offset / (span / 2))) * reach).toFixed(2)}px`
        wing.dataset['pulled'] = ''
        wing.style.setProperty('--wing-pull-x', lean(clientX - box.left - box.width / 2, window.innerWidth))
        wing.style.setProperty('--wing-pull-y', lean(clientY - box.top - box.height / 2, window.innerHeight))
      })
    }
    const follow = (): void => {
      if (reduced?.matches === true) {
        window.removeEventListener('pointermove', move)
        rest()
      } else window.addEventListener('pointermove', move, { passive: true })
    }
    follow()
    reduced?.addEventListener('change', follow)
    document.documentElement.addEventListener('pointerleave', rest)
    return () => {
      reduced?.removeEventListener('change', follow)
      window.removeEventListener('pointermove', move)
      document.documentElement.removeEventListener('pointerleave', rest)
      rest()
    }
  }, [])
  return (
    <div aria-label="Hermes Agent" className="brand-wing" ref={ref} role="img">
      <span />
      <span />
      <span />
    </div>
  )
}

const Intro = () => {
  const { draw } = useServices()
  const [seed] = useState(() => Math.floor(draw('intro.seed') * 100000))
  // main adds one per new chat it starts, and the window starts one as it opens: the first line
  // shown is the seed's next.
  const body = NEUTRAL_INTROS[(seed + 1) % Math.max(NEUTRAL_INTROS.length, 1)] ?? ''
  return (
    <div className="classic-intro">
      <Wing />
      <p>{body}</p>
    </div>
  )
}

const Titlebar = () => {
  const services = useServices()
  const { t, navigate } = services
  return (
    <>
      <button
        aria-label={t.t('titlebar.hideSidebar')}
        className="classic-titlebar-left classic-titlebar-button"
        type="button"
      >
        <Codicon name="layout-sidebar-left" />
      </button>
      <div className="classic-titlebar-right">
        <button
          aria-label={t.t('titlebar.openSettings')}
          className="classic-titlebar-button"
          onClick={() => navigate({ kind: 'page', page: 'settings', query: {} })}
          type="button"
        >
          <Codicon name="settings-gear" />
        </button>
        <button aria-label={t.t('titlebar.layoutEditor')} className="classic-titlebar-button" type="button">
          <Codicon name="layout" />
        </button>
        <button
          aria-label={t.t('titlebar.enterHud')}
          className="classic-titlebar-button"
          onClick={() => openHud(services)}
          type="button"
        >
          <Codicon name="comment-discussion" />
        </button>
        <button
          aria-label={t.t('titlebar.swapSidebarSides')}
          className="classic-titlebar-button"
          type="button"
        >
          <Codicon name="arrow-swap" />
        </button>
        <button
          aria-label={t.t('titlebar.showRightSidebar')}
          className="classic-titlebar-button"
          type="button"
        >
          <Codicon name="layout-sidebar-right" />
        </button>
      </div>
    </>
  )
}

const Composer = ({ onSend, busy, onStop, live, card }: ComposerProps) => {
  const { t, models, draw } = useServices()
  const attachments = useAttachments(null)
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useEffort()
  const box = useRef<HTMLDivElement>(null)
  // Take the keyboard only when nothing else has it (a list row the user just clicked keeps it).
  useEffect(() => {
    const active = document.activeElement
    if (active === null || active === document.body) box.current?.focus()
  }, [])
  const [placeholder] = useState(() => {
    const pool = t.list('composer.newSessionPlaceholders')
    return pool[Math.floor(draw('composer.placeholder') * pool.length)] ?? ''
  })
  // The field holds the words; this mirrors them for the busy buttons.
  const [text, setText] = useState('')
  const route = useSendRoute({ busy, card, text, files: attachments.list.length })
  const submit = (mode: BusyAction | null): void => {
    if (mode === 'stop') {
      onStop()
      return
    }
    const element = box.current
    if (element === null) return
    const outgoing = (element.innerText ?? '').trim()
    const files = attachments.list
    if (outgoing === '' && files.length === 0) return
    element.textContent = ''
    setText('')
    attachments.clear()
    void onSend(outgoing, files, mode).then(sent => {
      if (!sent && (element.textContent ?? '') === '') {
        element.textContent = outgoing
        setText(outgoing)
      }
      return undefined
    })
    element.focus()
  }
  // Main's primary button names what it does mid-turn (`composerSendLabel`).
  const sendLabel = (action: BusyAction | null): string => {
    switch (action) {
      case null:
        return t.t('composer.send')
      case 'interrupt':
        return t.t('composer.redirect')
      case 'queue':
        return t.t('composer.queueMessage')
      case 'steer':
        return t.t('composer.steer')
      case 'stop':
        return t.t('composer.stop')
      default: {
        const unknown: never = action
        return unknown
      }
    }
  }
  // The new chat's tab shows what its composer holds (main).
  const { newChatDraft } = useServices()
  useEffect(() => {
    if (live === null) newChatDraft.set(text)
  }, [newChatDraft, live, text])
  const typed = (): string => (box.current?.innerText ?? '').trim()
  const joined = (words: string): string => (typed() === '' ? words : `${typed()} ${words}`)
  const dictation = useDictation({
    text: words => edit(joined(words)),
    send: words => {
      edit(joined(words))
      submit(route.enter)
    },
  })
  const micLabel =
    dictation.status === 'recording'
      ? t.t('composer.stopDictation')
      : dictation.status === 'transcribing'
        ? t.t('composer.transcribingDictation')
        : t.t('composer.voiceDictation')
  const edit = (words: string): void => {
    if (box.current === null) return
    box.current.textContent = words
    setText(words)
    box.current.focus()
  }
  return (
    <div className="classic-composer" {...dropHandlers(attachments)}>
      {live !== null && <QueuePanel busy={busy} live={live} onEdit={edit} />}
      <AttachmentStrip attachments={attachments} />
      <button
        aria-label="Add context"
        className="classic-composer-icon"
        onClick={() => void attachments.pick()}
        type="button"
      >
        <IconPlus aria-hidden size={16} />
      </button>
      <div
        aria-label={t.t('composer.message')}
        aria-placeholder={t.t('composer.message')}
        className="classic-composer-input"
        data-composer-input
        contentEditable
        data-placeholder={placeholder}
        onKeyDown={event => {
          if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
          event.preventDefault()
          submit(route.enter)
        }}
        onInput={event => setText(event.currentTarget.innerText ?? '')}
        ref={box}
        role="textbox"
        suppressContentEditableWarning
      />
      {current !== null && (
        <ModelMenu
          className="classic-composer-pill"
          label={`Model · ${providerName(current.provider)}: ${current.model}`}
        >
          <span>{modelParts(current.model).name}</span>
          <IconChevronDown size={12} />
        </ModelMenu>
      )}
      <EffortMenu
        className="classic-composer-pill"
        label={`${t.t('shell.modelOptions.effort')}: ${effortShort(effort)}`}
      >
        <span>{effortShort(effort)}</span>
        <IconChevronDown size={12} />
      </EffortMenu>
      <button
        aria-label={micLabel}
        aria-pressed={dictation.status === 'recording'}
        className="classic-composer-icon"
        data-dictation={dictation.status}
        disabled={dictation.status === 'transcribing'}
        onClick={dictation.toggle}
        title={micLabel}
        type="button"
      >
        <IconMicrophone aria-hidden size={14} />
      </button>
      {route.steer && route.enter !== 'steer' && (
        <button
          aria-label={t.t('composer.steer')}
          className="classic-composer-icon"
          onClick={() => submit('steer')}
          title={t.t('composer.steer')}
          type="button"
        >
          <Codicon name="debug-step-over" />
        </button>
      )}
      {route.queue && route.enter !== 'queue' && route.enter !== 'stop' && (
        <button
          aria-label={t.t('composer.queueMessage')}
          className="classic-composer-icon"
          onClick={() => submit('queue')}
          title={t.t('composer.queueMessage')}
          type="button"
        >
          <Layers3 aria-hidden size={14} />
        </button>
      )}
      {busy && !route.payload ? (
        <button
          aria-label={t.t('composer.stop')}
          className="classic-composer-voice"
          onClick={onStop}
          type="button"
        >
          <Codicon name="debug-stop" />
        </button>
      ) : route.payload ? (
        <button
          aria-label={sendLabel(route.enter)}
          className="classic-composer-voice classic-composer-send"
          onClick={() => submit(route.enter)}
          title={sendLabel(route.enter)}
          type="button"
        >
          <Codicon name="arrow-up" />
        </button>
      ) : (
        // Voice conversation waits on `voice.speak` (tools lead): drawn disabled.
        <button
          aria-label={t.t('composer.startVoice')}
          className="classic-composer-voice"
          disabled
          type="button"
        >
          <IconWaveSine size={14} />
        </button>
      )}
      {/* Main draws the voice engine menu only beside Start voice (an empty composer). */}
      {!route.payload && !busy && (
        <button
          aria-label={t.t('composer.voiceEngine')}
          className="classic-composer-icon"
          disabled
          type="button"
        >
          <IconChevronDown size={12} />
        </button>
      )}
    </div>
  )
}

const composer: ComposerSlot = props => <Composer {...props} />

const StatusBar = () => {
  const { t, bridge } = useServices()
  return (
    <footer className="classic-status-bar">
      <button className="classic-status-item" type="button">
        <IconTerminal2 size={12} />
      </button>
      <BackendMenu className="classic-status-item" label="Backend ready" />
      <button aria-label={t.t('sidebar.projects.home')} className="classic-status-item" type="button">
        <IconHome aria-hidden size={12} />
        <span aria-hidden>{t.t('sidebar.projects.home')}</span>
      </button>
      <span className="classic-status-spacer" />
      <button className="classic-status-item" type="button">
        <IconShield size={12} />
        {t.t('shell.approvalMode.smart')}
      </button>
      <button className="classic-status-item" type="button">
        <IconHash size={12} />
        {`v${bridge.boot.version}`}
      </button>
    </footer>
  )
}

export const ClassicShell = () => (
  <Commands>
    <ClassicFrame />
  </Commands>
)

const ClassicFrame = () => {
  const { t, bridge, route: location } = useServices()
  const route = useStore(location)
  const overlay = route.kind === 'page' && OVERLAY_PAGES.has(route.page) ? route : null
  const tabTitle = useTabTitle()
  const typed = useNewChatDraft()
  const draft = useStore(useCommands().draftProfile)
  return (
    <div className="classic-shell" data-shell="classic">
      {overlay === null && <Titlebar />}
      <ClassicSidebar />
      <div aria-orientation="vertical" className="classic-pane-resize" role="separator" tabIndex={0} />
      <div className="classic-workspace">
        <div className="classic-tabs">
          <div role="tablist">
            <div aria-label={tabTitle} aria-selected className="classic-tab" role="tab" tabIndex={0}>
              <span aria-hidden className="classic-tab-dot" />
              <span className="classic-tab-title">
                {route.kind === 'session' ? tabTitle : (typed ?? tabTitle)}
              </span>
              <button
                aria-label={t.t('common.close')}
                className="classic-tab-close"
                tabIndex={-1}
                type="button"
              >
                <Codicon name="close" />
              </button>
            </div>
            <button aria-label={t.t('zones.newSessionTab')} className="classic-tab-new" type="button">
              <Codicon name="add" />
            </button>
          </div>
        </div>
        {route.kind === 'session' ? (
          <div className="classic-stage classic-stage-chat">
            <OpenChat composer={composer} key={route.session} route={route} />
          </div>
        ) : route.kind === 'page' && route.page !== 'session-import' ? (
          <div className="classic-stage">{overlay === null && <PageHost route={route} />}</div>
        ) : (
          <div className="classic-stage">
            <NewChat
              composer={composer}
              key={draft ?? ''}
              profile={draft}
              landing={
                <>
                  <Intro />
                  <section
                    aria-label={t.t('notifications.native.approvalTitle')}
                    className="classic-approval-region"
                  />
                </>
              }
            />
          </div>
        )}
      </div>
      <StatusBar />
      <WindowControls bridge={bridge} t={t} />
      <SetupLayer />
      {overlay !== null && <PageHost route={overlay} />}
      <section aria-label={t.t('notifications.region')} className="classic-toasts" data-where="top">
        <ToastStack where="top" />
      </section>
      <section aria-label={t.t('notifications.region')} className="classic-toasts" data-where="corner">
        <ToastStack where="corner" />
      </section>
    </div>
  )
}
