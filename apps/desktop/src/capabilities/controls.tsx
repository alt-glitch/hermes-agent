import { useServices } from '../app/services'
import { Button } from '../ui/button'

interface Props {
  readonly selected: readonly { name: string; enabled: boolean; usage: number | null }[]
  readonly disabled: boolean
  readonly sort: string
  readonly setSort: (value: string) => void
  readonly change: (names: readonly string[], enabled: boolean) => Promise<boolean>
}

/** The action set is exactly the filtered results. A missing activity file is different from
 * an unreadable one, so the latter never enables a "disable unused" action. */
export const Controls = ({ selected, disabled, sort, setSort, change }: Props) => {
  const { t } = useServices()
  const unused = selected.filter(row => row.enabled && row.usage === 0)
  const enable = selected.some(row => !row.enabled)
  const changes = selected.filter(row => row.enabled !== enable)
  return (
    <div className="cap-filters">
      <select
        aria-label={t.t('catalog.sortBy')}
        value={sort}
        onChange={event => setSort(event.currentTarget.value)}
      >
        <option value="most">{t.t('skills.sortMostUsedDesc')}</option>
        <option value="least">{t.t('skills.sortLeastUsedAsc')}</option>
        <option value="alpha">{t.t('skills.sortAlpha')}</option>
      </select>
      <span className="me-auto">{t.t('skills.agentScopeHint')}</span>
      <Button
        size="xs"
        variant="outline"
        disabled={disabled || !unused.length}
        onClick={() =>
          void change(
            unused.map(row => row.name),
            false,
          )
        }
      >
        {t.t('skills.disableUnused')}
      </Button>
      <Button
        size="xs"
        variant="outline"
        disabled={disabled || !changes.length}
        onClick={() =>
          void change(
            changes.map(row => row.name),
            enable,
          )
        }
      >
        {t.t(enable ? 'skills.enableAll' : 'skills.disableAll')}
      </Button>
    </div>
  )
}

export const order = (sort: string) => {
  const direction = sort === 'alpha' ? 0 : sort === 'least' ? -1 : 1
  return (a: { name: string; usage: number | null }, b: { name: string; usage: number | null }) =>
    direction * ((b.usage ?? 0) - (a.usage ?? 0)) || a.name.localeCompare(b.name)
}
