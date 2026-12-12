/**
 * Git in the user's workspaces: the coding rail's status, the review pane (changes, diffs,
 * stage, unstage, revert, commit, push, pull requests through `gh`), branches and worktrees,
 * and finding repositories.
 *
 * Reads run with the repository's own programs pinned off (hooks, filters, fsmonitor, pager),
 * because they run on whatever project is open without the user asking. Anything that changes
 * the repository is a channel of its own that the renderer calls on a user's click, and keeps
 * the repository's hooks, as a terminal git would. Any folder may be a repository (as in `main`);
 * reads answer empty on failure; changes reject with git's own message.
 */

import * as s from '../schema.ts'
import { id, invoke, out, path, push, send } from '../define.ts'

export interface StatusFile {
  readonly path: string
  readonly staged: boolean
  readonly unstaged: boolean
  readonly untracked: boolean
  readonly conflicted: boolean
}

export interface RepoStatus {
  /** Null when HEAD is detached. */
  readonly branch: string | null
  readonly defaultBranch: string | null
  readonly detached: boolean
  readonly ahead: number
  readonly behind: number
  readonly staged: number
  readonly unstaged: number
  readonly untracked: number
  readonly conflicted: number
  readonly changed: number
  /** Lines added and removed against HEAD, untracked files' lines included. */
  readonly added: number
  readonly removed: number
  /** At most 200. */
  readonly files: readonly StatusFile[]
}

export interface ChangedFile {
  readonly path: string
  /** Only single-file working-copy changes can be acted on. */
  readonly version?: string | null
  /** `M`, `A`, `D`, `R`, `C`, `U` (conflict) or `?` (untracked). */
  readonly status: string
  readonly staged: boolean
  readonly added: number
  readonly removed: number
}

export interface ChangeList {
  /** Paths beyond the review limit. Neither bulk operation can use a partial list. */
  readonly omitted: number
  readonly stageVersion: string | null
  readonly indexVersion: string | null
  readonly files: readonly ChangedFile[]
  /** The commit the changes are against (`branch` and `since` scopes), or null. */
  readonly base: string | null
}

export interface CommitContext {
  /** What a commit would take, capped; untracked files listed by name. */
  readonly diff: string
  /** The last ten commit subjects. */
  readonly recent: string
}

export interface Branch {
  readonly name: string
  readonly remote: boolean
  readonly isDefault: boolean
  readonly checkedOut: boolean
  readonly worktreePath: string | null
}

export interface Worktree {
  readonly path: string
  readonly branch: string | null
  readonly isMain: boolean
  readonly detached: boolean
  readonly locked: boolean
  /** Bound to the linked directory, git file, branch and commit shown in the picker. */
  readonly identity?: string
}

export interface WorktreeAdded {
  readonly path: string
  readonly branch: string
  readonly repoRoot: string
}

export interface FoundRepo {
  readonly root: string
  readonly label: string
}

export interface PullRequest {
  readonly branch: string
  readonly number: number
  readonly state: string
  readonly draft: boolean
  readonly title: string
  readonly url: string
}

export interface PrList {
  /** False when `gh` is missing, not signed in, or the repository has no GitHub remote. */
  readonly ghReady: boolean
  /** A partial reply may support badges but cannot establish that a branch has no PR. */
  readonly incomplete?: boolean
  readonly prs: readonly PullRequest[]
}

