import type { FilterMcp, McpProbe, McpServer } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Switch } from '../ui/switch'
import { Textarea } from '../ui/textarea'

interface Props {
  readonly server: McpServer
  readonly revision: string
  readonly result: McpProbe
  readonly disabled: boolean
  readonly save: (params: FilterMcp) => void
}

/** Preserve the policy for future and temporarily absent tools. In particular an empty
 * include list still means none. Wildcards belong to the server's fnmatch implementation. */
export const McpTools = ({ server, revision, result, disabled, save }: Props) => {
  const { t } = useServices()
  const [needle, setNeedle] = useState('')
  const include = server.include !== null
  const initial = server.include ?? server.exclude
  const [rules, setRules] = useState(initial.join('\n'))
  const listed = rules
    .split('\n')
    .map(s => s.trim())
    .filter(Boolean)
  const patterns = initial.some(s => /[?*[]/.test(s))
  const toggle = (tool: string) => {
    setRules((listed.includes(tool) ? listed.filter(s => s !== tool) : [...listed, tool]).join('\n'))
  }
  const filter = needle.trim().toLowerCase()
  const shown = result.tools.filter(row =>
    [row.name, row.description].some(s => s.toLowerCase().includes(filter)),
  )
  const submit = () =>
    save({
      name: server.name,
      revision,
      include: include ? listed : null,
      exclude: include ? [] : listed,
    })
  const count = result.tools.length
  if (!result.ok)
    return (
      <p role="alert" className="cap-error">
        {result.error} {result.next_step}
      </p>
    )
  return (
    <div className="grid gap-3 text-xs">
      <strong>
        {t.t('connectorsPage.card.state.connected')} · {t.t('connectorsPage.tools.summaryCount', { count })}
        {/* A read from an open conversation's live connection took no connect: no time to show. */}
        {result.seconds > 0 && ` · ${Math.round(result.seconds * 1000)} ms`}
      </strong>
      {patterns && (
        <label className="grid gap-1">
          {include ? 'Included tools' : 'Excluded tools'} · one pattern per line
          <Textarea value={rules} onChange={e => setRules(e.currentTarget.value)} />
          Save and test again to check which tools match these rules.
        </label>
      )}
      {count > 0 && (
        <>
          <input
            type="search"
            className="rounded-sm border border-border p-2"
            value={needle}
            placeholder={t.t('connectorsPage.tools.searchCountPlaceholder', { count })}
            onChange={e => setNeedle(e.currentTarget.value)}
          />
          <div className="max-h-[33vh] overflow-auto">
            {shown.length === 0 && <p>{t.t('connectorsPage.tools.noMatch')}</p>}
            {shown.map(tool => (
              <div key={tool.name} className="cap-tool">
                <div className="wrap-anywhere">
                  <strong>{tool.name}</strong>
                  <p>{tool.description}</p>
                </div>
                <Switch
                  size="xs"
                  disabled={disabled || patterns}
                  aria-label={tool.name}
                  checked={patterns ? tool.enabled : listed.includes(tool.name) === include}
                  onCheckedChange={() => toggle(tool.name)}
                />
              </div>
            ))}
          </div>
        </>
      )}
      <Button disabled={disabled || rules === initial.join('\n')} onClick={submit}>
        {t.t('connectorsPage.tools.save')}
      </Button>
    </div>
  )
}
