import { createContext } from 'react'
import type { LiveSession } from '../session/live'

/** The conversation that owns this text, including inside a background or split pane. */
export const ThreadSession = createContext<LiveSession | null>(null)
