export const Qr = ({ rows, label }: { readonly rows: readonly string[]; readonly label: string }) => {
  const size = rows.length
  const path = rows
    .map((line, y) =>
      Array.from(
        line.matchAll(/1+/g),
        run => 'M' + run.index + ' ' + y + 'h' + run[0].length + 'v1H' + run.index + 'z',
      ).join(''),
    )
    .join('')
  return (
    <svg
      className="msg-qr"
      role="img"
      aria-label={label}
      viewBox={'0 0 ' + size + ' ' + size}
      shapeRendering="crispEdges"
    >
      <rect width={size} height={size} fill="white" />
      <path d={path} fill="black" />
    </svg>
  )
}
