import React, { useEffect, useRef, useState } from 'react'
import { Icon } from './Icon.jsx'
import './tabs.css'

export function handleTabListKeys(event) {
  const { key, target, currentTarget } = event
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(key) || event.altKey || event.ctrlKey || event.metaKey) return
  const tabs = [...currentTarget.querySelectorAll('button[role="tab"]:not(:disabled)')]
  const index = tabs.indexOf(target)
  if (index < 0) return
  event.preventDefault()
  const last = tabs.length - 1
  const next = key === 'Home' ? 0 : key === 'End' ? last : key === 'ArrowRight' ? (index + 1) % tabs.length : (index + last) % tabs.length
  tabs[next].focus()
  tabs[next].click()
}

/**
 * The ids that tie a tab to its panel, for a page that renders the panel:
 *   <section role="tabpanel" {...tabPanelProps('data-room', tab)}>
 */
export function tabIds(prefix, id) {
  const slug = String(id).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
  return { tab: `${prefix}-tab-${slug}`, panel: `${prefix}-panel-${slug}` }
}
export function tabPanelProps(prefix, id) {
  const ids = tabIds(prefix, id)
  return { role: 'tabpanel', id: ids.panel, 'aria-labelledby': ids.tab }
}

/** Which ends of the row have tabs scrolled out of sight: '', start, end, both. */
function hiddenEnds(list) {
  if (!list || list.scrollWidth <= list.clientWidth + 1) return ''
  const start = list.scrollLeft > 1
  const end = list.scrollLeft + list.clientWidth < list.scrollWidth - 1
  return start && end ? 'both' : start ? 'start' : end ? 'end' : ''
}

/** Scrolls the row, never the page, so the current tab is in view. */
function revealCurrent(list) {
  if (!list || list.scrollWidth <= list.clientWidth) return
  const current = list.querySelector('[aria-selected="true"]')
  if (!current) return
  const start = current.offsetLeft
  const end = start + current.offsetWidth
  const inset = 16
  if (start < list.scrollLeft + inset) list.scrollLeft = Math.max(0, start - inset)
  else if (end > list.scrollLeft + list.clientWidth - inset) list.scrollLeft = Math.min(list.scrollWidth - list.clientWidth, end - list.clientWidth + inset)
}

/** What decides the tabs' widths: when it changes, the current tab may have been pushed out of view. */
function layoutKey(tabs) {
  return tabs.map(tab => `${tab.id}|${tab.label}|${tab.short || ''}|${tab.count ?? ''}`).join('~')
}

/**
 * The one tab bar of Operations (owner, 15 Dec 2026): every page's sections,
 * views and status lists, drawn after the Daily Ops counters. A quiet chip per
 * tab; the current one takes its tone's border and glow on wider screens and
 * the Daily Ops phone card (tinted, with a bar along its foot) on phones. A
 * count, where a tab has one, is the counters' bold number in that tone. The
 * row scrolls sideways when the tabs do not fit, keeping the current tab in
 * view, as the Daily Ops counters do on a phone.
 *
 * The panels are the page's to render, so a page can keep both mounted.
 *
 *   <Tabs label="Data Room sections" value={tab} onChange={setTab} tabs={[
 *     { id: 'links', label: 'Key Links', count: 4 },
 *     { id: 'pending', label: 'Pending Works', short: 'Pending' },
 *   ]} />
 *
 * Each tab:
 *   id, label    what the tab is called (kept as each page named it)
 *   short        a shorter name for phones; the label stays on wider screens
 *   count        a number shown beside the name; leave it out for no counter
 *   tone         the count's colour: blue (default), green, amber, red,
 *                purple, slate, yellow, orange (the Daily Ops status tones)
 *   icon         an Icon name or an element drawn before the name
 *   title, ariaLabel, disabled, hidden, className
 *
 * The bar:
 *   label        its accessible name
 *   idPrefix     names each tab and points it at its panel (tabIds); the
 *                page gives the panel tabPanelProps(idPrefix, id)
 *   size         'md' (a page's sections) | 'sm' (a switch inside a section)
 *   fill         tabs share the row's width when they fit
 */