// Never starts with `-` (it would read as an option); none of the characters git refuses in a ref.
// oxlint-disable-next-line no-control-regex -- git refuses control characters in a ref
export const BRANCH = /^[^\s\-~^:?*[\\\x00-\x1f\x7f][^\s~^:?*[\\\x00-\x1f\x7f]{0,254}$/
// A revision: a branch, a sha, or one with `~n` / `^n`.
// oxlint-disable-next-line no-control-regex -- git refuses control characters in a ref
export const REVISION = /^[^\s\-:?*[\\\x00-\x1f\x7f][^\s:?*[\\\x00-\x1f\x7f]{0,254}$/

const repo = path
const worktreeUse = s.object({ path, kind: s.literal('edit', 'terminal', 'chat') })
const worktreeUses = s.array(worktreeUse, { max: 4096 })
export type WorktreeUse = s.Infer<typeof worktreeUse>
const branch = s.string({ pattern: BRANCH })
const revision = s.string({ pattern: REVISION })
const files = s.nullable(s.array(s.string({ min: 1, max: 4096 }), { max: 10_000 }))
const version = s.optional(s.string({ pattern: /^[a-f0-9]{64}$/ }))
const fileSelection = { repo, files, version }
const changeScope = s.literal('uncommitted', 'branch', 'since')

export const gitChannels = {
  'git.status': invoke(s.object({ repo }), out<RepoStatus | null>()),
  /** `uncommitted`: staged, unstaged and untracked; `branch`: since the trunk; `since`: since `ref`. */
  'git.changes': invoke(s.object({ repo, scope: changeScope, ref: s.optional(revision) }), out<ChangeList>()),
  /**
   * One file's unified diff. `worktree`: unstaged (an untracked file as all-added); `staged`;
   * `head`: everything against HEAD (the preview's diff view); `branch` and `since` as above.
   */
  'git.diff': invoke(
    s.object({
      repo,
      file: s.string({ min: 1, max: 4096 }),
      scope: s.literal('worktree', 'staged', 'head', 'branch', 'since'),
      ref: s.optional(revision),
    }),
    out<string>(),
  ),
  /** `files: null` requires the complete review's stageVersion. */
  'git.stage': invoke(s.object(fileSelection), out<void>()),
  'git.unstage': invoke(s.object(fileSelection), out<void>()),
  /** Discards changes (untracked files too); the renderer confirms first. */
  'git.revert': invoke(
    s.object({ ...fileSelection, edits: s.optional(s.array(path, { max: 4096 })) }),
    out<void>(),
  ),
  /** Unless stagedOnly, stages everything first when nothing is staged. */
  'git.commit': invoke(
    s.object({
      repo,
      message: s.string({ min: 1, max: 20_000 }),
      push: s.boolean,
      stagedOnly: s.optional(s.boolean),
      indexVersion: version,
    }),
    out<void>(),
  ),
  /** Sets the upstream on a branch's first push. */
  'git.push': invoke(s.object({ repo, branch: s.optional(branch) }), out<void>()),
  'git.commitContext': invoke(s.object({ repo }), out<CommitContext>()),
  /** The commit `ref` (default HEAD) names, or null. */
  'git.revParse': invoke(s.object({ repo, ref: s.optional(revision) }), out<string | null>()),
  /** Local branches, then remote ones without a local branch, most recent first. */
  'git.branches': invoke(s.object({ repo }), out<readonly Branch[]>()),
  /** Resolves with the branch, or null for a folder that is not a repository. */
  'git.switch': invoke(
    s.object({ repo, branch, edits: s.optional(s.array(path, { max: 4096 })) }),
    out<string | null>(),
  ),
  'git.worktrees': invoke(s.object({ repo }), out<readonly Worktree[]>()),
  /** The host requests a fresh snapshot. Only the host sees the paths. */
  'git.worktreeCheck': push(out<string>()),
  'git.worktreeUsage': send(s.object({ request: id, uses: s.nullable(worktreeUses) })),
  /**
   * A new worktree under `<repo>/.worktrees/`: a new branch (`branch`, default `hermes/<name>`)
   * off `base`, or a checkout of `existingBranch`. Makes the folder a repository if it is not.
   */
  'git.worktreeAdd': invoke(
    s.object({
      repo,
      name: s.optional(s.string({ min: 1, max: 100 })),
      branch: s.optional(branch),
      base: s.optional(revision),
      existingBranch: s.optional(branch),
      edits: s.optional(s.array(path, { max: 4096 })),
    }),
    out<WorktreeAdded>(),
  ),
  'git.worktreeRemove': invoke(
    s.object({
      repo,
      path,
      force: s.boolean,
      selection: s.optional(
        s.object({
          identity: s.string({ pattern: /^[a-f0-9]{64}$/ }),
          uses: worktreeUses,
        }),
      ),
    }),
    out<void>(),
  ),
  /** Repositories under `roots`, at most `depth` folders down (default 3); names only. */
  'git.scan': invoke(
    s.object({
      roots: s.array(path, { max: 32 }),
      depth: s.optional(s.number({ int: true, min: 0, max: 6 })),
    }),
    out<readonly FoundRepo[]>(),
  ),
  /** The pull requests of these branches (same-repository ones only) and of these numbers. */
  'git.prs': invoke(
    s.object({
      repo,
      branches: s.array(branch, { max: 300 }),
      numbers: s.array(s.number({ int: true, min: 1, max: 1e9 }), { max: 300 }),
    }),
    out<PrList>(),
  ),
  /** Pushes the selected branch, then creates a draft pull request. */
  'git.createPr': invoke(s.object({ repo, branch: s.optional(branch) }), out<string>()),
} as const
