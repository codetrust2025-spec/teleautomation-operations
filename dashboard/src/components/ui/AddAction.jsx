import React, { forwardRef } from 'react'
import { Icon } from './Icon.jsx'
import './commonActions.css'

/**
 * The common + action: the one way a page offers "Add …" (Daily Ops' + Add
 * slot, Candidates' + Add, the Data Room's add buttons). A plus icon and the
 * label; `compact` keeps only the icon on phones while the label stays its
 * accessible name.
 *
 *   label    what is added, as a sentence: "Add credential", "Add link"
 *   short    the visible text when it is shorter than the label ("Add")
 *   variant  'primary' (default) | 'secondary' | 'ghost'
 *   size     'sm' | 'md' (default)
 */
export const AddAction = forwardRef(function AddAction({
  label,
  short,
  onClick,
  variant = 'primary',
  size = 'md',
  compact = false,
  iconSize,
  className = '',
  disabled,
  ...props
}, ref) {
  const classes = [
    'cand-btn',
    variant === 'primary' ? 'cand-btn--primary' : variant === 'ghost' ? 'cand-btn--ghost' : '',
    size === 'sm' ? 'cand-btn--sm' : '',
    'ui-add-action',
    compact ? 'ui-add-action--compact' : '',
    className,
  ].filter(Boolean).join(' ')
  const visible = short || label
  return (
    <button
      ref={ref}
      type="button"
      className={classes}
      onClick={onClick}
      disabled={disabled}
      aria-label={visible !== label ? label : undefined}
      {...props}
    >
      <Icon name="plus" size={iconSize || (size === 'sm' ? 14 : 16)} strokeWidth={2.2} />
      <span className="ui-add-action__label">{visible}</span>
    </button>
  )
})

export default AddAction
