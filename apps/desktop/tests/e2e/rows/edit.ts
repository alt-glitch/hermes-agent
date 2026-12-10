import { expect } from 'bun:test'
import type { Driver } from '../harness.ts'
import type { Rows } from '../rows.ts'

export const editRows = (d: () => Driver): Rows => ({
  'edit.run': async () => {
    // Chromium's own commands on the caller's page: select everything, copy it.
    await d().send('clipboard.writeText', { text: '' })
    await d().send('edit.run', { action: 'selectAll' })
    await d().send('edit.run', { action: 'copy' })
    await Bun.sleep(200)
    expect(await d().invoke<string>('clipboard.readText')).toContain('main')
    await d().refusedSend('edit.run', { action: 'print' })
  },
  'edit.spell': async () => {
    await d().send('edit.spell', { action: 'learn', word: 'Hermesy' })
    await d().send('edit.spell', { action: 'forget', word: 'Hermesy' })
    await d().refusedSend('edit.spell', { action: 'learn', word: '../etc/passwd' })
  },
  'edit.spelling': async () => {
    // Needs a misspelling under a right click with a Hunspell dictionary Chromium downloads at
    // run time; not available on the test machine. The payload type is checked by the contract.
  },
})
