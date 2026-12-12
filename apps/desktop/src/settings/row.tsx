/** The one settings row: a name and an optional description on the left, the control on the right. */

import { IconSearch } from '@tabler/icons-react'
import { createContext, useContext, type ReactNode } from 'react'

/** A local page search matches translated setting names and descriptions. */
export const RowSearch = createContext('')

export const SearchBox = ({
  value,
  onChange,
  placeholder,
}: {
  readonly value: string
  readonly onChange: (value: string) => void
  readonly placeholder: string
}) => (
  <label className="s-search-box">
    <IconSearch aria-hidden size={16} />
    <input
      aria-label={placeholder}
      value={value}
      onChange={event => onChange(event.target.value)}
      placeholder={placeholder}
      type="search"
    />
  </label>
)

export const useRowMatches = (...fields: readonly ReactNode[]) => {
  const needle = useContext(RowSearch)
  return !needle || fields.some(text => typeof text === 'string' && text.toLocaleLowerCase().includes(needle))
}

export const SettingRow = ({
  label,
  description,
  control,
  kind,
  badge,
  status,
}: {
  readonly label: ReactNode
  readonly description?: ReactNode
  readonly control: ReactNode
  /** The control's kind, for spacing that depends on it. */
  readonly kind?: string
  /** Shown after the name (a status pill). */
  readonly badge?: ReactNode
  /** A second line under the description (whether a shortcut took). */
  readonly status?: ReactNode
}) => {
  if (!useRowMatches(label, description)) return null
  return (
    <div className="s-row" data-kind={kind}>
      <div className="s-row-copy">
        <div className="s-row-title">
          <span>{label}</span>
          {badge}
        </div>
        {description !== undefined && description !== null && <div className="s-row-desc">{description}</div>}
        {status !== undefined && status !== null && status !== '' && (
          <div className="s-row-desc">{status}</div>
        )}
      </div>
      <div className="s-row-control">{control}</div>
    </div>
  )
}
