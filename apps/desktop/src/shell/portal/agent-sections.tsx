/** An agent only trades positions with visible siblings of the same section
 * and pin state. Its stored slot survives filtering, pinning and moving. */
import type { Profile } from '@hermes/wire'
import type { ReactNode } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { sectionGroups } from '../../profiles/section-model'
import { useRosterSections } from '../../profiles/sections'
import { agentKey, expandedSidebarRow, expandSidebarRow } from '../../sessions/agent-list'
import { useAgentOrder, type SidebarOrder } from '../../sessions/order'
import { Codicon } from '../../ui/icon'

interface Props {
  readonly agents: readonly Profile[]
  readonly searching: boolean
  readonly children: (agent: Profile, order: SidebarOrder | undefined) => ReactNode
}

const Siblings = ({ agents, searching, children }: Props) => {
  const { backends } = useServices()
  const rows = new Map(agents.map(agent => [agentKey(backends.connection, agent.name), agent]))
  const ordered = useAgentOrder(backends.connection, [...rows.keys()])
  return ordered.map(({ id, order }) => {
    const agent = rows.get(id)
    return agent && children(agent, searching ? undefined : order)
  })
}

export const AgentSections = ({ agents, searching, children }: Props) => {
  const services = useServices()
  const { backends, t } = services
  const sections = useRosterSections()
  const prefs = useStore(services.prefs)
  const blocks = sectionGroups(agents, searching ? [] : sections, agent => agent).filter(
    block => block.items.length,
  )
  const grouped = blocks.some(block => block.section)
  const top = (items: readonly Profile[]) => (
    <>
      <Siblings agents={items.filter(agent => agent.pinned)} searching={searching}>
        {children}
      </Siblings>
      <Siblings agents={items.filter(agent => !agent.pinned)} searching={searching}>
        {children}
      </Siblings>
    </>
  )
  if (!grouped) return top(agents)
  const machine = backends.connection === 'local' ? null : backends.connection
  return blocks.map(({ section, items }) => {
    const id = JSON.stringify(['section', machine, section?.id ?? null])
    const name = section?.name ?? t.t('plugins.hermesBots.sections.unassigned')
    const expanded = expandedSidebarRow(prefs, id)
    return (
      <div key={id} className="portal-agent-section" role="group" aria-label={name}>
        <button
          type="button"
          className="portal-section-toggle"
          aria-expanded={expanded}
          onClick={() => expandSidebarRow(services, id, !expanded)}
        >
          <span>{name}</span> {items.length}
          <Codicon name={expanded ? 'chevron-down' : 'chevron-right'} />
        </button>
        {expanded && top(items)}
      </div>
    )
  })
}
