/**
 * The controls a settings row holds: a switch, a choice, a number, a line of text. Each shows a
 * value it is given and reports a new one; none of them owns state beyond the text being typed.
 * Text and numbers report on blur or Enter, never per keystroke, so a half-typed value is never
 * written. Both shells use these; each shell's stylesheet draws them.
 */

import { composing } from '../core/ime'
import { Select, Switch } from 'radix-ui'
import { useEffect, useState, type KeyboardEvent } from 'react'

import { Codicon } from '../ui/icon'
import './controls.css'

export const Toggle = ({
  label,
  checked,
  disabled,
  onChange,
}: {
  readonly label: string
  readonly checked: boolean
  readonly disabled?: boolean
  readonly onChange: (next: boolean) => void
}) => (
  <Switch.Root
    aria-label={label}
    checked={checked}
    className="s-switch"
    disabled={disabled}
    onCheckedChange={onChange}
  >
    <Switch.Thumb className="s-switch-thumb" />
  </Switch.Root>
)

export interface ChoiceOption {
  readonly value: string
  readonly label: string
  /** Listed but not choosable (main's `disabledOptions`: a backend that cannot run on this machine). */
  readonly disabled?: boolean
}

/** The empty string cannot be a Radix item value; it stands for "unset". */
const EMPTY = '__hermes_empty__'

export const Choice = ({
  value,
  options,
  onChange,
  label,
  placeholder,
  variant = 'default',
  width,
  disabled = false,
}: {
  readonly value: string
  readonly disabled?: boolean
  readonly options: readonly ChoiceOption[]
  readonly onChange: (next: string) => void
  /** Only some of main's selects carry a name (the model page's); most are named by their row. */
  readonly label?: string | undefined
  readonly placeholder?: string | undefined
  /** `search`: the lighter trigger of a searchable list (timezones). */
  readonly variant?: 'default' | 'search' | undefined
  /** `wide`: main's 18rem trigger (the main model's provider and model); `min`: at least 7rem. */
  readonly width?: 'wide' | 'min' | undefined
}) => (
  <Select.Root
    disabled={disabled}
    onValueChange={next => onChange(next === EMPTY ? '' : next)}
    {...(value === '' && !options.some(option => option.value === '') ? {} : { value: value || EMPTY })}
  >
    <Select.Trigger aria-label={label} className="s-choice" data-variant={variant} data-width={width}>
      <span className="s-choice-value">
        <Select.Value placeholder={placeholder} />
      </span>
      <Select.Icon asChild>
        <span className="s-choice-icon">
          <Codicon name="chevron-down" />
        </span>
      </Select.Icon>
    </Select.Trigger>
    <Select.Portal>
      <Select.Content className="s-choice-menu" position="popper" sideOffset={4}>
        <Select.Viewport>
          {options.map(option => (
            <Select.Item
              className="s-choice-item"
              disabled={option.disabled === true}
              key={option.value}
              value={option.value || EMPTY}
            >
              <Select.ItemText>{option.label}</Select.ItemText>
            </Select.Item>
          ))}
        </Select.Viewport>
      </Select.Content>
    </Select.Portal>
  </Select.Root>
)

const commitOnEnter = (event: KeyboardEvent<HTMLInputElement>): void => {
  if (event.key === 'Enter' && !composing(event.nativeEvent)) event.currentTarget.blur()
}

/** A text box whose draft follows the value until the user types, and reports on blur or Enter. */
const useDraft = (value: string): [string, (next: string) => void] => {
  const [draft, setDraft] = useState(value)
  useEffect(() => setDraft(value), [value])
  return [draft, setDraft]
}

export const NumberBox = ({
  value,
  placeholder,
  onCommit,
  label,
}: {
  readonly value: number | null
  readonly placeholder: string
  readonly onCommit: (next: number | null) => void
  readonly label?: string
}) => {
  const shown = value === null ? '' : String(value)
  const [draft, setDraft] = useDraft(shown)
  return (
    <input
      aria-label={label}
      className="s-input s-number"
      inputMode="numeric"
      onBlur={() => {
        if (draft === shown) return
        const parsed = draft.trim() === '' ? null : Number(draft)
        if (parsed !== null && !Number.isFinite(parsed)) setDraft(shown)
        else onCommit(parsed)
      }}
      onChange={event => setDraft(event.target.value)}
      onKeyDown={commitOnEnter}
      placeholder={placeholder}
      type="number"
      value={draft}
    />
  )
}

export const TextBox = ({
  value,
  placeholder,
  onCommit,
  label,
}: {
  readonly value: string
  readonly placeholder: string
  readonly onCommit: (next: string) => void
  readonly label?: string
}) => {
  const [draft, setDraft] = useDraft(value)
  return (
    <input
      aria-label={label}
      className="s-input"
      onBlur={() => {
        if (draft !== value) onCommit(draft)
      }}
      onChange={event => setDraft(event.target.value)}
      onKeyDown={commitOnEnter}
      placeholder={placeholder}
      type="text"
      value={draft}
    />
  )
}
