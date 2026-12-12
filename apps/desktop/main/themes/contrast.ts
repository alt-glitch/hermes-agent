/** The inputs to color arithmetic are six-digit sRGB hex. */
const channel = (hex: string, offset: number) => parseInt(hex.slice(offset, offset + 2), 16)
const offsets = [1, 3, 5]

export const mix = (from: string, to: string, fraction: number) =>
  '#' +
  offsets
    .map(offset => {
      const start = channel(from, offset)
      return Math.round(start + (channel(to, offset) - start) * fraction)
        .toString(16)
        .padStart(2, '0')
    })
    .join('')

const luminance = (hex: string) => {
  const linear = (offset: number) => {
    const value = channel(hex, offset) / 255
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * linear(1) + 0.7152 * linear(3) + 0.0722 * linear(5)
}

const contrast = (a: string, b: string) => {
  const left = luminance(a) + 0.05
  const right = luminance(b) + 0.05
  return Math.max(left, right) / Math.min(left, right)
}

const ink = (bg: string, dark: string) => (contrast(bg, dark) > contrast(bg, '#ffffff') ? dark : '#ffffff')

/** Sidebar labels use the primary color. Keep the first legible shade in Desktop's 20% steps. */
export const accent = (original: string, sidebar: string) => {
  // Keep Desktop's white endpoint on dark surfaces unless even white falls below the target.
  const pole = contrast(sidebar, '#ffffff') >= 4.5 ? '#ffffff' : '#000000'
  let primary = original
  for (let amount = 0.2; amount <= 1 && contrast(primary, sidebar) < 4.5; amount += 0.2)
    primary = mix(original, pole, amount)
  return { primary, primaryForeground: ink(primary, '#161616') }
}
