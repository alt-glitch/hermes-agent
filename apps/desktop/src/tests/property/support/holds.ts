/**
 * `fc.assert` with the failing assertion and the shrunk counterexample in the thrown message,
 * which bun's reporter otherwise drops.
 */

import fc from 'fast-check'

const loud = <T>(numRuns: number): fc.Parameters<T> => ({
  numRuns,
  reporter: out => {
    if (!out.failed) return
    throw new Error(
      `${String(out.errorInstance)}\ncounterexample: ${JSON.stringify(out.counterexample)}\nseed: ${out.seed}`,
    )
  },
})

export function holds<T>(property: fc.IAsyncProperty<T>, numRuns: number): Promise<void>
export function holds<T>(property: fc.IProperty<T>, numRuns: number): void
export function holds<T>(
  property: fc.IProperty<T> | fc.IAsyncProperty<T>,
  numRuns: number,
): void | Promise<void> {
  return fc.assert(property as fc.IProperty<T>, loud<T>(numRuns))
}
