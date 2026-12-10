/**
 * `fc.assert` with the failing assertion and the shrunk counterexample in the thrown message,
 * which bun's reporter otherwise drops.
 */

import fc from 'fast-check'

export const holds = <T>(property: fc.IProperty<T>, numRuns: number): void =>
  fc.assert(property, {
    numRuns,
    reporter: out => {
      if (!out.failed) return
      throw new Error(`${String(out.errorInstance)}\ncounterexample: ${JSON.stringify(out.counterexample)}\nseed: ${out.seed}`)
    }
  })
