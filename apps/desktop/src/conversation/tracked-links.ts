import { RpcError, type LinkPreview, type LinkRef } from '@hermes/wire'
import type { Backends } from '../app/backends'
import { createStore } from '../core/store'

/** Only the identity crosses RPC. Slugs, comments, subpages and query strings
 * stay in the original, clickable link. */
export const trackedLink = (text: string): LinkRef | null => {
  const url = URL.parse(text)
  if (!url || !/^https?:$/.test(url.protocol) || url.username || url.password || url.port) return null
  const host = url.hostname.replace(/^www\./, '')
  if (host === 'github.com') {
    const parts = /^\/([^/]+)\/([^/]+)\/pull\/([1-9][0-9]{0,9})(?:\/|$)/.exec(url.pathname)
    if (!parts) return null
    const [, owner = '', repo = '', identifier = ''] = parts
    if (
      !/^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}$/i.test(owner) ||
      !/^[a-z0-9_.-]{1,100}$/i.test(repo) ||
      repo === '.' ||
      repo === '..' ||
      Number(identifier) > 2147483647
    )
      return null
    return { provider: 'github', scope: (owner + '/' + repo).toLowerCase(), identifier }
  }
  if (host === 'linear.app') {
    const parts =
      /^\/([a-z0-9][a-z0-9_-]{0,63})\/issue\/([a-z][a-z0-9]{0,9}-[1-9][0-9]{0,9})(?:\/[^/]*)?\/?$/i.exec(
        url.pathname,
      )
    if (parts?.[1] && parts[2])
      return { provider: 'linear', scope: parts[1].toLowerCase(), identifier: parts[2].toUpperCase() }
  }
  return null
}

export const linkLabel = (text: string, ref: LinkRef): string | null => {
  const label = text.trim()
  const short = ref.provider === 'github' ? 'PR #' + ref.identifier : ref.identifier
  if (!label) return short
  const same = trackedLink(/^https?:\/\//i.test(label) ? label : 'https://' + label)
  if (same?.provider === ref.provider && same.scope === ref.scope && same.identifier === ref.identifier)
    return short
  if (ref.provider === 'linear') return label.toUpperCase() === ref.identifier ? short : null
  return /^(?:(?:pr|pull request)\s*)?#(\d+)$/i.exec(label)?.[1] === ref.identifier ? short : null
}

type Preview = {
  readonly data: ReturnType<typeof createStore<LinkPreview | null>>
  readonly fetch: (foreground: boolean) => void
}

/** One per window. Duplicate links share a request, and a long transcript
 * cannot take every read worker on the server. No polling while hidden. */
export const createLinkCache = () => {
  const previews = new Map<string, Preview>()
  const queue: Array<() => Promise<void>> = []
  let active = 0
  const run = () => {
    if (active >= 4) return
    const job = queue.shift()
    if (!job) return
    active++
    void job().finally(() => {
      active--
      run()
    })
  }
  return (backends: Backends, profile: string, ref: LinkRef, clock: () => number): Preview => {
    const key = JSON.stringify([backends.connection, profile, ref.provider, ref.scope, ref.identifier])
    const found = previews.get(key)
    if (found) return found
    const data = createStore<LinkPreview | null>(null)
    let expires = 0
    let busy = false
    let retry = false
    const fetch = (foreground: boolean) => {
      if (busy || (clock() < expires && !(foreground && retry))) return
      busy = true
      const job = async () => {
        try {
          const client = await backends.client(profile)
          const preview = await client.call('links.preview', ref)
          data.set(preview)
          retry = false
          const settled = ['merged', 'closed', 'canceled', 'completed'].includes(preview.state)
          expires = clock() + (settled ? 30 : 5) * 60000
        } catch (error) {
          retry = !(
            error instanceof RpcError && ['not_found', 'unsupported', 'invalid_params'].includes(error.kind)
          )
          if (!retry) data.set(null)
          expires = clock() + 60000
        } finally {
          busy = false
        }
      }
      if (foreground) queue.unshift(job)
      else queue.push(job)
      run()
    }
    const preview = { data, fetch }
    previews.set(key, preview)
    if (previews.size > 256) {
      const oldest = previews.keys().next().value
      if (oldest !== undefined) previews.delete(oldest)
    }
    return preview
  }
}
