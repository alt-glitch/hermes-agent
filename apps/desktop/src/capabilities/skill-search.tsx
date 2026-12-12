import type { SkillMatches } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Input } from '../ui/input'

interface Props {
  readonly profile: string
  readonly inspect: (identifier: string) => void
}

/** Fetch the published index only on submission. A direct repository or document bypasses
 * the index and still goes through the same review as a search result. */
export const SkillSearch = ({ profile, inspect }: Props) => {
  const { t, backends } = useServices()
  const [identifier, setIdentifier] = useState('')
  const [query, setQuery] = useState('')
  const [source, setSource] = useState('all')
  const [page, setPage] = useState(1)
  const [matches, setMatches] = useState<SkillMatches | null>(null)
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState('')
  const reset = () => {
    setMatches(null)
    setFailure('')
  }
  const search = async (next: number) => {
    if (pending) return
    setPending(true)
    setFailure('')
    try {
      const client = await backends.client(profile)
      setMatches(await client.call('skills.search', { query: query.trim(), source, page: next, limit: 10 }))
      setPage(next)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : t.t('skills.hub.searchFailed'))
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="grid gap-3 text-xs">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={event => {
          event.preventDefault()
          void search(1)
        }}
      >
        <Input
          className="min-w-36 flex-1"
          name="skill-query"
          type="search"
          value={query}
          placeholder={t.t('skills.hub.searchPlaceholder')}
          aria-label={t.t('skills.hub.searchPlaceholder')}
          disabled={pending}
          onChange={event => {
            reset()
            setQuery(event.currentTarget.value)
          }}
        />
        <select
          className="rounded bg-(--ui-bg-quaternary) p-1.5"
          name="skill-source"
          aria-label={t.t('catalog.source')}
          disabled={pending}
          value={source}
          onChange={event => {
            reset()
            setSource(event.currentTarget.value)
          }}
        >
          <option value="all">{t.t('catalog.allSources')}</option>
          <option value="official">{t.t('skills.officialPill')}</option>
          <option value="github">GitHub</option>
          <option value="skills-sh">skills.sh</option>
        </select>
        <Button type="submit" disabled={pending} loading={pending}>
          {t.t(pending ? 'skills.hub.searching' : 'skills.hub.search')}
        </Button>
      </form>
      {failure && (
        <p role="alert" className="cap-error">
          {failure}
        </p>
      )}
      {matches === null && !pending && !failure && <p>{t.t('skills.hub.landingHint')}</p>}
      {matches?.stale && <p role="status">The Hub index could not refresh. Results may be out of date.</p>}
      {matches && (
        <div>
          {matches.skills.length === 0 && <p role="status">{t.t('skills.hub.noResults')}</p>}
          <div className="grid max-h-[40vh] gap-1 overflow-auto" key={page}>
            {matches.skills.map(skill => (
              <button
                key={skill.identifier}
                type="button"
                disabled={pending}
                data-hub-result={skill.identifier}
                onClick={() => inspect(skill.identifier)}
                className="grid gap-1 rounded p-2 text-start wrap-anywhere hover:bg-(--ui-bg-hover)"
              >
                <span>
                  <strong>{skill.name}</strong> · {skill.identifier}{' '}
                  {skill.installed && <>· {t.t('skills.hub.installed')}</>}
                </span>
                <span className="line-clamp-2 text-(--ui-text-secondary)">{skill.description}</span>
              </button>
            ))}
          </div>
          {(page > 1 || matches.more) && (
            <div className="mt-1 flex items-center justify-center gap-2">
              <Button variant="ghost" disabled={pending || page <= 1} onClick={() => void search(page - 1)}>
                {t.t('ui.pagination.previous')}
              </Button>
              {page}
              <Button
                variant="ghost"
                disabled={pending || !matches.more}
                onClick={() => void search(page + 1)}
              >
                {t.t('ui.pagination.next')}
              </Button>
            </div>
          )}
        </div>
      )}
      <form
        className="flex items-end gap-2"
        onSubmit={event => {
          event.preventDefault()
          inspect(identifier.trim())
        }}
      >
        <label className="grid grow gap-1">
          {t.t('catalog.source')}
          <Input
            name="identifier"
            value={identifier}
            required
            onChange={event => setIdentifier(event.currentTarget.value)}
            placeholder="owner/repo/path or https://example.org/SKILL.md"
          />
        </label>
        <Button variant="outline" type="submit" disabled={!identifier.trim()}>
          {t.t('skills.hub.preview')}
        </Button>
      </form>
    </div>
  )
}
