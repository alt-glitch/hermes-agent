/** main's pixel square alert (components/ui/square-alert.tsx): the failed-turn card's mark. */
export const SquareAlert = ({ className }: { readonly className?: string }) => (
  <svg aria-hidden className={className} fill="currentColor" height="20" viewBox="0 0 20 20" width="20">
    <rect height="1.667" width="13.333" x="3.333" y="1.667" />
    <rect height="1.667" width="13.333" x="3.333" y="16.667" />
    <rect height="13.333" width="1.667" x="16.667" y="3.333" />
    <rect height="13.333" width="1.667" x="1.667" y="3.333" />
    <rect height="6.667" width="1.667" x="9.167" y="5" />
    <rect height="1.667" width="1.667" x="9.167" y="13.333" />
  </svg>
)
