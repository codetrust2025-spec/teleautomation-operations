import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { DataTable } from './DataTable.jsx'
import { OperatorPreferenceScope } from '../../hooks/useOperatorPreference.js'

const baseColumns = [{ key: 'name', header: 'Name', primary: true }, { key: 'status', header: 'Status' }]
const adminColumns = [...baseColumns, { key: 'reference', header: 'Reference' }]
const rows = [{ name: 'Example', status: 'Active', reference: 'Fixture only' }]
const scope = (account, columns = adminColumns) => (
  <OperatorPreferenceScope.Provider value={account}>
    <DataTable tableId="audit" columns={columns} rows={rows} />
  </OperatorPreferenceScope.Provider>
)
const headings = () => screen.getAllByRole('columnheader').map(node => node.textContent)

afterEach(() => { cleanup(); localStorage.clear() })

describe('shared table columns', () => {
  it('keeps the identity visible and restores sizing, order, and visibility for the same operator', () => {
    const result = render(scope('admin:one'))
    fireEvent.click(screen.getByText('Columns'))
    expect(screen.getByRole('checkbox', { name: 'Name' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Move Status earlier' }))
    const width = screen.getByRole('spinbutton', { name: 'Width of Status in pixels' })
    fireEvent.change(width, { target: { value: '180' } })
    fireEvent.blur(width)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Reference' }))
    expect(headings()).toEqual(['Status', 'Name'])
    expect(screen.queryByText('Fixture only')).toBeNull()
    result.unmount()

    render(scope('admin:one'))
    expect(headings()).toEqual(['Status', 'Name'])
    expect(screen.getByRole('columnheader', { name: 'Status' }).style.getPropertyValue('--table-column-width')).toBe('180px')
    fireEvent.click(screen.getByText('Columns'))
    fireEvent.click(screen.getByRole('button', { name: 'Reset columns' }))
    expect(headings()).toEqual(['Name', 'Status', 'Reference'])
  })

  it('keeps preferences separate across account switches and rejects stale role-only columns', () => {
    const result = render(scope('admin:one'))
    fireEvent.click(screen.getByText('Columns'))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Status' }))
    expect(headings()).toEqual(['Name', 'Reference'])
    result.rerender(scope('handler:two', baseColumns))
    expect(headings()).toEqual(['Name', 'Status'])
    expect(screen.queryByText('Fixture only')).toBeNull()
    result.rerender(scope('admin:one'))
    expect(headings()).toEqual(['Name', 'Reference'])
  })
})
