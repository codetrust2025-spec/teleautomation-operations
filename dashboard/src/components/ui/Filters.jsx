import React, { forwardRef, useCallback, useState } from 'react'
import { Icon } from './Icon.jsx'
import { AnchoredPopover } from './AnchoredPopover.jsx'
import { ResetFilters } from './ResetFilters.jsx'
import { MobileSheet, MobileSheetSection } from '../mobile/MobileSheet.jsx'
import { DESKTOP_QUERY, PHONE_QUERY, useMediaQuery } from '../../utils/useMediaQuery.js'
import './filters.css'

/**
 * The filters of every page, drawn the Daily Ops way (owner, 16 Dec 2026).
 *
 *   FilterButton     [filter icon] Filters [n] [chevron]: the one button that
 *                    opens filters, with the number in use.
 *   FilterDisclosure the tablet row: Filters [n], the fields wrap below it.
 *   FilterPanel      the panel under a Filters button: title, fields, and a
 *                    footer with Reset (where the page has one) and Apply.
 *   FilterSheet      the phone's bottom sheet: fields, then Reset and Apply.
 *   FilterBar        a page's filter row: search, fields, sort, Reset and the
 *                    page's actions. Inline on desktop, the fields behind
 *                    Filters on a tablet, in the sheet on a phone.
 *   FilterSelect     a dropdown; SortSelect the sort one; FilterSearch the
 *                    search box; FilterField a labelled field in a panel.
 *
 * Every control keeps its page's own state and behaviour: a filter that
 * applies on change still does, wherever it is drawn.
 */

const cx = (...names) => names.filter(Boolean).join(' ')

/** "Filters, 2 in use" for screen readers; the badge shows the 2. */
export function filterButtonName(label, count) {
  return count > 0 ? `${label}, ${count} in use` : label
}

export const FilterButton = forwardRef(function FilterButton({
  count = 0,
  label = 'Filters',
  open = false,
  iconOnly = false,
  summary = '',
  as: Tag = 'button',
  className = '',
  ...props
}, ref) {
  return (
    <Tag
      ref={ref}
      type={Tag === 'button' ? 'button' : undefined}
      className={cx('ui-filter-button', count > 0 && 'ui-filter-button--active', open && 'ui-filter-button--open', iconOnly && 'ui-filter-button--icon', className)}
      aria-label={filterButtonName(label, count)}
      {...props}
    >
      <span className="ui-filter-button__icon" aria-hidden="true"><Icon name="filter" size={iconOnly ? 19 : 14} strokeWidth={2.2} /></span>
      {!iconOnly && <span className="ui-filter-button__label">{label}</span>}
      {count > 0 && <span className="ui-filter-button__badge" aria-hidden="true">{iconOnly ? count : `(${count})`}</span>}
      {summary && !iconOnly && <span className="ui-filter-button__summary" aria-hidden="true">{summary}</span>}
      {!iconOnly && <span className="ui-filter-button__chevron" aria-hidden="true"><Icon name="chevron-down" size={13} strokeWidth={2.2} /></span>}
    </Tag>
  )
})

/** Filters [n] that opens the fields below it, in the page's own row. */
export function FilterDisclosure({ count = 0, children, label = 'Filters', className = '' }) {
  const [open, setOpen] = useState(false)
  return (
    <details className={cx('ui-filter-disclosure', className)} onToggle={event => setOpen(event.currentTarget.open)}>
      <FilterButton as="summary" count={count} label={label} open={open} className="ui-filter-disclosure__summary" />
      <div className="ui-filter-disclosure__fields">{children}</div>
    </details>
  )
}

/** A labelled field in a panel or a sheet. */
export function FilterField({ label, children, className = '', as: Tag = 'div' }) {
  return (
    <Tag className={cx('ui-filter-field', className)}>
      <span className="ui-filter-field__label">{label}</span>
      {children}
    </Tag>
  )
}

/**
 * A dropdown. A native select, so a phone gets its own picker; options are
 * [{ value, label }]. `active` marks a filter in use (default: a value other
 * than '' or 'all').
 */
