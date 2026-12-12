import { expect, test } from 'bun:test'
import { mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { field, newSessionId, parseJson } from '@hermes/wire'
import { launch } from '../src/launch'
import { references, Reviews } from '../src/reviews'

const ref = {
  host: 'github.example.test:9443',
  repository: 'Owner/repo',
  number: 42,
  url: 'https://github.example.test:9443/Owner/repo/pull/42',
}

test('links have canonical HTTPS URLs with no duplicate rows or hidden destinations', () => {
  const links = references({
    linked: [
      ref,
      ref,
      { ...ref, url: 'https://github.example.test:9443/Owner/repo/pull/42?redirect=other' },
      { ...ref, host: 'github.com' },
      { ...ref, url: 'file:///tmp/private' },
      { ...ref, repository: 'a/..', url: 'https://github.example.test:9443/a/../pull/42' },
    ],
  })
  expect(links).toEqual([{ url: ref.url, label: 'Owner/repo#42', guide: null }])
})

test('the optional prs companion reads one private, versioned list per pane', async () => {
  const home = mkdtempSync(join(tmpdir(), 'hermes-tern-review-'))
  try {
    const spec = launch({
      HERMES_HOME: home,
      TERN_PANE: '18',
      HERMES_TERN_LAUNCH: JSON.stringify({
        hermes: ['hermes'],
        create: { source: 'tui', cwd: home },
        pane_cwd: home,
        resume: '',
        query: '',
        image: '',
        tool_progress: '',
        session_file: join(home, 'end'),
      }),
    })
    const id = newSessionId()
    const list = new Reviews(id)
    const guides = { 'owner/repo#42': { summary: 'Review these changes', stops: [] } }
    list.entries = references({ linked: [ref], guides })
    const pick = list.entries[0]
    if (!pick) throw new Error('Missing PR')
    const calls: string[][] = []
    await list.open(spec, home, pick, async args => {
      calls.push(args)
      return JSON.stringify({ plugins: [{ id: 'prs', status: 'ready' }] })
    })
    const file = join(home, 'plugin-data/hermes-tern/panes/18.prs.json')
    expect(calls).toEqual([
      ['plugin', 'list', '--json'],
      ['open', file],
    ])
    const data = parseJson(readFileSync(file, 'utf8'))
    expect(field(data, 'tab')).toBe('guide')
    expect(field(data, 'guides')).toEqual(guides)
    expect(field(data, 'session_id')).toBe(id)
    expect(field(data, 'version')).toBe(1)
    expect(field(data, 'prs')).toEqual([{ url: ref.url }])
    expect(field(data, 'selected')).toBe('Owner/repo#42')
    if (process.platform !== 'win32') expect(statSync(file).mode & 0o077).toBe(0)
    list.entries = []
    list.publish(spec, home)
    expect(field(parseJson(readFileSync(file, 'utf8')), 'prs')).toEqual([])
    await expect(list.open(spec, home, pick, async () => '{}')).rejects.toThrow('unavailable')
  } finally {
    rmSync(home, { recursive: true, force: true })
  }
})
