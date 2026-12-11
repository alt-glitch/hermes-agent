/** Class lists: joined as `clsx` joins them, Tailwind conflicts resolved last-wins (`main`'s `cn`). */

import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export const cn = (...inputs: ClassValue[]): string => twMerge(clsx(inputs))
