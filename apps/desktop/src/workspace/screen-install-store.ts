/** The Screen install's state for one pane (main's ScreenInstallCard logic): the plan from
 * `display.installPlan`, `display.install` with sudo's password when the plan says it asks, and the
 * output read with `display.installLog {after}` until the install ends. The pane owns it: `dispose`
 * stops the reads. */
import type { DisplayInstallPlan, WireClient } from '@hermes/wire'

import { createStore } from '../core/store'

/** main's LOG_KEEP: the pane shows the last lines only. */
export const LOG_KEEP = 200

export type InstallPhase = 'idle' | 'running' | 'failed' | 'done'

export interface InstallView {
  readonly plan: DisplayInstallPlan | null
  readonly phase: InstallPhase
  readonly log: readonly string[]
  /** The package manager's exit code once it ended (-1 no password, -2 no sudo, -9 out of time). */
  readonly code: number | null
  /** A refusal or a lost connection, in the gateway's words. */
  readonly error: string
}

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

export const screenInstall = (
  client: () => Promise<Pick<WireClient, 'call'>>,
  onInstalled: () => void,
  pollMs = 1000,
) => {
  const view = createStore<InstallView>({ plan: null, phase: 'idle', log: [], code: null, error: '' })
  const update = (change: Partial<InstallView>) => view.update(current => ({ ...current, ...change }))
  let reading = 0
  let timer: ReturnType<typeof setTimeout> | undefined

  /** Read the output from the start of this install until it ends; a newer read or `dispose` stops this one. */
  const follow = () => {
    const mine = ++reading
    let after = 0
    const read = async () => {
      try {
        const progress = await (await client()).call('display.installLog', { after })
        if (mine !== reading) return
        after = progress.next
        if (progress.lines.length)
          view.update(current => ({ ...current, log: [...current.log, ...progress.lines].slice(-LOG_KEEP) }))
        if (progress.running) timer = setTimeout(() => void read(), pollMs)
        else if (progress.code === 0) {
          update({ phase: 'done', code: 0 })
          onInstalled()
        } else update({ phase: 'failed', code: progress.code })
      } catch (error) {
        if (mine === reading) update({ phase: 'failed', error: describe(error) })
      }
    }
    void read()
  }

  const load = async () => {
    try {
      const plan = await (await client()).call('display.installPlan')
      update({ plan })
      if (plan.running) {
        update({ phase: 'running', log: [] })
        follow()
      }
    } catch (error) {
      update({ error: describe(error) })
    }
  }

  const install = async (password: string) => {
    const plan = view.get().plan
    if (!plan || view.get().phase === 'running') return
    update({ phase: 'running', log: [], code: null, error: '' })
    try {
      await (await client()).call('display.install', plan.needs_password ? { password } : {})
    } catch (error) {
      update({ phase: 'failed', error: describe(error) })
      return
    }
    follow()
  }

  const dispose = () => {
    reading++
    clearTimeout(timer)
  }

  return { view, load, install, dispose }
}
