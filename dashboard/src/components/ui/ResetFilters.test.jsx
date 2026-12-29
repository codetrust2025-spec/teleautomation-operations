/**
 * Reset Filters, the one shared reset (6 Dec 2026): the hook says whether a
 * page is filtered and puts every filter back; the button is off while nothing
 * is filtered. Pages list their own filters; these tests pin the rules every
 * page then shares.
 */
import React, { useState } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ResetFilters, sameFilterValue, useFilterReset } from './ResetFilters.jsx'

afterEach(cleanup)

describe('sameFilterValue', () => {
  it('treats a blank or space-only search as no search', () => {
    expect(sameFilterValue('   ', '')).toBe(true)
    expect(sameFilterValue(' asha ', 'asha')).toBe(true)
    expect(sameFilterValue('asha', '')).toBe(false)
  })
  it('compares lists and sets by their entries, in any order', () => {
    expect(sameFilterValue(['L2', 'HR'], ['HR', 'L2'])).toBe(true)
    expect(sameFilterValue(new Set(['a']), ['a'])).toBe(true)
    expect(sameFilterValue(['a'], ['a', 'b'])).toBe(false)
    expect(sameFilterValue([], [])).toBe(true)
  })
  it('compares filter objects key by key', () => {
    expect(sameFilterValue({ a: '', b: [] }, { b: [], a: '' })).toBe(true)
    expect(sameFilterValue({ a: 'x' }, { a: '' })).toBe(false)
    expect(sameFilterValue({ a: '' }, { a: '', b: '' })).toBe(false)
  })
})

function Page({ onReset, onRender }) {
  const [search, setSearch] = useState('')
  const [company, setCompany] = useState('all')
  const [levels, setLevels] = useState([])
  const [page, setPage] = useState(0)
  const [view, setView] = useState('cards')
  const filters = useFilterReset([
    { value: search, initial: '', set: setSearch },
    { value: company, initial: 'all', set: setCompany },
    { value: levels, initial: [], set: setLevels },
    { value: page, initial: 0, set: setPage, pagination: true },
  ], { onReset })
  onRender?.({ search, company, levels, page, view })
  return (
    <div>
      <input aria-label="Search" value={search} onChange={e => setSearch(e.target.value)} />
      <select aria-label="Company" value={company} onChange={e => setCompany(e.target.value)}>
        <option value="all">All</option><option value="acme">Acme</option>
      </select>
      <button type="button" onClick={() => setLevels(['L1', 'L2'])}>Two levels</button>
      <button type="button" onClick={() => setPage(3)}>Page 4</button>
      <button type="button" onClick={() => setView('table')}>Table view</button>
      <ResetFilters filters={filters} showCount />
    </div>
  )
}

describe('the shared Reset Filters', () => {
  const reset = () => screen.getByRole('button', { name: /^Reset Filters/ })

  it('is off until a filter is set; a blank search, a later page or a view change set nothing', () => {
    render(<Page />)
    expect(reset()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: '   ' } })
    fireEvent.click(screen.getByText('Page 4'))
    fireEvent.click(screen.getByText('Table view'))
    expect(reset()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'asha' } })
    expect(reset()).toBeEnabled()
    expect(reset()).toHaveAccessibleName('Reset Filters (1 set)')
  })

  it('puts every filter back and returns to page one, and leaves the view as it is', () => {
    const onReset = vi.fn()
    let state
    render(<Page onReset={onReset} onRender={s => { state = s }} />)
    fireEvent.click(screen.getByText('Table view'))
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'asha' } })
    fireEvent.change(screen.getByLabelText('Company'), { target: { value: 'acme' } })
    fireEvent.click(screen.getByText('Two levels'))
    fireEvent.click(screen.getByText('Page 4'))
    expect(reset()).toHaveAccessibleName('Reset Filters (3 set)')
    fireEvent.click(reset())
    expect(state).toEqual({ search: '', company: 'all', levels: [], page: 0, view: 'table' })
    expect(onReset).toHaveBeenCalledTimes(1)
    expect(reset()).toBeDisabled()
    expect(reset()).toHaveAccessibleName('Reset Filters')
  })

  it('looks the same everywhere: one class, the reset icon and the words Reset Filters', () => {
    render(<Page />)
    expect(reset()).toHaveClass('ui-reset-filters')
    expect(reset().querySelector('svg.ta-icon--reset')).not.toBeNull()
    expect(reset().querySelector('.ui-reset-filters__label').textContent).toBe('Reset Filters')
  })
})
