import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import {
  field,
  isJsonArray,
  isJsonObject,
  parseJson,
  type Json,
  type SessionId,
  type WireClient,
} from '@hermes/wire'
import type { Launch } from './launch'
import { writePaneFile } from './paneFiles'

const exec = promisify(execFile)

// The gateway validates the host against the profile's allow-list. Only canonical PR links
// returned by that gateway belong in the native hyperlink and the companion's list file.
export interface PullRequest {
  url: string
  label: string
  guide: Json
}

export function references(data: Json): PullRequest[] {
  const links = field(data, 'linked')
  if (!isJsonArray(links)) return []
  const unique = new Map<string, PullRequest>()
  for (const link of links) {
    const url = field(link, 'url')
    const host = field(link, 'host')
    const repository = field(link, 'repository')
    const number = field(link, 'number')
    if (typeof host !== 'string' || !/^[a-z0-9.-]+(?::\d{1,5})?$/i.test(host)) continue
    if (typeof repository !== 'string' || !/^[\w.-]+\/[\w.-]+$/.test(repository)) continue
    if (repository.split('/').some(part => part === '.' || part === '..')) continue
    if (typeof number !== 'number' || !Number.isSafeInteger(number) || number <= 0) continue
    if (url !== `https://${host}/${repository}/pull/${number}`) continue
    const label = repository + '#' + number
    const guide = field(field(data, 'guides'), label.toLowerCase()) ?? null
    unique.set(url, { url, label, guide })
  }
  return [...unique.values()]
}

async function tern(args: string[]) {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([name]) =>
      /^(TERN_|XDG_|HOME$|PATH$|TMPDIR$|USER$|SHELL$|LANG$|TERM$)/.test(name),
    ),
  )
  const { stdout } = await exec('tern', args, { timeout: 10_000, env })
  return stdout
}

export class Reviews {
  entries: PullRequest[] = []
  private revision = 0
  constructor(private readonly session: SessionId) {}

  async refresh(client: WireClient) {
    const revision = ++this.revision
    const { result } = await client.call('plugin.call', {
      plugin: 'hermes-tern',
      method: 'pull_requests.linked',
      session: this.session,
    })
    if (revision === this.revision) this.entries = references(result)
  }

  // Tern's optional prs block watches this versioned list file for changes and new guides.
  publish(spec: Launch, cwd: string, pick?: PullRequest) {
    const guides = Object.fromEntries(
      this.entries.flatMap(entry =>
        isJsonObject(entry.guide) ? [[entry.label.toLowerCase(), entry.guide]] : [],
      ),
    )
    return writePaneFile(
      spec,
      '.prs.json',
      JSON.stringify({
        version: 1,
        title: 'This session',
        session_id: this.session,
        cwd,
        prs: this.entries.map(entry => ({ url: entry.url })),
        guides,
        ...(pick && {
          selected: pick.label,
          opened_at: Date.now(),
          tab: pick.guide ? 'guide' : 'conversation',
        }),
      }),
    )
  }

  async open(spec: Launch, cwd: string, pick?: PullRequest, run = tern) {
    const response = await run(['plugin', 'list', '--json']).catch(() => '')
    const plugins = field(parseJson(response), 'plugins')
    if (
      !isJsonArray(plugins) ||
      !plugins.some(item => field(item, 'id') === 'prs' && field(item, 'status') === 'ready')
    ) {
      throw new Error('Tern’s prs plugin is unavailable. Use the PR link above to open it in your browser.')
    }
    if (pick && !this.entries.some(entry => entry.url === pick.url)) throw new Error('This PR was unlinked.')
    const file = this.publish(spec, cwd, pick)
    if (!file) throw new Error('Open a Tern pane to view pull requests side by side.')
    await run(['open', file])
  }
}
