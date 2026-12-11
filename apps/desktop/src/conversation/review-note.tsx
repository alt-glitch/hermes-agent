/**
 * What a background self-improvement review saved, as main draws it (`review-note.tsx`, settled
 * state): the brain glyph and the label in the memory row's gold-to-purple ink, then the detail.
 * The server sends it as a `notice` whose text is main's CLI line ("💾 Self-improvement review:
 * ..."); the row draws its own glyph, so the leading 💾 goes.
 */

import './review-note.css'

/** Phosphor's filled brain (MIT), the glyph main's memory rows use. */
const BRAIN =
  'M248,124a56.11,56.11,0,0,0-32-50.61V72a48,48,0,0,0-88-26.49A48,48,0,0,0,40,72v1.39a56,56,0,0,0,0,101.22V176a48,48,0,0,0,88,26.49A48,48,0,0,0,216,176v-1.39A56.09,56.09,0,0,0,248,124ZM88,208a32,32,0,0,1-31.81-28.56A55.87,55.87,0,0,0,64,180h8a8,8,0,0,0,0-16H64A40,40,0,0,1,51.2,86.1a8,8,0,0,0,5.6-6.83A32,32,0,0,1,120,72v75.36A47.79,47.79,0,0,0,88,136a8,8,0,0,0,0,16,32,32,0,0,1,32,32A24,24,0,0,1,88,208Zm104-44h-8a8,8,0,0,0,0,16h8a55.87,55.87,0,0,0,7.81-.56A32,32,0,1,1,136,184a32,32,0,0,1,32-32,8,8,0,0,0,0-16,47.79,47.79,0,0,0-32,11.36V72a32,32,0,0,1,63.2-7.27,8,8,0,0,0,5.6,6.83A40,40,0,0,1,192,164Z'

/** The review glyph main's CLI line starts with. */
const REVIEW_GLYPH = '\u{1F4BE}'

export interface Review {
  readonly label: string
  readonly detail: string
}

/** A review notice's label and detail; null for any other notice. */
export const reviewOf = (text: string): Review | null => {
  if (!text.startsWith(REVIEW_GLYPH)) return null
  const words = text.replace(/^[^\p{L}\p{N}]+/u, '')
  const colon = words.indexOf(':')
  if (colon <= 0) return { label: words.trim(), detail: '' }
  return { label: words.slice(0, colon).trim(), detail: words.slice(colon + 1).trim() }
}

export const ReviewNote = ({ review }: { readonly review: Review }) => (
  <div className="review-note" data-role="system">
    <span className="review-note-glyph">
      <svg aria-hidden fill="currentColor" height="14" viewBox="0 0 256 256" width="14">
        <path d={BRAIN} />
      </svg>
    </span>
    <span className="review-note-title">{review.label}</span>
    {review.detail !== '' && <span className="review-note-detail">{review.detail}</span>}
  </div>
)
