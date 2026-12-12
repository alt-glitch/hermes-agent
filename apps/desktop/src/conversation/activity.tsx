/** Background work stays with the conversation when its turn has ended. */
import type { Child, ChildState, Process, ProcessState, SessionId } from '@hermes/wire'
import { useState } from 'react'

import { useChatProfile, useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { Translator } from '../i18n/load'
import { openChat } from '../menus/session-actions'
import type { LiveSession } from '../session/live'
import './activity.css'

export const elapsed = (t: Translator, seconds: number) =>
  t.t('agents.durationSeconds', { seconds: Math.max(0, Math.round(seconds * 10) / 10) })

const outcome = (t: Translator, state: ProcessState): string => {
  switch (state.kind) {
    case 'running':
      return t.t('statusStack.running')
    case 'exited':
      return t.t('statusStack.exit', { code: state.code })
    case 'lost':
      return t.t('statusStack.lost')
    case 'signalled':
      return [
        state.stopped_by === null ? null : t.t(`statusStack.stopped.${state.stopped_by}`),
        t.t('statusStack.signal', { signal: state.signal }),
      ]
        .filter(Boolean)
        .join(' · ')
  }
}

const ProcessRow = ({ job, live }: { job: Process; live: LiveSession }) => {
  const { t, workspace, backends, bridge } = useServices()
  const profile = useChatProfile()
  const [stopping, setStopping] = useState(false)
  const stop = async () => {
    setStopping(true)
    try {
      await live.stopProcess(job.id)
    } finally {
      setStopping(false)
    }
  }
  return (
    <div className="activity-row" data-process-state={job.state.kind}>
      <details>
        <summary title={job.command}>
          <code>{job.command}</code>
          <span>{outcome(t, job.state)}</span>
          {job.state.kind !== 'running' && <span>{elapsed(t, job.state.at - job.started_at)}</span>}
        </summary>
        <pre>{job.output.tail}</pre>
      </details>
      {backends.connection === 'local' && bridge.boot.window.kind === 'main' && (
        <button type="button" onClick={() => workspace.terminals.create(profile, job.cwd, { live, job })}>
          {t.t('rightSidebar.terminal')}
        </button>
      )}
      {job.state.kind === 'running' && (
        <button
          aria-label={t.t('statusStack.stop')}
          disabled={stopping}
          onClick={() => void stop()}
          type="button"
        >
          {t.t(stopping ? 'agents.stopRequested' : 'statusStack.stop')}
        </button>
      )}
    </div>
  )
}

export const childStatus = (t: Translator, state: ChildState): string => {
  switch (state.kind) {
    case 'queued':
      return t.t('agents.queued')
    case 'running':
      return state.activity ?? t.t('agents.running')
    case 'succeeded':
      return t.t('agents.done')
    case 'failed':
      return t.t('agents.failed')
    case 'timed_out':
      return t.t('statusStack.timeout')
    case 'interrupted':
      return t.t('assistant.tool.resultInterrupted')
  }
}

const ChildRow = ({ child, open }: { child: Child; open: (session: SessionId) => void }) => {
  const { t } = useServices()
  const { state, session } = child
  const detail = 'summary' in state ? state.summary : 'error' in state ? state.error : null
  return (
    <div className="activity-row" data-child-state={state.kind}>
      <details>
        <summary title={child.goal}>
          <span>{child.goal}</span>
          <span>{childStatus(t, state)}</span>
          {'duration_s' in state && <span>{elapsed(t, state.duration_s)}</span>}
        </summary>
        {detail && <pre>{detail}</pre>}
      </details>
      {session !== null && (
        <button type="button" onClick={() => open(session)}>
          {t.t('agents.extendedTranscript')}
        </button>
      )}
    </div>
  )
}

export const ActivityStack = ({ live }: { live: LiveSession }) => {
  const services = useServices()
  const { navigate, t, workspace } = services
  const tab = useChatTab()
  const { processes, delegations } = useStore(live.activity)
  const children = delegations.flatMap(tree => tree.children)
  if (!processes.length && !children.length) return null
  const open = (session?: SessionId) => {
    // Assistive activation may skip pointerdown and focus. Never inherit the
    // profile of another split or navigate after the originating tab closed.
    const { tabs } = workspace
    tabs.select(tab)
    if (tabs.active.get() !== tab) return
    if (session) openChat(services, { profile: tab.profile, session })
    else navigate({ kind: 'page', page: 'agents', query: {} })
  }
  return (
    <details className="activity-stack" open>
      <summary>
        {[
          processes.length > 0 && t.t('statusStack.background', { count: processes.length }),
          children.length > 0 && t.t('statusStack.subagents', { count: children.length }),
        ]
          .filter(Boolean)
          .join(' · ')}
      </summary>
      {children.length > 0 && (
        <button className="activity-agents" data-agents-toggle type="button" onClick={() => open()}>
          {t.t('agents.title')}
        </button>
      )}
      {processes.map(job => (
        <ProcessRow key={job.id} job={job} live={live} />
      ))}
      {delegations.map(tree =>
        tree.children.map(child => <ChildRow open={open} child={child} key={`${tree.id}-${child.index}`} />),
      )}
    </details>
  )
}
