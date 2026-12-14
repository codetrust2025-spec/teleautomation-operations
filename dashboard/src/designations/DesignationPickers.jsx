import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { aliasKey, designationOptions, skillOptions, stacksFor } from './designationsApi.js'
import './designations.css'

/**
 * A dropdown that can be searched: a button showing the choice, opening a
 * search box over the list. Used for every Technical Designation, stack and
 * skill choice, so each page offers the same names from the master
 * (features/designation_taxonomy.json).
 *
 * options: [{ value, label, group? }]. `allValue`/`allLabel` add a first
 * "everything" choice for filters.
 *
 * The list is portaled to <body> and placed under (or above) its button, as
 * DarkSelect's is, so a dialog's scrolling body never clips it. It follows the
 * button on scroll and resize rather than closing: on a phone, focusing the
 * search box opens the keyboard, which resizes the viewport.
 */
export function SearchSelect({
  options,
  value,
  onChange,
  ariaLabel,
  placeholder = '— Select —',
  disabled = false,
  allValue,
  allLabel,
  className = '',
  invalid = false,
  onOpen,
  loading = false,
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const root = useRef(null)
  const panel = useRef(null)
  const button = useRef(null)
  const search = useRef(null)
  const listId = useId()
  const [place, setPlace] = useState(null)

  const all = useMemo(
    () => (allLabel ? [{ value: allValue ?? 'all', label: allLabel }, ...options] : options),
    [options, allLabel, allValue],
  )
  const shown = useMemo(() => {
    const words = aliasKey(query).split(' ').filter(Boolean)
    if (!words.length) return all
    return all.filter((o) => {
      const text = aliasKey(`${o.label} ${o.group || ''}`)
      return words.every((w) => text.includes(w))
    })
  }, [all, query])
  const chosen = all.find((o) => o.value === value)

  useEffect(() => {
    if (!open) return undefined
    const close = (event) => {
      if (root.current?.contains(event.target) || panel.current?.contains(event.target)) return
      setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('touchstart', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('touchstart', close)
    }
  }, [open])
  useLayoutEffect(() => {
    if (!open) return undefined
    const measure = () => {
      const rect = root.current?.getBoundingClientRect()
      if (!rect) return
      const viewport = window.visualViewport?.height || window.innerHeight
      const below = viewport - rect.bottom
      const up = below < 240 && rect.top > below
      const width = Math.min(Math.max(rect.width, 260), window.innerWidth - 16)
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))
      setPlace({
        left,
        width,
        top: up ? undefined : rect.bottom + 4,
        bottom: up ? window.innerHeight - rect.top + 4 : undefined,
        maxHeight: Math.max(160, Math.min(340, (up ? rect.top : below) - 12)),
      })
    }
    measure()
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', measure, true)
    window.visualViewport?.addEventListener('resize', measure)
    return () => {
      window.removeEventListener('resize', measure)
      window.removeEventListener('scroll', measure, true)
      window.visualViewport?.removeEventListener('resize', measure)
    }
  }, [open])
  useEffect(() => {
    if (open) onOpen?.()
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (open) {
      setQuery('')
      setActive(Math.max(0, all.findIndex((o) => o.value === value)))
    }
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps
  // The list is hidden until it has been placed, and a hidden box cannot take
  // focus: focus the search once it is on screen, so Escape reaches the list.
  const placed = Boolean(place)
  useEffect(() => {
    if (open && placed) search.current?.focus()
  }, [open, placed])

  const pick = (option) => {
    setOpen(false)
    button.current?.focus()
    if (option && option.value !== value) onChange(option.value)
  }
  const onKey = (event) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActive((i) => Math.min(shown.length - 1, i + 1))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActive((i) => Math.max(0, i - 1))
    } else if (event.key === 'Enter') {
      event.preventDefault()
      pick(shown[active])
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      setOpen(false)
      button.current?.focus()
    } else if (event.key === 'Tab') {
      // The list lives outside the dialog: Tab goes on from the button.
      setOpen(false)
      button.current?.focus()
    }
  }

  let lastGroup = null
  return (
    <div className={`desig-select${open ? ' desig-select--open' : ''} ${className}`} ref={root}>
      <button
        ref={button}
        type="button"
        className={`cand-input desig-select__button${invalid ? ' cand-input--warn' : ''}`}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown' && !open) {
            event.preventDefault()
            setOpen(true)
          } else if (event.key === 'Escape' && open) {
            // Escape closes the list, never the dialog around it.
            event.preventDefault()
            event.stopPropagation()
            setOpen(false)
          }
        }}
      >
        <span className={chosen ? 'desig-select__value' : 'desig-select__placeholder'}>
          {chosen ? chosen.label : placeholder}
        </span>
        <span className="desig-select__caret" aria-hidden="true">▾</span>
      </button>
      {open && createPortal(
        <div
          className="desig-select__panel"
          ref={panel}
          style={place ? { left: place.left, width: place.width, top: place.top, bottom: place.bottom, maxHeight: place.maxHeight } : { visibility: 'hidden' }}
        >
          <input
            ref={search}
            className="cand-input desig-select__search"
            type="search"
            role="combobox"
            aria-label={`Search ${ariaLabel || 'options'}`}
            aria-controls={listId}
            aria-expanded="true"
            aria-activedescendant={shown[active] ? `${listId}-${active}` : undefined}
            placeholder="Type to search"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={onKey}
          />
          <ul className="desig-select__list" role="listbox" id={listId} aria-label={ariaLabel}>
            {shown.length === 0 && <li className="desig-select__empty">{loading ? 'Loading…' : 'No match'}</li>}
            {shown.map((option, index) => {
              const heading = option.group && option.group !== lastGroup ? option.group : null
              lastGroup = option.group || lastGroup
              return (
                <React.Fragment key={option.value}>
                  {heading && <li className="desig-select__group" role="presentation">{heading}</li>}
                  <li
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={option.value === value}
                    className={`desig-select__option${index === active ? ' desig-select__option--active' : ''}`}
                    onMouseEnter={() => setActive(index)}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => pick(option)}
                  >
                    {option.label}
                  </li>
                </React.Fragment>
              )
            })}
          </ul>
        </div>,
        document.body,
      )}
    </div>
  )
}

