import { expect } from 'bun:test'
import type { UninstallSummary } from '@hermes/desktop-ipc'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

// A tree run (no install stamp) may remove code; the stand-in `hermes` answers the summary.
export const uninstallRows = (d: () => Driver): Rows => ({
  'uninstall.summary': async () => {
    expect(await d().invoke<UninstallSummary>('uninstall.summary')).toMatchObject({
      hermesHome: d().app.home,
      agentInstalled: true,
      probe: 'cli',
      runningAppPath: null,
      codeRemovalAllowed: true,
      nativeRemovalInstructions: null,
    })
  },
  'uninstall.run': async () => {
    // uninstall.test.ts runs one (the app quits); a mode the command line does not have is refused.
    expect(await d().refused('uninstall.run', { mode: 'data' })).toContain('uninstall.run')
  },
  'uninstall.openAppsSettings': async () => {
    // Only for an install Windows owns.
    expect(await d().invoke('uninstall.openAppsSettings')).toBeNull()
  },
})