export function Tabs({ label, tabs, value, onChange, idPrefix, size = 'md', fill = false, className = '', ...rest }) {
  const listRef = useRef(null)
  // Where the row last scrolled itself, and whether the user has swiped it
  // since: a row the user moved is left where they put it.
  const placed = useRef(null)
  const swiped = useRef(false)
  const [more, setMore] = useState('')
  const shown = (tabs || []).filter(tab => tab && !tab.hidden)
  const widths = layoutKey(shown)
  const reveal = () => {
    const list = listRef.current
    if (!list) return
    if (!swiped.current) {
      revealCurrent(list)
      placed.current = list.scrollLeft
    }
    setMore(hiddenEnds(list))
  }
  // A tab chosen comes into view.
  useEffect(() => {
    swiped.current = false
    reveal()
  }, [value])
  // Counts that arrive after the row is drawn widen the tabs and can push the
  // current one out of view: bring it back, unless the user has swiped.
  useEffect(() => { reveal() }, [widths])
  // The row's far edge fades while more tabs wait beyond it; a resize (fonts
  // arriving, a phone turned) keeps the current tab in view.
  useEffect(() => {
    const list = listRef.current
    if (!list) return undefined
    const onScroll = () => {
      if (placed.current === null || Math.abs(list.scrollLeft - placed.current) > 2) swiped.current = true
      setMore(hiddenEnds(list))
    }
    list.addEventListener('scroll', onScroll, { passive: true })
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(() => reveal()) : null
    if (observer) {
      observer.observe(list)
      for (const tab of list.children) observer.observe(tab)
    }
    return () => { list.removeEventListener('scroll', onScroll); observer?.disconnect() }
  }, [widths])
  const classes = ['ui-tabs', size === 'sm' ? 'ui-tabs--sm' : '', fill ? 'ui-tabs--fill' : '', className].filter(Boolean).join(' ')
  return (
    <div ref={listRef} role="tablist" aria-label={label} className={classes} data-more={more || undefined} onKeyDown={handleTabListKeys} {...rest}>
      {shown.map(tab => {
        const selected = value === tab.id
        const hasCount = tab.count !== undefined && tab.count !== null && tab.count !== ''
        // A short phone name inside the full one ("Pending" in "Pending
        // Works") would be read twice, so the full name is the tab's name;
        // otherwise both are read ("Candidates List"), so the visible word is
        // always part of what assistive technology hears.
        const shortInside = tab.short && String(tab.label).toLowerCase().includes(String(tab.short).toLowerCase())
        const ariaLabel = tab.ariaLabel || (shortInside ? `${tab.label}${hasCount ? ` ${tab.count}` : ''}` : undefined)
        const icon = typeof tab.icon === 'string'
          ? <Icon name={tab.icon} size={size === 'sm' ? 14 : 15} className="ui-tabs__icon" aria-hidden="true" />
          : tab.icon ? <span className="ui-tabs__icon" aria-hidden="true">{tab.icon}</span> : null
        return (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={idPrefix ? tabIds(idPrefix, tab.id).tab : undefined}
            aria-controls={idPrefix ? tabIds(idPrefix, tab.id).panel : tab.controls}
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            aria-label={ariaLabel}
            title={tab.title}
            disabled={tab.disabled}
            data-tab={tab.id}
            className={['ui-tabs__tab', tab.tone ? `ui-tabs__tab--${tab.tone}` : '', selected ? 'is-active' : '', tab.className].filter(Boolean).join(' ')}
            onClick={() => onChange(tab.id)}
          >
            {icon}
            {tab.short
              ? <><span className="ui-tabs__label ui-tabs__label--full">{tab.label}</span>{' '}<span className="ui-tabs__label ui-tabs__label--short">{tab.short}</span></>
              : <span className="ui-tabs__label">{tab.label}</span>}
            {hasCount && ' '}
            {hasCount && <span className={`ui-tabs__count${Number(tab.count) === 0 ? ' ui-tabs__count--zero' : ''}`}>{tab.count}</span>}
          </button>
        )
      })}
    </div>
  )
}

/** Detail an operator opens when they need it: a quiet summary line. */
export function Disclosure({ summary, open = false, className = '', children }) {
  return (
    <details className={['ui-disclosure', className].filter(Boolean).join(' ')} open={open}>
      <summary className="ui-disclosure__summary">{summary}</summary>
      <div className="ui-disclosure__body">{children}</div>
    </details>
  )
}

export default Tabs
