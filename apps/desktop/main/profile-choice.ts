/** active-profile.json belongs to Desktop. The last local launch, explicit
 * machine/profile choice and remembered remote profiles have separate owners. */
import { lstatSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { DEFAULT_PROFILE, parseProfileId, s } from '@hermes/desktop-ipc'
import type { ParamsOf, ProfileId } from '@hermes/desktop-ipc'
import { CONNECTIONS_FILE } from './connections/store.ts'
import { readDoc, readLoose, replaceDoc, withLock, type Doc } from './shared-file.ts'

const profileOf = (value: unknown) => (typeof value === 'string' ? parseProfileId(value) : null)
const lastUsed = (doc: Doc) =>
  typeof doc['profile'] === 'string' ? parseProfileId(doc['profile'].trim()) : null

/** As in core/home.py. A runtime-created empty directory is not a profile.
 * An unreadable marker must not be treated as proof of deletion. */
function live(home: string, name: ProfileId) {
  if (name === DEFAULT_PROFILE) return true
  const root = join(home, 'profiles')
  if (lstatSync(join(root, '.deleted', name), { throwIfNoEntry: false })) return false
  const directory = join(root, name)
  if (!statSync(directory, { throwIfNoEntry: false })?.isDirectory()) return false
  return ['config.yaml', '.env', 'SOUL.md', 'profile.yaml', 'auth.json', 'state.db'].some(marker => {
    const item = lstatSync(join(directory, marker), { throwIfNoEntry: false })
    return item?.isFile() || item?.isSymbolicLink()
  })
}

const remoteMode = (mode: unknown) => mode === 'remote' || mode === 'ssh' || mode === 'cloud'

/** A pre-registry route may name a remote. Retain only its placement,
 * never its credentials or launcher configuration. */
function legacyOwners(userData: string, home?: string) {
  let uncertain = false
  const read = (path: string) => {
    try {
      const { doc, corrupt } = readDoc(path)
      if (corrupt) uncertain = true
      return doc
    } catch {
      uncertain = true
      return null
    }
  }
  const current = home ? read(join(home, CONNECTIONS_FILE)) : null
  const source = read(join(userData, 'connection.json'))
  const registry = current ?? read(join(userData, 'connections.json')) ?? source
  const primary = registry?.['primary']
  const global = uncertain || remoteMode(source?.['mode']) || (primary !== undefined && primary !== 'local')
  const profiles = source?.['profiles']
  const overrides = new Set<string>()
  if (s.isRecord(profiles))
    for (const [name, entry] of Object.entries(profiles)) {
      if (s.isRecord(entry) && remoteMode(entry['mode'])) overrides.add(name)
    }
  return (name: ProfileId) => global || overrides.has(name)
}

function selection(doc: Doc, gateway: string, legacy: ReturnType<typeof legacyOwners>) {
  const route = doc['defaultRoute']
  if (!s.isRecord(route)) return null
  const profile = profileOf(route['profile'])
  if (!profile) return null
  if (route['connectionId'] === null && !legacy(profile)) return gateway === 'local' ? profile : null
  return route['connectionId'] === gateway ? profile : null
}

type Change = ParamsOf<'profile.changeDefault'>['change']

export class ProfileChoice {
  readonly #path: string
  #legacy: ReturnType<typeof legacyOwners>
  readonly #userData: string
  #queue: Promise<void> = Promise.resolve()
  #revision = 0
  #explicit = false

  constructor(userData: string) {
    this.#userData = userData
    this.#path = join(userData, 'active-profile.json')
    this.#legacy = legacyOwners(userData)
  }

  get(doc = readLoose(this.#path) ?? {}) {
    return lastUsed(doc)
  }

  #write(update: (before: Doc) => Doc) {
    const write = this.#queue.then(() =>
      withLock(this.#path, held => {
        const { doc, corrupt } = readDoc(this.#path)
        if (corrupt)
          throw new Error('Could not read active-profile.json. The saved profile has not been changed.')
        const before = doc ?? {}
        const next = update(before)
        if (next !== before) {
          replaceDoc(this.#path, next, false, held)
          this.#revision++
        }
      }),
    )
    this.#queue = write.catch(() => undefined)
    return write
  }

  /** An explicit --profile is always attempted. Only prune local memories
   * when this machine can establish that the named profile is gone. */
  async launch(home: string, explicit: ProfileId | null, remote: boolean, warn: () => void) {
    this.#legacy = legacyOwners(this.#userData, home)
    this.#explicit = explicit !== null
    if (remote) return explicit ?? DEFAULT_PROFILE
    let launch = explicit ?? DEFAULT_PROFILE
    const plan = (doc: Doc) => {
      const remembered = this.get(doc)
      const saved = selection(doc, 'local', this.#legacy)
      const gone = (name: ProfileId) => name !== explicit && !live(home, name)
      const local = remembered && !this.#legacy(remembered) ? remembered : null
      const forget = local && gone(local)
      const clear = saved && gone(saved)
      launch = explicit ?? (forget ? DEFAULT_PROFILE : (local ?? DEFAULT_PROFILE))
      if (!clear && !forget && (!explicit || explicit === remembered)) return doc
      return {
        ...doc,
        ...(forget || explicit ? { profile: launch } : {}),
        ...(clear ? { defaultRoute: null } : {}),
      }
    }
    try {
      const before = readLoose(this.#path) ?? {}
      if (plan(before) !== before) await this.#write(plan)
    } catch {
      warn()
    }
    return launch
  }

  read(target: ParamsOf<'profile.readDefault'>) {
    const doc = readLoose(this.#path) ?? {}
    const gateway = target.gateway
    const profile = selection(doc, gateway, this.#legacy)
    const last =
      gateway !== 'local' && s.isRecord(doc['connectionProfiles'])
        ? profileOf(doc['connectionProfiles'][gateway])
        : null
    return {
      ...target,
      revision: this.#revision,
      profile,
      initial: this.#explicit ? null : (profile ?? last),
    }
  }

  /** Only a successful, explicit registry removal retires its remembered
   * route. A missing or incomplete list is not evidence of removal. */
  forgetGateway(id: string) {
    return this.#write(doc => {
      const saved = doc['defaultRoute']
      const profiles = doc['connectionProfiles']
      const reset = s.isRecord(saved) && saved['connectionId'] === id
      const remove = s.isRecord(profiles) && Object.hasOwn(profiles, id)
      if (!reset && !remove) return doc
      return {
        ...doc,
        ...(reset ? { defaultRoute: null } : {}),
        ...(remove ? { connectionProfiles: { ...profiles, [id]: undefined } } : {}),
      }
    })
  }

  /** Re-read inside the lock. A rename or delete updates only matching
   * references. Another window may already have chosen a different agent. */
  change(check: () => string, change: Change) {
    return this.#write(doc => {
      const gateway = check()
      const local = gateway === 'local'
      const { profile } = change
      if (change.kind === 'choose') {
        return { ...doc, defaultRoute: { connectionId: gateway, profile } }
      }
      const next = change.to
      const updated = { ...doc }
      if (local && lastUsed(doc) === profile && !this.#legacy(profile))
        updated['profile'] = next ?? DEFAULT_PROFILE
      if (selection(doc, gateway, this.#legacy) === profile && s.isRecord(doc['defaultRoute']))
        updated['defaultRoute'] = next ? { ...doc['defaultRoute'], profile: next } : null
      if (!local && s.isRecord(doc['connectionProfiles']) && doc['connectionProfiles'][gateway] === profile)
        updated['connectionProfiles'] = { ...doc['connectionProfiles'], [gateway]: next ?? undefined }
      return Object.keys(updated).some(key => updated[key] !== doc[key]) ? updated : doc
    })
  }
}