/**
 * The Technical Designation dropdown: the master's precise roles. `heldLabel`
 * names the value already held while the master is still being read.
 */
export function DesignationSelect({ taxonomy, value, onChange, withUnclassified = false, heldLabel = '', ...rest }) {
  const options = useMemo(() => {
    const list = designationOptions(taxonomy, { keep: value, withUnclassified })
    if (value && !list.some((o) => o.value === value)) list.push({ value, label: heldLabel || value })
    return list
  }, [taxonomy, value, withUnclassified, heldLabel])
  return (
    <SearchSelect
      ariaLabel="Technical Designation"
      placeholder="Choose a designation"
      options={options}
      value={value}
      onChange={onChange}
      loading={!taxonomy}
      {...rest}
    />
  )
}

/** The technology stacks the chosen designation offers (and the one held). */
export function StackSelect({ taxonomy, designationId, value, onChange, heldLabel = '', ...rest }) {
  const options = useMemo(() => {
    const offered = stacksFor(taxonomy, designationId)
    if (value && !offered.some((o) => o.value === value)) {
      const held = (taxonomy?.stacks || []).find((s) => s.id === value)
      offered.push({ value, label: held?.label || heldLabel || value })
    }
    return offered
  }, [taxonomy, designationId, value, heldLabel])
  return (
    <SearchSelect
      ariaLabel="Technology stack"
      placeholder={designationId ? 'Choose a stack' : 'Choose a designation first'}
      options={options}
      value={value}
      onChange={onChange}
      loading={!taxonomy}
      {...rest}
      disabled={!designationId || rest.disabled}
    />
  )
}

/**
 * Secondary skills: chosen one by one from the master's skills, or typed when
 * the master does not name one. Nothing is added unless someone adds it.
 */
export function SkillsPicker({ taxonomy, value, onChange, onFocus, disabled = false }) {
  const skills = value || []
  const [typed, setTyped] = useState('')
  const listId = useId()
  const options = useMemo(() => skillOptions(taxonomy), [taxonomy])
  const add = (raw) => {
    const text = String(raw || '').trim().slice(0, 60)
    if (!text) return
    const match = options.find((o) => aliasKey(o.label) === aliasKey(text))
    const label = match ? match.label : text
    if (!skills.some((s) => aliasKey(s) === aliasKey(label))) onChange([...skills, label])
    setTyped('')
  }
  return (
    <div className="desig-skills">
      {skills.length > 0 && (
        <ul className="desig-skills__chips" aria-label="Secondary skills chosen">
          {skills.map((skill) => (
            <li key={skill} className="desig-skills__chip">
              <span>{skill}</span>
              {!disabled && (
                <button type="button" aria-label={`Remove ${skill}`} onClick={() => onChange(skills.filter((s) => s !== skill))}>×</button>
              )}
            </li>
          ))}
        </ul>
      )}
      {!disabled && (
        <div className="desig-skills__add">
          <input
            className="cand-input"
            list={listId}
            aria-label="Add a secondary skill"
            placeholder="Add a skill"
            onFocus={onFocus}
            value={typed}
            onChange={(event) => {
              const next = event.target.value
              // A choice from the list adds at once; typing waits for Enter or Add.
              if (options.some((o) => o.label === next)) add(next)
              else setTyped(next)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                add(typed)
              }
            }}
          />
          <datalist id={listId}>
            {options.filter((o) => !skills.includes(o.label)).map((o) => <option key={o.value} value={o.label} />)}
          </datalist>
          <button type="button" className="cand-btn cand-btn--ghost cand-btn--xs" onClick={() => add(typed)} disabled={!typed.trim()}>
            Add
          </button>
        </div>
      )}
    </div>
  )
}
