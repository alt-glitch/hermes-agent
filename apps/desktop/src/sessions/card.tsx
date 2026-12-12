import type { Session } from '@hermes/wire'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { leaf, projectAt } from '../workspace/state'
import { tokens, type RowDetail } from './view'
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
  const { t, workspace, sessionView } = useServices()
  const preview = useStore(sessionView, view => view.details.includes('preview'))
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
      {preview && row.preview && row.preview !== title && (
        <small className="session-card-preview">{row.preview}</small>
      )}
      <small>
        {row.model ? row.model + ' · ' : ''}
        {t.t('sidebar.messageCount', { count: row.message_count })}
      </small>
    </span>
  )
}

const compact = new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 })

/** Keep all enabled figures in one trailing slot. A fractional cent must never read as $0.00. */
export const figures = (row: Session, details: readonly RowDetail[]): string => {
  const total = tokens(row)
  const cost = row.usage.cost_usd
  return [
    details.includes('tokens') && total > 0 ? compact.format(total) : null,
    details.includes('cost') && cost !== null && cost >= 0.01 ? '$' + cost.toFixed(2) : null,
  ]
    .filter(Boolean)
    .join(' · ')
}
