/**
 * T7: a reply to a superseded request never overwrites newer state
 * (notes/bugclasses/desktop-tui-state.md). Requests overlap and complete in any order, some
 * fail, the scope switches between owners, and the backend pushes values in between. After
 * every step the resource equals a latest-wins model.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { createResource, type ResourceState } from '../../core/latest'
import { holds } from './support/holds'

type Command =
  | { readonly kind: 'load'; readonly scope: string }
  | { readonly kind: 'push'; readonly scope: string; readonly value: number }
  | { readonly kind: 'settle'; readonly pick: number; readonly ok: boolean; readonly value: number }

const scope = fc.constantFrom('owner-a', 'owner-b')
const command: fc.Arbitrary<Command> = fc.oneof(
  fc.record({ kind: fc.constant('load' as const), scope }),
  fc.record({ kind: fc.constant('push' as const), scope, value: fc.integer({ min: 0, max: 9 }) }),
  fc.record({
    kind: fc.constant('settle' as const),
    pick: fc.nat(),
    ok: fc.boolean(),
    value: fc.integer({ min: 0, max: 9 }),
  }),
)

interface Model {
  scope: string | null
  pending: number | null
  value: number | null
  status: ResourceState<number>['status']
}

const flush = async (): Promise<void> => {
  for (let i = 0; i < 4; i++) await Promise.resolve()
}

describe('latest-wins resource', () => {
  test('commits only the newest request for the current scope, and pushes beat older requests', async () => {
    await holds(
      fc.asyncProperty(fc.array(command, { maxLength: 30 }), async commands => {
        const open: { id: number; resolve: (v: number) => void; reject: (e: Error) => void }[] = []
        let issued = 0
        const resource = createResource<number>(
          () =>
            new Promise<number>((resolve, reject) => {
              open.push({ id: issued++, resolve, reject })
            }),
        )
        const model: Model = { scope: null, pending: null, value: null, status: 'idle' }
        for (const c of commands) {
          if (c.kind === 'load') {
            const id = issued
            void resource.load(c.scope)
            model.value = model.scope === c.scope ? model.value : null
            model.scope = c.scope
            model.pending = id
            model.status = 'loading'
          } else if (c.kind === 'push') {
            resource.push(c.scope, c.value)
            if (model.scope === null || model.scope === c.scope) {
              model.scope = c.scope
              model.pending = null
              model.value = c.value
              model.status = 'ready'
            }
          } else if (open.length > 0) {
            const [request] = open.splice(c.pick % open.length, 1)
            if (request === undefined) continue
            if (c.ok) request.resolve(c.value)
            else request.reject(new Error('refused'))
            if (model.pending === request.id) {
              model.pending = null
              model.status = c.ok ? 'ready' : 'failed'
              if (c.ok) model.value = c.value
            }
          }
          await flush()
          const state = resource.state.get()
          expect({ scope: state.scope, value: state.value, status: state.status }).toEqual({
            scope: model.scope,
            value: model.value,
            status: model.status,
          })
        }
      }),
      300,
    )
  })
})