export function FilterSelect({
  label,
  value,
  options = [],
  onChange,
  icon = '',
  active,
  className = '',
  selectRef,
  id,
  title,
  disabled = false,
}) {
  const on = active ?? (value !== '' && value !== 'all' && value != null)
  return (
    <label className={cx('ui-filter-select', icon && 'ui-filter-select--icon', on && 'ui-filter-select--active', className)} title={title}>
      {icon && <Icon name={icon} size={15} className="ui-filter-select__icon" aria-hidden="true" />}
      <select ref={selectRef} id={id} aria-label={label} value={value} onChange={event => onChange?.(event.target.value)} disabled={disabled}>
        {options.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
      </select>
      <Icon name="chevron-down" size={13} strokeWidth={2.2} className="ui-filter-select__chevron" aria-hidden="true" />
    </label>
  )
}

/** The sort dropdown: never counted as a filter, and Reset leaves it. */
export function SortSelect({ label = 'Sort', ...props }) {
  return <FilterSelect icon="sort" label={label} active={false} {...props} className={cx('ui-filter-select--sort', props.className)} />
}

/** The search box of a filter row. */
export function FilterSearch({ value, onChange, placeholder = 'Search', label = 'Search', className = '', inputRef, title, type = 'search', ...props }) {
  return (
    <label className={cx('ui-filter-search', className)} title={title}>
      <Icon name="search" size={15} className="ui-filter-search__icon" aria-hidden="true" />
      <input ref={inputRef} type={type} value={value} onChange={event => onChange?.(event.target.value)} placeholder={placeholder} aria-label={label} {...props} />
    </label>
  )
}

/**
 * The panel under a Filters button (Daily Ops' Filters). Nothing applies
 * until Apply; `reset` adds Reset to the footer (Daily Ops has none: its one
 * Reset sits beside Refresh, owner 25 Nov).
 */
export const FilterPanel = forwardRef(function FilterPanel({
  anchorRef,
  id,
  title = 'Filters',
  label,
  onApply,
  applyCount = 0,
  reset = null,
  align = 'end',
  children,
  className = '',
}, ref) {
  return (
    <AnchoredPopover ref={ref} anchorRef={anchorRef} align={align} gap={8} id={id} className={cx('ui-filter-panel', className)} role="dialog" aria-modal="false" aria-label={label || title}>
      <div className="ui-filter-panel__header">
        <span className="ui-filter-panel__title-icon" aria-hidden="true"><Icon name="filter" size={16} strokeWidth={2.2} /></span>
        <h3 className="ui-filter-panel__title">{title}</h3>
      </div>
      <form className="ui-filter-panel__body" onSubmit={event => { event.preventDefault(); onApply?.() }}>
        <div className="ui-filter-panel__fields">{children}</div>
        <div className="ui-filter-panel__footer">
          {reset && <ResetFilters filters={reset} label="Reset" iconSize={14} className="ui-filter-panel__btn ui-filter-panel__btn--reset" />}
          <button type="submit" className="ui-filter-panel__btn ui-filter-panel__btn--apply">
            Apply{applyCount > 0 ? ` (${applyCount})` : ''}
          </button>
        </div>
      </form>
    </AnchoredPopover>
  )
})

/**
 * The phone's bottom sheet: the fields, then Reset and Apply. Fields that
 * apply on change still do; Apply closes the sheet (or runs `onApply`).
 */
export function FilterSheet({
  open,
  onClose,
  title = 'Filters and sort',
  filters,
  onApply,
  applyCount,
  children,
  className = '',
  labelledBy,
}) {
  const count = applyCount ?? filters?.count ?? 0
  return (
    <MobileSheet
      open={open}
      title={title}
      onClose={onClose}
      className={cx('ui-filter-sheet', className)}
      labelledBy={labelledBy}
      footer={(
        <>
          <button type="button" className="m-sheet__secondary" onClick={() => filters?.reset()} disabled={!filters?.active}>Reset</button>
          <button type="button" className="m-sheet__primary" onClick={onApply || onClose}>
            {count > 0 ? `Apply (${count})` : 'Apply'}
          </button>
        </>
      )}
    >
      {children}
    </MobileSheet>
  )
}

export { MobileSheetSection as FilterSheetSection }

/** Desktop, tablet or phone, by the shell's breakpoints. */
export function useFilterLayout() {
  const phone = useMediaQuery(PHONE_QUERY)
  const desktop = useMediaQuery(DESKTOP_QUERY)
  return phone ? 'phone' : desktop ? 'desktop' : 'tablet'
}

/**
 * A page's filter row. Desktop: search, every field, sort and Reset in one
 * row, the page's actions at its end. Tablet: the fields behind Filters,
 * opening below. Phone: Filters opens the sheet (the page's header search
 * stands in for the box); a page whose title bar has its own Filters button
 * passes `sheetOpen` and `onSheetOpenChange` and `phoneTrigger={false}`.
 *
 *   inline   'desktop' (default) or 'never': a page whose approved layout
 *            keeps its fields behind Filters at every width (Mail Alerts).
 *   extra    more controls that belong with the filters (downloads, alarm
 *            sound): behind Filters with the fields, in the sheet on a phone.
 *   count    what the Filters button counts, if not `filters.count`.
 *   sheetExtra  { title, content }: a section only the phone's sheet has
 *            (Selection Related's alarm volume).
 */
export function FilterBar({
  label = 'Filters',
  search = null,
  children,
  sort = null,
  filters = null,
  actions = null,
  extra = null,
  sheetTitle: sheetTitleProp,
  sheetOpen,
  onSheetOpenChange,
  phoneTrigger = true,
  resetTitle,
  inline = 'desktop',
  count: countOverride,
  sheetClassName = '',
  sheetExtra = null,
  className = '',
}) {
  // A page with no sort says so: the sheet holds only its filters.
  const sheetTitle = sheetTitleProp ?? (sort ? 'Filters and sort' : 'Filters')
  const layout = useFilterLayout()
  const [ownOpen, setOwnOpen] = useState(false)
  const open = sheetOpen ?? ownOpen
  const setOpen = onSheetOpenChange ?? setOwnOpen
  const close = useCallback(() => setOpen(false), [setOpen])
  const count = countOverride ?? filters?.count ?? 0
  const reset = filters && <ResetFilters filters={filters} showCount iconSize={14} className="ui-filter-bar__reset" title={resetTitle} />

  if (layout === 'phone') {
    return (
      <>
        {(phoneTrigger || actions) && (
          <div className={cx('ui-filter-bar', 'ui-filter-bar--phone', className)} role="group" aria-label={label}>
            {phoneTrigger && <FilterButton count={count} label={sheetTitle} open={open} onClick={() => setOpen(true)} aria-haspopup="dialog" aria-expanded={open} />}
            {actions && <div className="ui-filter-bar__actions">{actions}</div>}
          </div>
        )}
        <FilterSheet open={open} onClose={close} title={sheetTitle} filters={filters} applyCount={count} className={sheetClassName}>
          {children && <MobileSheetSection title="Filters"><div className="ui-filter-sheet__fields">{children}</div></MobileSheetSection>}
          {sort && <MobileSheetSection title="Sort"><div className="ui-filter-sheet__fields">{sort}</div></MobileSheetSection>}
          {extra && <MobileSheetSection><div className="ui-filter-sheet__fields">{extra}</div></MobileSheetSection>}
          {sheetExtra && <MobileSheetSection title={sheetExtra.title}>{sheetExtra.content}</MobileSheetSection>}
        </FilterSheet>
      </>
    )
  }

  const inlineFields = layout === 'desktop' && inline === 'desktop'
  return (
    <div className={cx('ui-filter-bar', `ui-filter-bar--${layout}`, className)} role="group" aria-label={label}>
      <div className="ui-filter-bar__filters">
        {search}
        {(children || extra) && (inlineFields
          ? <>{children}</>
          : <FilterDisclosure count={count} label="Filters">{children}{extra}</FilterDisclosure>)}
        {sort}
        {reset}
        {inlineFields && extra}
      </div>
      {actions && <div className="ui-filter-bar__actions">{actions}</div>}
    </div>
  )
}
