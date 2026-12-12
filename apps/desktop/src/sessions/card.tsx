import type { Session } from '@hermes/wire'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { leaf, projectAt } from '../workspace/state'
import './card.css'

/** An expanded row keeps the original title, with its location above and model and size below. */
export const SessionCard = ({
  row,
  profile,
  title,
}: {
  readonly row: Session
  readonly profile: string
  readonly title: string
}) => {
  const { t, workspace } = useServices()
  const project = useStore(workspace.projects.state, state => {
    if (!state.value || state.scope !== profile) return undefined
    const { projects } = state.value
    if (row.project !== null) return projects.find(p => p.id === row.project)?.name
    return row.cwd ? projectAt(projects, row.cwd)?.name : undefined
  })
  const location = project ?? (row.cwd ? leaf(row.cwd) : null)
  return (
    <span className="session-card">
      <small>{location ? profile + ' · ' + location : profile}</small>
      <span>{title}</span>
      <small>
        {row.model ? row.model + ' · ' : ''}
        {t.t('sidebar.messageCount', { count: row.message_count })}
      </small>
    </span>
  )
}
