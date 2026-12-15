/**
 * SearchAction: Daily Ops' header search as one reusable component. It
 * searches whatever the page on screen offers (useMobilePage), opens to a
 * focused field, closes with Back or Escape keeping the search, and clears
 * with the clear button or Cancel -- the behaviour MobileShell.test.jsx checks
 * through the real shell on Daily Ops and Mail Alerts.
 */
import React, { useState } from 'react'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { SearchAction } from './SearchAction.jsx'
import { MobilePageProvider, useMobilePage } from '../mobile/MobilePage.jsx'

afterEach(cleanup)

/** A page that offers its search to the shell, and shows what it holds. */
function Page({ label = 'Search people', placeholder = 'Search name' }) {
  const [value, setValue] = useState('')
  useMobilePage({ search: { value, onChange: setValue, placeholder, label } })
  return <output aria-label={`${label} holds`}>{value}</output>
}

/** A page with nothing to search: it offers none. */
function Plain() {
  useMobilePage({})
  return <p>Nothing to search</p>
}

function Shell({ page }) {
  return (
    <MobilePageProvider>
      <header><SearchAction /></header>
      <main>{page}</main>
    </MobilePageProvider>
  )
}

describe('SearchAction', () => {
  it('searches the page on screen through its own search: open, type, Back keeps it, Cancel clears it', () => {
    render(<Shell page={<Page />} />)
    const toggle = screen.getByRole('button', { name: 'Search people' })
    expect(toggle).toHaveClass('m-header-icon', 'm-header-search-toggle')
    expect(toggle.querySelector('.m-header-icon__dot')).toBeNull()

    act(() => { fireEvent.click(toggle) })
    const field = screen.getByRole('searchbox', { name: 'Search people' })
    expect(field).toHaveFocus()
    expect(field).toHaveAttribute('placeholder', 'Search name')
    expect(field).toHaveAttribute('enterkeyhint', 'search')
    expect(field.closest('form')).toHaveAttribute('role', 'search')
    act(() => { fireEvent.change(field, { target: { value: 'Asha' } }) })
    expect(screen.getByLabelText('Search people holds')).toHaveTextContent('Asha')

    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Close search' })) })
    const lit = screen.getByRole('button', { name: 'Search people (searching "Asha")' })
    expect(lit).toHaveClass('m-header-icon--active')
    expect(lit.querySelector('.m-header-icon__dot')).not.toBeNull()
    expect(screen.getByLabelText('Search people holds')).toHaveTextContent('Asha')

    act(() => { fireEvent.click(lit) })
    expect(screen.getByRole('searchbox', { name: 'Search people' })).toHaveValue('Asha')
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Cancel' })) })
    expect(screen.getByLabelText('Search people holds')).toBeEmptyDOMElement()
    expect(screen.getByRole('button', { name: 'Search people' })).toBeInTheDocument()
    expect(screen.queryByRole('searchbox')).toBeNull()
  })

  it('closes on Escape and keeps the search', () => {
    render(<Shell page={<Page />} />)
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Search people' })) })
    act(() => { fireEvent.change(screen.getByRole('searchbox', { name: 'Search people' }), { target: { value: 'Ravi' } }) })
    act(() => { fireEvent.keyDown(document, { key: 'Escape' }) })
    expect(screen.queryByRole('searchbox')).toBeNull()
    expect(screen.getByRole('button', { name: 'Search people (searching "Ravi")' })).toBeInTheDocument()
  })

  it('clears with the clear button, keeping the bar open and the field focused', () => {
    render(<Shell page={<Page />} />)
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Search people' })) })
    const field = screen.getByRole('searchbox', { name: 'Search people' })
    expect(screen.queryByRole('button', { name: 'Clear search' })).toBeNull()
    act(() => { fireEvent.change(field, { target: { value: 'Ravi' } }) })
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Clear search' })) })
    expect(field).toHaveValue('')
    expect(field).toHaveFocus()
    expect(screen.getByLabelText('Search people holds')).toBeEmptyDOMElement()
  })

  it('draws nothing on a page with nothing to search', () => {
    render(<Shell page={<Plain />} />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByRole('searchbox')).toBeNull()
  })

  it('follows the page on screen, and an open bar goes with a page that has nothing to search', () => {
    const { rerender } = render(<Shell page={<Page key="people" />} />)
    rerender(<Shell page={<Page key="accounts" label="Search accounts" />} />)
    expect(screen.queryByRole('button', { name: 'Search people' })).toBeNull()
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Search accounts' })) })
    expect(screen.getByRole('searchbox', { name: 'Search accounts' })).toHaveFocus()
    rerender(<Shell page={<Plain />} />)
    expect(screen.queryByRole('searchbox')).toBeNull()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('takes a search handed to it directly, and an open state kept by its owner', () => {
    function Owner() {
      const [value, setValue] = useState('')
      const [open, setOpen] = useState(false)
      return (
        <>
          <SearchAction search={{ value, onChange: setValue, placeholder: 'Search', label: 'Search rows' }} open={open} onOpenChange={setOpen} />
          <output aria-label="open">{String(open)}</output>
        </>
      )
    }
    render(<Owner />)
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Search rows' })) })
    expect(screen.getByLabelText('open')).toHaveTextContent('true')
    act(() => { fireEvent.click(screen.getByRole('button', { name: 'Close search' })) })
    expect(screen.getByLabelText('open')).toHaveTextContent('false')
  })
})

describe('a page and the parts inside it', () => {
  /** Data Room: the panel offers a search on one tab, the other tabs their own. */
  function Panel({ tab }) {
    const [value, setValue] = useState('')
    useMobilePage({ search: tab === 'own' ? { value, onChange: setValue, label: 'Search opportunities' } : null })
    return tab === 'child' ? <Page label="Search credentials" /> : null
  }

  it('a part with nothing to search does not take away the search of the tab inside it', () => {
    const { rerender } = render(<Shell page={<Panel tab="child" />} />)
    expect(screen.getByRole('button', { name: 'Search credentials' })).toBeInTheDocument()
    rerender(<Shell page={<Panel tab="own" />} />)
    expect(screen.getByRole('button', { name: 'Search opportunities' })).toBeInTheDocument()
    rerender(<Shell page={<Panel tab="child" />} />)
    expect(screen.getByRole('button', { name: 'Search credentials' })).toBeInTheDocument()
    rerender(<Shell page={<Panel tab="none" />} />)
    expect(screen.queryByRole('button')).toBeNull()
  })
})

describe('its look is Daily Ops\' header search', () => {
  const css = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'styles', 'mobile.css'), 'utf8')
  it('uses the phone header\'s own rules, so icon size, place and spacing are the same', () => {
    for (const selector of ['.m-header-icon {', '.m-header-icon__dot {', '.m-search-bar {', '.m-search-bar__field {', '.m-search-bar__clear {', '.m-search-bar__cancel {']) {
      expect(css).toContain(selector)
    }
  })
})
