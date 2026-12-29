import React, { forwardRef } from 'react'
import { Icon } from './Icon.jsx'
import { HeaderAction } from './HeaderAction.jsx'
import './commonActions.css'

/**
 * The common + action: the one way a page offers "Add …" (Daily Ops' + Add
 * slot, Candidates' + Add, the Data Room's add buttons). A plus icon and the
 * label; `compact` keeps only the icon on phones while the label stays its
 * accessible name.
 *
 *   label      what is added, as a sentence: "Add credential", "Add link"
 *   short      the visible text when it is shorter than the label ("Add")
 *   variant    'primary' (default) | 'secondary' | 'ghost'
 *   size       'sm' | 'md' (default)
 *   placement  'inline' (default) | 'header'
 *
 * placement="header" is the page's own Add (owner, 15 Dec 2026): Candidates'
 * purple "+ Add", put in the shell header before the Search and notification
 * actions, on every page that creates records. It reads "+ Add" (an icon
 * alone on phones) and its name says what it adds ("Add credential"). A page
 * shows it only to someone allowed to add there, and it opens that page's
 * own form. Outside the shell it stays where it is written.
 */
export const AddAction = forwardRef(function AddAction({
  label,
  short,
  onClick,
  variant = 'primary',
  size = 'md',
  compact = false,
  iconSize,
  placement = 'inline',
  className = '',
  disabled,
  ...props
}, ref) {
  const header = placement === 'header'
  const small = header || size === 'sm'
  const classes = [
    'cand-btn',
    variant === 'primary' ? 'cand-btn--primary' : variant === 'ghost' ? 'cand-btn--ghost' : '',
    small ? 'cand-btn--sm' : '',
    'ui-add-action',
    header ? 'ui-add-action--header' : '',
    compact ? 'ui-add-action--compact' : '',
    className,
  ].filter(Boolean).join(' ')
  const visible = short || (header ? 'Add' : label)
  const button = (
    <button
      ref={ref}
      type="button"
      className={classes}
      onClick={onClick}
      disabled={disabled}
      aria-label={visible !== label ? label : undefined}
      title={header && visible !== label ? label : undefined}
      {...props}
    >
      <Icon name="plus" size={iconSize || (header ? 16 : small ? 14 : 16)} strokeWidth={2.2} />
      <span className="ui-add-action__label">{visible}</span>
    </button>
  )
  return header ? <HeaderAction>{button}</HeaderAction> : button
})

export default AddAction
