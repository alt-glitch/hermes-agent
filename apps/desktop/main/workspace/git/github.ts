/**
 * Pull requests through the GitHub CLI (`gh`): the badges of the branches the user has sessions
 * on, and creating one for the current branch. `gh` missing, signed out, or a repository without
 * a GitHub remote all read as `ghReady: false`.
 */

import type { PrList, PullRequest } from '@hermes/desktop-ipc'
import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'
import { push } from './review.ts'
import type { Git } from './run.ts'

const CHUNK = 50
const FIELDS = 'number state isDraft isCrossRepository title url headRefName'

const pr = (node: JsonRecord): PullRequest | null => {
  const { headRefName, url, number, state, title } = node
  return typeof headRefName === 'string' && typeof url === 'string'
    ? {
        branch: headRefName,
        number: typeof number === 'number' ? number : 0,
        state: typeof state === 'string' ? state.toLowerCase() : '',
        draft: node['isDraft'] === true,
        title: typeof title === 'string' ? title : '',
        url,
      }
    : null
}

/** A pull request asked by branch: the first of the branch's that is not a fork's. */
const ownNode = (value: unknown): JsonRecord | null => {
  const nodes = s.isRecord(value) ? value['nodes'] : undefined
  if (!Array.isArray(nodes)) return null
  return (
    nodes.find((node): node is JsonRecord => s.isRecord(node) && node['isCrossRepository'] !== true) ?? null
  )
}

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
  let incomplete = false
  for (const [someBranches, someNumbers] of chunks) {
    // oxlint-disable-next-line no-await-in-loop -- one request at a time against GitHub's rate limit
    const ran = await git.gh(repo, [
      'api',
      'graphql',
      '-f',
      `query=${query(owner, name, someBranches, someNumbers)}`,
    ])
    if (ran.code !== 0 || ran.cut) {
      incomplete = true
      continue
    }
    // A malformed answer drops its chunk; the others still count.
    const answer = s.parseJsonText(s.jsonObject, ran.stdout)
    const data = answer.ok ? answer.value['data'] : undefined
    const repository = s.isRecord(data) && s.isRecord(data['repository']) ? data['repository'] : {}
    if (
      !answer.ok ||
      answer.value['errors'] ||
      someBranches.some((_, i) => !('b' + i in repository)) ||
      someNumbers.some((_, i) => !('n' + i in repository))
    )
      incomplete = true
    for (const [key, value] of Object.entries(repository)) {
      // Asked by number, it is ours; asked by branch, a fork's PR shares our branch names, so it must not count.
      const node = key.startsWith('n') ? (s.isRecord(value) ? value : null) : ownNode(value)
      if (
        key.startsWith('b') &&
        (!s.isRecord(value) ||
          !Array.isArray(value['nodes']) ||
          value['nodes'].some(item => !s.isRecord(item)))
      )
        incomplete = true
      const found = node === null ? null : pr(node)
      if (
        found &&
        found.url.startsWith('https://') &&
        found.state &&
        (!key.startsWith('b') || found.branch === someBranches[Number(key.slice(1))])
      )
        prs.push(found)
      else if (node) incomplete = true
    }
  }
  return { ghReady: true, prs, ...(incomplete ? { incomplete } : {}) }
}

/** A failed push must never open a PR against an earlier remote commit. */
export async function createPullRequest(git: Git, repo: string, branch?: string): Promise<string> {
  await push(git, repo, branch)
  const ran = await git.gh(repo, ['pr', 'create', '--fill', '--draft', ...(branch ? ['--head', branch] : [])])
  if (ran.code !== 0 || ran.cut) {
    throw new Error(`gh pr create failed: ${ran.stderr.trim() || 'is gh installed and signed in?'}`)
  }
  const url = ran.stdout.trim().split('\n').at(-1)
  if (!url?.startsWith('https://'))
    throw new Error('GitHub CLI returned no pull request link. Check again before retrying.')
  return url
}
