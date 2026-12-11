/**
 * The classic shell: titlebar tools, the sidebar, the workspace's tab strip over the open chat
 * (for now the new-chat intro and composer), the status bar, the window controls.
 */

import {
  IconChevronDown,
  IconFolder,
  IconHash,
  IconHome,
  IconMicrophone,
  IconPlus,
  IconShield,
  IconTerminal2,
  IconWaveSine,
} from '@tabler/icons-react'
import type { SessionId } from '@hermes/wire'
import { Layers3 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import introCopy from '../../assets/intro-copy.jsonl?raw'
import { PageHost } from '../../app/pages'
import { useNewChatDraft, useTabTitle } from '../../sessions/tab-title'
import { useRowLive } from '../../sessions/open'
import { AttachmentStrip, dropHandlers, useAttachments } from '../../composer/attachments'
import type { BusyAction } from '../../composer/busy'
import { useDictation } from '../../composer/dictation'
import { ComposerEditor } from '../../composer/editor'
import { CompletionList, useComposer } from '../../composer/use-composer'
import { CompletionHost } from '../../composer/completion'
import { QueuePanel } from '../../composer/queue-panel'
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
import { ApprovalMenu } from '../../menus/approval-menu'
import { VersionButton } from '../updates-dialog'
import { useWorkspace, useWorkspaceLabel, WorkspaceMenu } from '../workspace-menu'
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

/** Main's key for Swap sidebar sides (`lib/layout-persistence.ts`), kept in the window's prefs. */
const PANES_FLIPPED = 'hermes.desktop.panesFlipped'

const usePanesFlipped = (): boolean =>
  useStore(useServices().prefs, values => values[PANES_FLIPPED] === 'true')

const Titlebar = () => {
  const services = useServices()
  const { t, navigate, chatsOpen, writePrefs } = services
  const shown = useStore(chatsOpen)
  const flipped = usePanesFlipped()
  return (
    <>
      <button
        aria-label={shown ? t.t('titlebar.hideSidebar') : t.t('titlebar.showSidebar')}
        className="classic-titlebar-left classic-titlebar-button"
        onClick={() => chatsOpen.set(!shown)}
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
        {/* The layout editor and the right sidebar are not built yet: drawn disabled. */}
        <button
          aria-label={t.t('titlebar.layoutEditor')}
          className="classic-titlebar-button"
          disabled
          type="button"
        >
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
          onClick={() => void writePrefs({ [PANES_FLIPPED]: flipped ? null : 'true' })}
          type="button"
        >
          <Codicon name="arrow-swap" />
        </button>
        <button
          aria-label={t.t('titlebar.showRightSidebar')}
          className="classic-titlebar-button"
          disabled
          type="button"
        >
          <Codicon name="layout-sidebar-right" />
        </button>
      </div>
    </>
  )
}

const Composer = (props: ComposerProps) => {
  const { busy, onStop, live } = props
  const { t, models, draw } = useServices()
  const attachments = useAttachments(null)
  const current = useStore(models.state, state => state.value?.current ?? null)
  const effort = useEffort()
  const composer = useComposer(props, attachments)
  const { editor, text, route, submit, setText } = composer
  // Take the keyboard only when nothing else has it (a list row the user just clicked keeps it).
  useEffect(() => {
    const active = document.activeElement
    if (active === null || active === document.body) editor.current?.focus()
  }, [editor])
  const [placeholder] = useState(() => {
    const pool = t.list('composer.newSessionPlaceholders')
    return pool[Math.floor(draw('composer.placeholder') * pool.length)] ?? ''
  })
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
  const typed = text.trim()
  const joined = (words: string): string => (typed === '' ? words : `${typed} ${words}`)
  const dictation = useDictation({
    text: words => setText(joined(words)),
    send: words => submit(route.enter, joined(words)),
  })
  const micLabel =
    dictation.status === 'recording'
      ? t.t('composer.stopDictation')
      : dictation.status === 'transcribing'
        ? t.t('composer.transcribingDictation')
        : t.t('composer.voiceDictation')
  return (
    <div className="classic-composer" ref={composer.anchor} {...dropHandlers(attachments)}>
      {live !== null && <QueuePanel busy={busy} live={live} onEdit={setText} />}
      <AttachmentStrip attachments={attachments} />
      <button
        aria-label="Add context"
        className="classic-composer-icon"
        onClick={() => void attachments.pick()}
        type="button"
      >
        <IconPlus aria-hidden size={16} />
      </button>
      <ComposerEditor
        ariaLabel={t.t('composer.message')}
        ariaPlaceholder={t.t('composer.message')}
        className="classic-composer-input"
        initial={composer.draft}
        onChange={composer.changed}
        onKeyDown={composer.keyDown}
        placeholder={placeholder}
        ref={editor}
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
      <CompletionList anchor={composer.anchor} completion={composer.completion} />
    </div>
  )
}

const composer: ComposerSlot = props => <Composer {...props} />

const APPROVAL_KEYS = {
  smart: 'shell.approvalMode.smart',
  manual: 'shell.approvalMode.manual',
  off: 'shell.approvalMode.off',
} as const

/** The folder chip: Home is named by its label alone, a folder shows its glyph and name (as main's). */
const ClassicWorkspace = () => {
  const { workspace, draft } = useWorkspace()
  const label = useWorkspaceLabel(workspace)
  return (
    <WorkspaceMenu
      ariaLabel={workspace.kind === 'home' ? label : undefined}
      className="classic-status-item"
      draft={draft}
      workspace={workspace}
    >
      {workspace.kind === 'home' ? (
        <>
          <IconHome aria-hidden size={12} />
          <span aria-hidden>{label}</span>
        </>
      ) : (
        <>
          <IconFolder size={12} />
          <span>{label}</span>
        </>
      )}
    </WorkspaceMenu>
  )
}

const StatusBar = () => {
  const { t, bridge, config } = useServices()
  const mode = useStore(config.state, state => {
    const approvals = state.value?.values['approvals']
    const value =
      approvals !== null && typeof approvals === 'object' && !Array.isArray(approvals) && 'mode' in approvals
        ? approvals['mode']
        : undefined
    return value === 'manual' || value === 'off' ? value : 'smart'
  })
  return (
    <footer className="classic-status-bar">
      {/* The terminal pane is not built yet: drawn disabled. */}
      <button className="classic-status-item" disabled type="button">
        <IconTerminal2 size={12} />
      </button>
      <BackendMenu className="classic-status-item" label="Backend ready" />
      <ClassicWorkspace />
      <span className="classic-status-spacer" />
      <ApprovalMenu className="classic-status-item" mode={mode}>
        <IconShield size={12} />
        {t.t(APPROVAL_KEYS[mode])}
      </ApprovalMenu>
      <VersionButton className="classic-status-item">
        <IconHash size={12} />
        {`v${bridge.boot.version}`}
      </VersionButton>
    </footer>
  )
}

/** The tab's dot; while the chat works or waits on the user it says so (main's tab status). */
const TabState = ({ profile, session }: { readonly profile: string | null; readonly session: SessionId }) => {
  const { t, backends } = useServices()
  const { state } = useRowLive(profile ?? backends.home(), session)
  if (state === 'idle') return <span aria-hidden className="classic-tab-dot" />
  const label = t.t(state === 'working' ? 'sidebar.row.sessionRunning' : 'sidebar.row.needsInput')
  return <span aria-label={label} className="classic-tab-dot" data-state={state} role="status" />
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
  const [completionHost, setCompletionHost] = useState<HTMLElement | null>(null)
  const { chatsOpen } = useServices()
  const sidebarShown = useStore(chatsOpen)
  const flipped = usePanesFlipped()
  const { newChat } = useCommands()
  return (
    <CompletionHost.Provider value={completionHost}>
      <div
        className="classic-shell"
        data-flipped={flipped ? '' : undefined}
        data-shell="classic"
        data-sidebar={sidebarShown ? undefined : 'hidden'}
      >
        {overlay === null && <Titlebar />}
        <ClassicSidebar />
        <div aria-orientation="vertical" className="classic-pane-resize" role="separator" tabIndex={0} />
        <div className="classic-workspace">
          <div className="classic-tabs">
            <div role="tablist">
              <div aria-label={tabTitle} aria-selected className="classic-tab" role="tab" tabIndex={0}>
                {route.kind === 'session' ? (
                  <TabState profile={route.owner?.profile ?? null} session={route.session} />
                ) : (
                  <span aria-hidden className="classic-tab-dot" />
                )}
                <span className="classic-tab-title">
                  {route.kind === 'session' ? tabTitle : (typed ?? tabTitle)}
                </span>
                <button
                  aria-label={t.t('common.close')}
                  className="classic-tab-close"
                  onClick={() => newChat()}
                  tabIndex={-1}
                  type="button"
                >
                  <Codicon name="close" />
                </button>
              </div>
              <button
                aria-label={t.t('zones.newSessionTab')}
                className="classic-tab-new"
                onClick={() => newChat()}
                type="button"
              >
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
        <div className="completion-host" ref={setCompletionHost} />
        <SetupLayer />
        {overlay !== null && <PageHost route={overlay} />}
        <section aria-label={t.t('notifications.region')} className="classic-toasts" data-where="top">
          <ToastStack where="top" />
        </section>
        <section aria-label={t.t('notifications.region')} className="classic-toasts" data-where="corner">
          <ToastStack where="corner" />
        </section>
      </div>
    </CompletionHost.Provider>
  )
}
