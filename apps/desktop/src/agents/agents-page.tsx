import type { Child, Delegation } from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'

import type { Owner } from '../app/routes'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { childStatus, elapsed } from '../conversation/activity'
import { useStore } from '../core/react'
import { OverlayFrame } from '../overlay/frame'
import { PanelEmpty, PanelHeader } from '../overlay/panel'
import { Codicon } from '../ui/icon'
import { ChildControls } from './child-controls'
import { active, spawnTree, type Group } from './tree'
import './agents.css'

export const AgentsPage = () => {
  const { backends, chat, conversations, navigate, t } = useServices()
  const current = useStore(chat)
  const draft = useStore(useCommands().draftProfile)
  const owner =
    current.kind === 'session'
      ? current.owner
      : draft
        ? { connection: backends.connection, profile: draft }
        : null
  const session = current.kind === 'session' ? current.session : null
  const chats = useStore(conversations.delegations(owner?.profile ?? backends.home()))
  const groups = useMemo(() => spawnTree(chats, session), [chats, session])

  return (
    <OverlayFrame closeLabel={t.t('agents.close')} onClose={() => navigate(current)}>
      <div className="panel">
        <PanelHeader
          hideInClassic={!groups.length}
          subtitle={t.t('agents.subtitle')}
          title={t.t('agents.title')}
        />
        {groups.length ? (
          <SpawnTree groups={groups} owner={owner} />
        ) : (
          <PanelEmpty description={t.t('agents.emptyDesc')} icon="hubot" title={t.t('agents.emptyTitle')} />
        )}
      </div>
    </OverlayFrame>
  )
}

const SpawnTree = ({ groups, owner }: { groups: readonly Group[]; owner: Owner | null }) => {
  const { t, clock } = useServices()
  const allWorkers = groups.flatMap(group => group.workers)
  const running = allWorkers.filter(child => active(child.state)).length
  const failed = allWorkers.filter(child => !active(child.state) && child.state.kind !== 'succeeded').length
  const [now, setNow] = useState(clock)
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => setNow(clock()), 500)
    return () => window.clearInterval(timer)
  }, [clock, running])

  return (
    <div className="agent-tree">
      <p>
        {t.t('agents.agentsCount', { count: allWorkers.length })}
        {running > 0 && ' · ' + t.t('agents.activeCount', { count: running })}
        {failed > 0 && <span className="agent-error"> · {t.t('agents.failedCount', { count: failed })}</span>}
      </p>
      <div className="agent-groups">
        {groups.map(({ delegation, depth, workers }, i) => (
          <section
            key={JSON.stringify([delegation.parent, delegation.id])}
            style={{ paddingInlineStart: Math.min(depth, 8) * 16 }}
          >
            {delegation.children.length > 1 && (
              <h3>
                {t.t('agents.delegation', { index: i + 1 })} ·{' '}
                {t.t('agents.workers', { count: workers.length })}
              </h3>
            )}
            {workers.map(worker => (
              <Worker key={worker.index} child={worker} owner={owner} now={now} tree={delegation} />
            ))}
          </section>
        ))}
      </div>
    </div>
  )
}

const Worker = ({
  child,
  now,
  owner,
  tree,
}: {
  child: Child
  now: number
  owner: Owner | null
  tree: Delegation
}) => {
  const { conversations, navigate, t } = useServices()
  const parent = conversations.peek(owner?.profile ?? null, tree.parent)
  const { session, state } = child
  const duration =
    state.kind === 'running' ? now / 1000 - state.since : 'duration_s' in state ? state.duration_s : null
  const meta = [
    child.model,
    childStatus(t, state),
    duration !== null && elapsed(t, duration),
    state.kind === 'running' && state.tools > 0 && t.t('agents.toolsCount', { count: state.tools }),
  ]
  const detail = 'summary' in state ? state.summary : 'error' in state ? state.error : null
  const failed = !active(state) && state.kind !== 'succeeded'
  return (
    <article data-agent={state.kind}>
      <span className={failed ? 'agent-error' : ''}>
        <Codicon name={active(state) ? 'loading' : failed ? 'error' : 'pass'} size="14px" />
      </span>
      <div>
        <h4>{child.goal}</h4>
        <p>{meta.filter(Boolean).join(' · ')}</p>
        {detail && <pre className={failed ? 'agent-error' : ''}>{detail}</pre>}
        {parent && active(state) && <ChildControls parent={parent} tree={tree.id} child={child} />}
        {session && (
          <button type="button" onClick={() => navigate({ kind: 'session', session, owner })}>
            {t.t('agents.extendedTranscript')}
          </button>
        )}
      </div>
    </article>
  )
}
