/** The one settings row: a name and an optional description on the left, the control on the right. */

import { SearchField } from '../ui/search-field'
import { createContext, useContext, useMemo, type ReactNode } from 'react'
import type { SettingId } from './targets'

/** Wait for the linked control, including async device capabilities. A filter can remount the
 * same row while someone is typing, so consume the request on its first successful reveal. */
const settingLink = (target: SettingId | undefined) => {
  if (!target) return
  let pending = true
  const reveal = (row: HTMLDivElement | null) => {
    if (!row || !pending) return
    const details = row.closest('details')
    if (details) details.open = true
    const frame = requestAnimationFrame(() => {
      pending = false
      row.scrollIntoView({ block: 'center' })
      row.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }
  return { target, reveal }
}

const Link = createContext<ReturnType<typeof settingLink>>(undefined)

export const LinkedSetting = ({
  target,
  children,
}: {
  readonly target: SettingId | undefined
  readonly children: ReactNode
}) => {
  const link = useMemo(() => settingLink(target), [target])
  return <Link value={link}>{children}</Link>
}

/** A local page search matches translated setting names and descriptions. */
export const RowSearch = createContext('')

/** A settings page's own search (main `settings-page-search.tsx` SettingsPageSearchField). */
export const SearchBox = ({
  value,
  onChange,
  placeholder,
}: {
  readonly value: string
  readonly onChange: (value: string) => void
  readonly placeholder: string
}) => (
  <div className="pb-4" data-slot="settings-page-search">
    <SearchField
      aria-label={placeholder}
      containerClassName="w-full"
      escapeClears
      onChange={onChange}
      placeholder={placeholder}
      value={value}
      variant="box"
    />
  </div>
)

export const useRowMatches = (...fields: readonly ReactNode[]) => {
  const needle = useContext(RowSearch)
  return !needle || fields.some(text => typeof text === 'string' && text.toLocaleLowerCase().includes(needle))
}

export const SettingRow = ({
  setting,
  label,
  description,
  control,
  kind,
  badge,
  status,
}: {
  readonly setting?: SettingId | undefined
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
  const linked = useContext(Link)
  if (!useRowMatches(label, description)) return null
  return (
    <div
      className="s-row"
      data-kind={kind}
      id={setting && `setting-field-${setting}`}
      tabIndex={setting ? -1 : undefined}
      ref={linked?.target === setting ? linked?.reveal : undefined}
    >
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
