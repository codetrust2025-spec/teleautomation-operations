/**
 * The shared filter controls (owner, 16 Dec 2026): one Filters button with
 * its count, one phone sheet with Reset and Apply, one row that is inline on
 * a desktop and behind Filters on a tablet, and one dropdown, sort and search
 * -- drawn the Daily Ops way on every page.
 */
import React, { useState } from 'react'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { FilterBar, FilterButton, FilterSearch, FilterSelect, SortSelect, filterButtonName } from './Filters.jsx'
import { useFilterReset } from './ResetFilters.jsx'

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', '..')

function setWidth(width) {
  vi.stubGlobal('matchMedia', (query) => {
    const max = /max-width:\s*(\d+)px/.exec(query)
    const min = /min-width:\s*(\d+)px/.exec(query)
    const matches = (!max || width <= Number(max[1])) && (!min || width >= Number(min[1]))
    return { matches, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const STATUS = [{ value: '', label: 'All statuses' }, { value: 'open', label: 'Open' }, { value: 'closed', label: 'Closed' }]
const SORT = [{ value: 'newest', label: 'Newest first' }, { value: 'oldest', label: 'Oldest first' }]

function Page({ onSort = () => {} }) {
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [sort, setSort] = useState('newest')
  const filters = useFilterReset([
    { value: search, initial: '', set: setSearch },
    { value: status, initial: '', set: setStatus },
  ])
  return (
    <FilterBar
      label="Test filters"
      filters={filters}
      search={<FilterSearch label="Search things" value={search} onChange={setSearch} />}
      sort={<SortSelect label="Sort" value={sort} options={SORT} onChange={value => { setSort(value); onSort(value) }} />}
      actions={<button type="button">Refresh</button>}
    >
      <FilterSelect icon="list" label="Status filter" value={status} options={STATUS} onChange={setStatus} />
    </FilterBar>
  )
}

describe('the Filters button', () => {
  it('names the filters in use and shows their count the Daily Ops way', () => {
    render(<FilterButton count={2} />)
    const button = screen.getByRole('button', { name: 'Filters, 2 in use' })
    expect(button.className).toContain('ui-filter-button--active')
    expect(button.querySelector('.ui-filter-button__badge').textContent).toBe('(2)')
    expect(button.querySelector('.ui-filter-button__icon svg')).not.toBeNull()
    expect(filterButtonName('Filters and sort', 0)).toBe('Filters and sort')
  })

  it('is a 44px icon with the bare count on a phone title bar', () => {
    render(<FilterButton iconOnly label="Filters and sort" count={3} />)
    const button = screen.getByRole('button', { name: 'Filters and sort, 3 in use' })
    expect(button.className).toContain('ui-filter-button--icon')
    expect(button.querySelector('.ui-filter-button__badge').textContent).toBe('3')
    expect(button.querySelector('.ui-filter-button__label')).toBeNull()
  })
})

describe('the filter row', () => {
  it('on a desktop puts search, every field, sort and Reset in one row, the actions at its end', () => {
    setWidth(1440)
    render(<Page />)
    const row = screen.getByRole('group', { name: 'Test filters' })
    expect(row.className).toContain('ui-filter-bar--desktop')
    expect(row.querySelector('details')).toBeNull()
    const order = [...row.querySelectorAll('.ui-filter-bar__filters > *')].map(el => el.className.split(' ')[0])
    expect(order).toEqual(['ui-filter-search', 'ui-filter-select', 'ui-filter-select', 'ui-reset-filters'])
    expect(within(row.querySelector('.ui-filter-bar__actions')).getByRole('button', { name: 'Refresh' })).toBeTruthy()
  })

  it('on a tablet keeps the fields behind Filters, with its count; Reset and sort stay in the row', () => {
    setWidth(900)
    render(<Page />)
    const row = screen.getByRole('group', { name: 'Test filters' })
    expect(row.className).toContain('ui-filter-bar--tablet')
    const details = row.querySelector('details.ui-filter-disclosure')
    expect(details).not.toBeNull()
    expect(within(details).getByLabelText('Status filter')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Status filter'), { target: { value: 'open' } })
    expect(row.querySelector('summary')).toHaveAccessibleName('Filters, 1 in use')
    expect(screen.getByLabelText('Status filter').closest('.ui-filter-select').className).toContain('ui-filter-select--active')
    expect(screen.getByRole('button', { name: /^Reset Filters/ })).toBeEnabled()
  })

  it('on a phone opens one sheet with the fields, the sort, Reset and Apply', () => {
    setWidth(390)
    const onSort = vi.fn()
    render(<Page onSort={onSort} />)
    expect(screen.queryByLabelText('Search things')).toBeNull() // the header's search stands in
    fireEvent.click(screen.getByRole('button', { name: 'Filters and sort' }))
    const sheet = screen.getByRole('dialog', { name: 'Filters and sort' })
    fireEvent.change(within(sheet).getByLabelText('Status filter'), { target: { value: 'closed' } })
    fireEvent.change(within(sheet).getByLabelText('Sort'), { target: { value: 'oldest' } })
    expect(onSort).toHaveBeenCalledWith('oldest')
    expect(within(sheet).getByRole('button', { name: 'Apply (1)' })).toBeTruthy()
    fireEvent.click(within(sheet).getByRole('button', { name: 'Reset' }))
    expect(within(sheet).getByLabelText('Status filter')).toHaveValue('')
    expect(within(sheet).getByRole('button', { name: 'Reset' })).toBeDisabled()
    // Reset leaves the sort: it is a view preference, not a filter.
    expect(within(sheet).getByLabelText('Sort')).toHaveValue('oldest')
    fireEvent.click(within(sheet).getByRole('button', { name: 'Apply' }))
    expect(screen.queryByRole('dialog', { name: 'Filters and sort' })).toBeNull()
  })
})

describe('one implementation', () => {
  const files = []
  const walk = (dir) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name)
      if (statSync(path).isDirectory()) walk(path)
      else if (/\.(jsx|css)$/.test(name) && !/\.test\./.test(name)) files.push(path)
    }
  }
  walk(SRC)
  const read = (path) => readFileSync(path, 'utf8')

  it('keeps the old per-page filter buttons, dropdowns and sorts out of the code', () => {
    const retired = /ops-filter-trigger|ops-filter-panel__btn|cand-bar__count|cand-filter-pop__head|mcp-select|mcp-more|ba-select|ba-control--select|mail-alerts__sort|mail-alerts__filter|dr-search-icon/
    const offenders = files.filter(path => retired.test(read(path))).map(path => path.slice(SRC.length + 1))
    expect(offenders).toEqual([])
  })

  it('leaves the Filters button, panel, sheet footer and dropdown looks to filters.css', () => {
    const own = files.filter(path => !path.endsWith(join('ui', 'filters.css')) && path.endsWith('.css'))
    for (const path of own) {
      // A page may place a shared control; it may not give it a new face.
      expect(read(path), path).not.toMatch(/\.ui-filter-button(--active)?\s*\{[^}]*background:/)
      expect(read(path), path).not.toMatch(/\.ui-filter-panel\s*\{[^}]*background:/)
    }
  })
})
