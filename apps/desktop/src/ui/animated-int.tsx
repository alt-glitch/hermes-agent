import { motion, useSpring, useTransform } from 'motion/react'
import { useEffect } from 'react'

/** Main's snappy spring for counts (components/ui/diff-count.tsx). */
const SPRING = { stiffness: 320, damping: 30, mass: 0.5 } as const

/** A whole number that springs to a new value through Motion, written straight to the DOM (no React
 * render per frame). It starts at its value, so mounting or switching chats shows it at once; only a
 * live change springs. */
export const AnimatedInt = ({ value }: { readonly value: number }) => {
  const spring = useSpring(value, SPRING)
  const text = useTransform(spring, latest => Math.round(latest).toString())
  useEffect(() => spring.set(value), [value, spring])
  return <motion.span>{text}</motion.span>
}
