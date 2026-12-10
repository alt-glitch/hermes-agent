/**
 * Pull requests through the GitHub CLI (`gh`): the badges of the branches the user has sessions
 * on, and creating one for the current branch. `gh` missing, signed out, or a repository without
 * a GitHub remote all read as `ghReady: false`.
 */

import type { PrList, PullRequest } from '@hermes/desktop-ipc'
import { push } from './review.ts'
import type { Git } from './run.ts'

const CHUNK = 50
const FIELDS = 'number state isDraft isCrossRepository title url headRefName'

interface Node {
  readonly number?: unknown
  readonly state?: unknown
  readonly isDraft?: unknown
  readonly isCrossRepository?: unknown
  readonly title?: unknown
  readonly url?: unknown
  readonly headRefName?: unknown
}

const pr = (node: Node): PullRequest | null =>
  typeof node.headRefName === 'string' && typeof node.url === 'string'
    ? {
        branch: node.headRefName,
        number: typeof node.number === 'number' ? node.number : 0,
        state: typeof node.state === 'string' ? node.state.toLowerCase() : '',
        draft: node.isDraft === true,
        title: typeof node.title === 'string' ? node.title : '',
        url: node.url,
      }
    : null

/** One GraphQL query per 50 branches or numbers: asking per branch cannot be crowded out by newer PRs. */
function query(owner: string, name: string, branches: readonly string[], numbers: readonly number[]): string {
  const fields = [
    ...branches.map(
      (branch, i) =>
        `b${i}: pullRequests(headRefName: ${JSON.stringify(branch)}, first: 5, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { ${FIELDS} } }`,
    ),
    ...numbers.map((number, i) => `n${i}: pullRequest(number: ${number}) { ${FIELDS} }`),
  ]
  return `query { repository(owner: ${JSON.stringify(owner)}, name: ${JSON.stringify(name)}) {\n${fields.join('\n')}\n} }`
}

export async function pullRequests(
  git: Git,
  repo: string,
  branches: readonly string[],
  numbers: readonly number[],
): Promise<PrList> {
  const none: PrList = { ghReady: false, prs: [] }
  if (branches.length === 0 && numbers.length === 0) return none
  const view = await git
    .gh(repo, ['repo', 'view', '--json', 'nameWithOwner', '-q', '.nameWithOwner'])
    .catch(() => null)
  const [owner, name] = view?.code === 0 ? view.stdout.trim().split('/') : []
  if (owner === undefined || name === undefined) return none
  const chunks: [readonly string[], readonly number[]][] = []
  for (let i = 0; i < branches.length; i += CHUNK) chunks.push([branches.slice(i, i + CHUNK), []])
  for (let i = 0; i < numbers.length; i += CHUNK) chunks.push([[], numbers.slice(i, i + CHUNK)])
  const prs: PullRequest[] = []
  for (const [someBranches, someNumbers] of chunks) {
    // oxlint-disable-next-line no-await-in-loop -- one request at a time against GitHub's rate limit
    const ran = await git.gh(repo, [
      'api',
      'graphql',
      '-f',
      `query=${query(owner, name, someBranches, someNumbers)}`,
    ])
    if (ran.code !== 0) continue
    try {
      const repository =
        (JSON.parse(ran.stdout) as { data?: { repository?: Record<string, unknown> } }).data?.repository ?? {}
      for (const [key, value] of Object.entries(repository)) {
        // Asked by number, it is ours; asked by branch, a fork's PR shares our branch names, so it must not count.
        const node = key.startsWith('n')
          ? (value as Node | null)
          : (((value as { nodes?: Node[] } | null)?.nodes ?? []).find(n => n.isCrossRepository !== true) ??
            null)
        const found = node === null ? null : pr(node)
        if (found !== null) prs.push(found)
      }
    } catch {
      // A malformed answer drops its chunk; the others still count.
    }
  }
  return { ghReady: true, prs }
}

/** Pushes the branch, then `gh pr create --fill`; resolves with the new pull request's URL. */
export async function createPullRequest(git: Git, repo: string): Promise<string> {
  await push(git, repo).catch(() => undefined)
  const ran = await git.gh(repo, ['pr', 'create', '--fill'])
  if (ran.code !== 0) {
    throw new Error(`gh pr create failed: ${ran.stderr.trim() || 'is gh installed and signed in?'}`)
  }
  return (
    ran.stdout
      .trim()
      .split('\n')
      .findLast(line => line !== '') ?? ''
  )
}
