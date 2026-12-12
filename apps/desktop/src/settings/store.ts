/**
 * The settings feature's state: one profile's config as its server has it, the schema's defaults,
 * and the writes the user made that the server has not confirmed yet.
 *
 * Config belongs to the server. A value shown is the server's (or the schema default when the
 * server's config lacks the key), overlaid by the user's own unconfirmed edit so a switch moves
 * the moment it is clicked. A write sends a change set with the revision it was made against; a
 * conflict (another window or the CLI wrote meanwhile) re-reads and applies the same edit to what
 * is there now, so an edit never overwrites a change it did not see, and never vanishes either.
 * A write that fails drops the overlay: the control falls back to what the server holds and the
 * failure is reported, never shown as saved. Nothing is ever written that the user did not change.
 */

import { RpcError, type ConfigField, type Json, type WireClient } from '@hermes/wire'

import { createResource, type Resource } from '../core/latest'
import { createStore, type ReadStore, type Store } from '../core/store'

export interface ConfigView {
  /** The merged config, nested as config.yaml is. */
  readonly values: Readonly<Record<string, Json>>
  readonly revision: string
  readonly auxiliaryPins: Readonly<Record<string, string>>
}

export type WriteResult =
  | { readonly status: 'saved' }
  | { readonly status: 'failed'; readonly message: string }

export interface SettingsStore {
  /** The profile the scoped pages read and write ("Applies to"). */
  readonly scope: Store<string>
  retire(profile: string): void
  config(profile: string): Resource<ConfigView>
  readonly schema: Resource<ReadonlyMap<string, ConfigField>>
  /** Unconfirmed edits per `profile\u0000key`. */
  readonly pending: ReadStore<ReadonlyMap<string, Json>>
  /** Read the scope's config and the schema if they are not read yet. */
  open(profile: string): void
  /** Each caller gets its own outcome, even if another edit completes in the same tick. */
  write(profile: string, key: string, value: Json): Promise<WriteResult>
  writeBatch(profile: string, changes: Readonly<Record<string, Json>>): Promise<WriteResult>
}

/** A dotted key's value in a nested config; `undefined` when a step is missing. */
export const pick = (values: Readonly<Record<string, Json>>, key: string): Json | undefined => {
  let node: Json | undefined = values as Json
  for (const step of key.split('.')) {
    if (node === null || typeof node !== 'object' || Array.isArray(node)) return undefined
    node = (node as Readonly<Record<string, Json>>)[step]
  }
  return node
}

export const pendingKey = (profile: string, key: string): string => `${profile}\u0000${key}`

export const createSettingsStore = (deps: {
  readonly client: (profile: string) => Promise<WireClient>
  readonly home: string
}): SettingsStore => {
  const configs = new Map<string, Resource<ConfigView>>()
  const pending = createStore<ReadonlyMap<string, Json>>(new Map())
  const config = (profile: string): Resource<ConfigView> => {
    let resource = configs.get(profile)
    if (resource === undefined) {
      resource = createResource(async () => {
        const snapshot = await (await deps.client(profile)).call('config.get', {})
        return {
          values: snapshot.values,
          revision: snapshot.revision,
          auxiliaryPins: snapshot.auxiliary_pins,
        }
      })
      configs.set(profile, resource)
    }
    return resource
  }
  const schema = createResource(async () => {
    const result = await (await deps.client(deps.home)).call('config.schema')
    return new Map(result.fields.map(field => [field.key, field]))
  })
  const send = async (profile: string, changes: Readonly<Record<string, Json>>): Promise<void> => {
    const client = await deps.client(profile)
    const resource = config(profile)
    const attempt = () =>
      client.call('config.set', {
        changes,
        revision: resource.state.get().value?.revision ?? null,
      })
    try {
      await attempt()
    } catch (error) {
      // Someone else wrote first: read what is there now and apply the same edit to it, once.
      if (!(error instanceof RpcError) || error.kind !== 'conflict') throw error
      await resource.load(profile)
      await attempt()
    }
  }

  const writeBatch: SettingsStore['writeBatch'] = async (profile, changes) => {
    const edits = Object.entries(changes).map(([key, value]) => [pendingKey(profile, key), value] as const)
    pending.update(current => new Map([...current, ...edits]))
    try {
      await send(profile, changes)
      await config(profile).load(profile)
      return { status: 'saved' }
    } catch (error) {
      return { status: 'failed', message: error instanceof Error ? error.message : String(error) }
    } finally {
      pending.update(current => {
        const next = new Map(current)
        for (const [id, value] of edits) if (current.get(id) === value) next.delete(id)
        return next
      })
    }
  }

  const scope = createStore(deps.home)
  return {
    scope,
    retire: profile => {
      configs.delete(profile)
      if (scope.get() === profile) scope.set(deps.home)
    },
    config,
    schema,
    pending,
    open: profile => {
      if (schema.state.get().status === 'idle') void schema.load('schema')
      const resource = config(profile)
      if (resource.state.get().status === 'idle') void resource.load(profile)
    },
    writeBatch,
    write: (profile, key, value) => writeBatch(profile, { [key]: value }),
  }
}
