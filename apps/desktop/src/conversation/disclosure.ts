/**
 * What the reader opened or closed in a thread outlives the row that drew it. The thread is
 * windowed: a turn scrolled far away unmounts, and when it comes back it must be as the reader
 * left it (t3code keeps its run and work-group disclosures beside the list for the same reason).
 * One memory per mounted thread; nothing is persisted.
 */

import { createContext, useContext, useState } from 'react'

export const Disclosures = createContext<Map<string, boolean> | null>(null)

/** The reader's choice for `key` (null: never chosen, the row's default applies), and how to make one. */
export const useDisclosure = (key: string): readonly [boolean | null, (next: boolean) => void] => {
  const memory = useContext(Disclosures)
  const [value, setValue] = useState<boolean | null>(() => memory?.get(key) ?? null)
  const set = (next: boolean): void => {
    memory?.set(key, next)
    setValue(next)
  }
  return [value, set]
}
