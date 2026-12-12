import type { Toolset } from '@hermes/wire'

import { useServices } from '../app/services'
import { Switch } from '../ui/switch'
import type { Inventory } from './inventory'

interface Props {
  readonly catalog: Inventory<readonly Toolset[]>
  readonly needle: string
}

export const Tools = ({ catalog, needle }: Props) => {
  const { t } = useServices()
  const rows = catalog.value
  if (rows === null) return null
  const shown = rows.filter(row =>
    [row.name, row.description, ...row.tools].some(term => term.toLowerCase().includes(needle)),
  )
  return (
    <>
      <div className="cap-filters">
        <strong>
          {t.t('skills.toolsetsEnabled', {
            enabled: rows.filter(row => row.enabled).length,
            total: rows.length,
          })}
        </strong>
        {t.t('skills.agentScopeHint')}
      </div>
      {shown.length === 0 && <p>{t.t('skills.noToolsetsTitle')}</p>}
      {shown.map(row => (
        <div key={row.name} className="cap-tool">
          <div>
            <strong>{row.description}</strong>
            <div className="cap-functions">
              {row.tools.map(name => (
                <code key={name}>{name}</code>
              ))}
            </div>
          </div>
          <Switch
            aria-label={row.name}
            checked={row.enabled}
            disabled={catalog.disabled}
            onCheckedChange={enabled =>
              void catalog.write(client => client.call('tools.enable', { name: row.name, enabled }))
            }
          />
        </div>
      ))}
    </>
  )
}
