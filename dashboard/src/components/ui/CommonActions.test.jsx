import React from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { formatINR } from '../../utils/formatINR.js'
import { CurrencyDisplay } from './CurrencyDisplay.jsx'
import { AddAction } from './AddAction.jsx'
import { CopyAction } from './CopyAction.jsx'
import { ActionMenu } from './ActionMenu.jsx'
import { ExportActions } from './ExportActions.jsx'
import { FileActions } from './FileActions.jsx'
import { PersonIdentity } from './PersonIdentity.jsx'
import { ProofThumb, PaymentProofView } from './PaymentProofView.jsx'
import { DateRangePicker, DateField } from './DateRangePicker.jsx'
import { MobileRecordCard } from './MobileRecordCard.jsx'
import { DataTable } from './DataTable.jsx'

// Every name, amount and file here is invented.
const HERE = dirname(fileURLToPath(import.meta.url))

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('formatINR and CurrencyDisplay', () => {
  // The formatter every page wrote by hand, kept as it was.
  const old = n => `₹${(Number(n) || 0).toLocaleString('en-IN')}`
  it.each([0, 7, 1500, 123456, 1234567.5, -2500, '4200', null, undefined, 'x'])('writes %s exactly as the pages did', value => {
    expect(formatINR(value)).toBe(old(value))
  })
  it('shortens to lakhs only when asked, as the Earnings breakdown does', () => {
    expect(formatINR(99999, { compact: true })).toBe('₹99,999')
    expect(formatINR(150000, { compact: true })).toBe('₹1.5L')
    expect(formatINR(200000, { compact: true })).toBe('₹2L')
  })
  it('shows the whole figure on hover when it is shortened', () => {
    render(<CurrencyDisplay value={250000} compact tone="positive" />)
    const amount = screen.getByText('₹2.5L')
    expect(amount).toHaveAttribute('title', '₹2,50,000')
    expect(amount).toHaveClass('ui-currency', 'ui-currency--positive')
  })
})

describe('AddAction', () => {
  it('is a + button named for what it adds', () => {
    const onClick = vi.fn()
    render(<AddAction label="Add link" onClick={onClick} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add link' }))
    expect(onClick).toHaveBeenCalledOnce()
  })
  it('keeps the full name when it shows a short label', () => {
    render(<AddAction label="Add candidate" short="Add" compact />)
    const button = screen.getByRole('button', { name: 'Add candidate' })
    expect(button).toHaveTextContent('Add')
    expect(button).toHaveClass('ui-add-action--compact')
  })
})

// The page's + Add (owner, 15 Dec 2026): Candidates' purple + in the shell
// header, before Search and the bell, on every page that creates records.
describe('AddAction in the page header', () => {
  const SRC = join(HERE, '..', '..')
  const source = file => readFileSync(join(SRC, file), 'utf8').replace(/\r\n/g, '\n')
  afterEach(() => document.getElementById('page-header-actions')?.remove())

  it('goes into the header slot, reads + Add and is named for what it adds', () => {
    const slot = document.createElement('div')
    slot.id = 'page-header-actions'
    document.body.appendChild(slot)
    const onClick = vi.fn()
    render(<section className="page"><AddAction placement="header" label="Add link" onClick={onClick} /></section>)
    const button = within(slot).getByRole('button', { name: 'Add link' })
    expect(button).toHaveTextContent('Add')
    expect(button).toHaveClass('cand-btn', 'cand-btn--primary', 'cand-btn--sm', 'ui-add-action--header')
    expect(button).toHaveAttribute('title', 'Add link')
    expect(document.querySelector('.page button')).toBeNull()
    fireEvent.click(button)
    expect(onClick).toHaveBeenCalledOnce()
  })

  it('stays where it is written outside the shell', () => {
    render(<section className="page"><AddAction placement="header" label="Add offer" /></section>)
    expect(document.querySelector('.page .ui-add-action--header')).toHaveAccessibleName('Add offer')
  })

  it('sits before Search and the notification bell, each its own component', () => {
    const app = source('App.jsx')
    const slot = app.indexOf('id="page-header-actions"')
    expect(slot).toBeGreaterThan(0)
    expect(slot).toBeLessThan(app.indexOf('<SearchAction'))
    expect(app.indexOf('<SearchAction')).toBeLessThan(app.indexOf('<NotificationAction'))
    for (const other of ['SearchAction', 'NotificationAction']) {
      expect(source('components/ui/AddAction.jsx')).not.toContain(other)
      expect(source(`components/ui/${other}.jsx`)).not.toContain('AddAction')
    }
  })

  it('keeps the Candidates look: 40px, 12px corners, 14px type; a 44px + alone on phones', () => {
    const css = source('index.css')
    const mobile = source('styles/mobile.css')
    expect(css).toMatch(/\.ui-add-action--header\.cand-btn \{[^}]*min-height: 40px;[^}]*border-radius: 12px;[^}]*font-size: 14px;/)
    expect(mobile).toMatch(/\.business-header__page-actions \.ui-add-action--header > span \{ display: none; \}/)
    expect(mobile).toMatch(/\.business-header \.ui-add-action--header \{ min-width: 44px !important; \}/)
  })

  it('is every page\'s Add: no page keeps its own add button for the same form', () => {
    const pages = {
      'candidates/candidatesModule.jsx': ['Add candidate'],
      'components/DataRoomAccountsTab.jsx': ['Add credential'],
      'components/DataRoomPanel.jsx': ['Add opportunity'],
      'components/DataRoomPromptsTab.jsx': ['Add prompt'],
      'components/DataRoomLinksTab.jsx': ['Add link'],
      'components/DataRoomOffersTab.jsx': ['Add offer'],
      'attendance/TeamManagement.jsx': ['Add member'],
      'components/RecruitmentMailPanelRedesign.jsx': ['Add Gmail'],
    }
    for (const [file, labels] of Object.entries(pages)) {
      const text = source(file)
      for (const label of labels) expect(text, file).toMatch(new RegExp(`<AddAction\\s+placement="header"\\s+label="${label}"`))
      // Every AddAction on these pages is the header one.
      expect(text.match(/<AddAction\b/g)?.length, file).toBe(text.match(/<AddAction\s+placement="header"/g)?.length)
    }
    expect(source('components/RecruitmentMailPanelRedesign.jsx')).not.toContain('+ Add Gmail')
    expect(source('attendance/TeamManagement.jsx')).not.toMatch(/actions=\{<Button[^>]*>Add member/)
  })
})

describe('CopyAction', () => {
  it('copies, says Copied for a moment, then goes back', async () => {
    vi.useFakeTimers()
    const copy = vi.fn(async () => true)
    const onResult = vi.fn()
    render(<CopyAction text="synthetic-value" subject="the username" iconOnly copy={copy} onResult={onResult} copiedClassName="was-copied" />)
    const button = screen.getByRole('button', { name: 'Copy the username' })
    await act(async () => { fireEvent.click(button) })
    expect(copy).toHaveBeenCalledWith('synthetic-value')
    expect(onResult).toHaveBeenCalledWith(true)
    expect(button).toHaveAccessibleName('Copied the username')
    expect(button).toHaveClass('was-copied')
    await act(async () => { vi.advanceTimersByTime(1700) })
    expect(button).toHaveAccessibleName('Copy the username')
  })
  it('reports a failure and never says Copied', async () => {
    const onError = vi.fn()
    render(<CopyAction label="Copy all" copy={async () => { throw new Error('refused') }} onError={onError} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy all' })) })
    expect(onError).toHaveBeenCalledWith(expect.objectContaining({ message: 'refused' }))
    expect(screen.getByRole('button')).toHaveTextContent('Copy all')
  })
})

describe('ActionMenu', () => {
  const items = onSelect => [
    { key: 'csv', label: 'Download CSV', icon: 'download', onSelect },
    null,
    { key: 'compact', label: 'Compact rows', checked: true, onSelect },
  ]
  it('opens on its button, focuses the first item, runs a pick and closes', () => {
    const onSelect = vi.fn()
    render(<ActionMenu items={items(onSelect)} label="More actions" />)
    const button = screen.getByRole('button', { name: 'More actions' })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(button)
    const menu = screen.getByRole('menu', { name: 'More actions' })
    expect(within(menu).getByRole('menuitem', { name: 'Download CSV' })).toHaveFocus()
    expect(within(menu).getByRole('menuitemcheckbox', { name: 'Compact rows' })).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Download CSV' }))
    expect(onSelect).toHaveBeenCalledOnce()
    expect(screen.queryByRole('menu')).toBeNull()
  })
  it('closes on Escape with focus back on its button, and on a tap elsewhere', () => {
    render(<><ActionMenu items={items(vi.fn())} /><p>elsewhere</p></>)
    const button = screen.getByRole('button', { name: 'More actions' })
    fireEvent.click(button)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
    expect(button).toHaveFocus()
    fireEvent.click(button)
    fireEvent.mouseDown(screen.getByText('elsewhere'))
    expect(screen.queryByRole('menu')).toBeNull()
  })
  it('draws nothing with nothing to offer', () => {
    const { container } = render(<ActionMenu items={[null, false]} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('ExportActions', () => {
  it('one format is one button with the count, waiting while there is nothing', () => {
    const onExport = vi.fn()
    const { rerender } = render(<ExportActions formats={[{ format: 'csv', label: 'CSV' }]} count={12} onExport={onExport} />)
    fireEvent.click(screen.getByRole('button', { name: 'Download (12)' }))
    expect(onExport).toHaveBeenCalledWith('csv')
    rerender(<ExportActions formats={[{ format: 'csv', label: 'CSV' }]} count={0} onExport={onExport} />)
    expect(screen.getByRole('button', { name: 'Download (0)' })).toBeDisabled()
    rerender(<ExportActions formats={[{ format: 'csv', label: 'CSV' }]} count={3} busy="csv" onExport={onExport} />)
    expect(screen.getByRole('button', { name: 'Downloading…' })).toBeDisabled()
  })
  it('several formats share one Download menu, each with the count', () => {
    const onExport = vi.fn()
    render(<ExportActions formats={[{ format: 'xlsx', label: 'Excel' }, { format: 'json', label: 'JSON' }]} count={27} onExport={onExport} />)
    fireEvent.click(screen.getByRole('button', { name: /Download/ }))
    const menu = screen.getByRole('menu', { name: 'Download format' })
    expect(within(menu).getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Excel (27)', 'JSON (27)'])
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'JSON (27)' }))
    expect(onExport).toHaveBeenCalledWith('json')
  })
})

describe('FileActions, PersonIdentity and proofs', () => {
  it('names each file action for its file', () => {
    const onView = vi.fn()
    render(<FileActions subject="resume Sample.pdf" onView={onView} downloadUrl="/files/1" downloadName="Sample.pdf" openUrl="/files/1/raw" />)
    fireEvent.click(screen.getByRole('button', { name: 'View resume Sample.pdf' }))
    expect(onView).toHaveBeenCalledOnce()
    expect(screen.getByRole('link', { name: 'Download resume Sample.pdf' })).toHaveAttribute('download', 'Sample.pdf')
    expect(screen.getByRole('link', { name: 'Open original' })).toHaveAttribute('rel', 'noopener noreferrer')
  })
  it('keeps a name with its badge and contact in one box', () => {
    render(<PersonIdentity name="Sample Person" badge={<span>Selected</span>} contact={<button type="button">Call</button>} />)
    const name = screen.getByText('Sample Person')
    expect(name).toHaveAttribute('title', 'Sample Person')
    expect(name.parentElement).toHaveClass('ops-interview-identity', 'ui-person-identity')
    expect(name.parentElement).toContainElement(screen.getByRole('button', { name: 'Call' }))
  })
  it('a proof whose file is gone shows an icon and still opens the viewer', () => {
    render(<PaymentProofView src="/proofs/missing.png" subject="payment proof for Sample Person" title="Sample Person" fileName="proof.png" />)
    const thumb = screen.getByRole('button', { name: /View/ })
    fireEvent.error(thumb.querySelector('img'))
    expect(thumb.querySelector('img')).toBeNull()
    expect(thumb).toHaveAttribute('title', 'Payment proof for Sample Person could not be loaded')
    fireEvent.click(thumb)
    const viewer = screen.getByRole('dialog', { name: 'Sample Person' })
    expect(within(viewer).getByText('proof.png')).toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
  })
  it('a thumbnail with no file at all is the icon from the start', () => {
    render(<ProofThumb subject="booking screenshot" onOpen={() => {}} />)
    expect(screen.getByRole('button').querySelector('img')).toBeNull()
  })
})

describe('DateRangePicker', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-15T06:30:00Z'))
  })
  it('shows From and To on the Daily Ops calendar, empty as Any', () => {
    render(<DateRangePicker from="" to="" onChange={() => {}} label="Period" />)
    const group = screen.getByRole('group', { name: 'Period' })
    const [from, to] = within(group).getAllByRole('button')
    expect(from).toHaveTextContent(/From\s*Any/)
    expect(to).toHaveTextContent(/To\s*Any/)
    expect(from).toHaveClass('ops-datepicker__trigger')
  })
  it('a From picked after To moves To with it', () => {
    const onChange = vi.fn()
    render(<DateRangePicker from="2026-12-01" to="2026-12-05" onChange={onChange} presets={[]} />)
    fireEvent.click(screen.getAllByRole('button')[0])
    fireEvent.click(screen.getByRole('button', { name: /10 December/ }))
    expect(onChange).toHaveBeenCalledWith({ from: '2026-12-10', to: '2026-12-10' })
  })
  it('a quick period sets both ends', () => {
    const onChange = vi.fn()
    render(<DateRangePicker onChange={onChange} />)
    fireEvent.click(screen.getAllByRole('button')[1])
    fireEvent.click(screen.getByRole('button', { name: 'This Month' }))
    expect(onChange).toHaveBeenCalledWith({ from: '2026-12-01', to: '2026-12-31' })
  })
  it('a form date offers no quick periods and starts empty', () => {
    render(<DateField value="" onChange={() => {}} label="Holiday date" />)
    const trigger = screen.getByRole('button', { name: /Holiday date/ })
    expect(trigger).toHaveTextContent('Pick a date')
    fireEvent.click(trigger)
    expect(screen.queryByRole('group', { name: 'Calendar presets' })).toBeNull()
  })
})

describe('MobileRecordCard', () => {
  it('reads in three lines: the record, its details, when and where it stands', () => {
    render(
      <MobileRecordCard
        title="Sample Person"
        details={['Example Co', null, 'React', '']}
        when="15 Dec · 10:00 am"
        status={<span>Attended</span>}
        tone="success"
        label="Sample Person, attended"
      />,
    )
    const card = screen.getByRole('article', { name: 'Sample Person, attended' })
    expect(card).toHaveClass('m-record-card', 'm-record-card--success')
    const lines = card.querySelectorAll('.m-record-card__line')
    expect([...lines].map(line => line.textContent)).toEqual(['Sample Person', 'Example CoReact', '15 Dec · 10:00 amAttended'])
  })
  it('opens its record on a tap or Enter, but not from its own buttons', () => {
    const onOpen = vi.fn()
    render(<MobileRecordCard title="Sample" onOpen={onOpen} actions={<button type="button">Edit</button>} />)
    const card = screen.getByRole('button', { name: /Sample/ })
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    expect(onOpen).not.toHaveBeenCalled()
    fireEvent.keyDown(card, { key: 'Enter' })
    fireEvent.click(card)
    expect(onOpen).toHaveBeenCalledTimes(2)
  })
  it('a shared table gives its cells their places on the card', () => {
    render(<DataTable rows={[{ id: 1, name: 'Sample', status: 'Active', team: 'Ops' }]} rowKey={row => row.id} columns={[
      { key: 'name', header: 'Name', primary: true },
      { key: 'team', header: 'Team' },
      { key: 'status', header: 'Status', card: 'status' },
    ]} />)
    const table = screen.getByRole('table')
    expect(table).toHaveClass('m-record-table')
    expect(screen.getByText('Sample').closest('td')).toHaveAttribute('data-card', 'title')
    expect(screen.getByText('Active').closest('td')).toHaveAttribute('data-card', 'status')
    expect(screen.getByText('Ops').closest('td')).not.toHaveAttribute('data-card')
  })
  it('lays a record table out as cards on phones only, after the pages\' own rules', () => {
    const css = readFileSync(join(HERE, 'commonActions.css'), 'utf8').replace(/\r\n/g, '\n')
    const phone = css.slice(css.indexOf('@media (max-width: 767px) {\n  .m-record-table'))
    expect(phone).toMatch(/\.m-record-table\.m-record-table\.m-record-table tbody > tr \{\n\s*display: flex !important;/)
    expect(phone).toMatch(/td\[data-card="title"\] \{ order: 1;/)
    expect(phone).toMatch(/td\[data-card="actions"\] \{ order: 9;/)
    // Nothing outside the phone block turns a table into cards.
    const wide = css.slice(0, css.indexOf('@media (max-width: 767px) {\n  .m-record-table')).replace(/\/\*[\s\S]*?\*\//g, '')
    const tableRules = wide.split('}').filter(rule => rule.split('{')[0].includes('.m-record-table'))
    expect(tableRules.length).toBeGreaterThan(0)
    for (const rule of tableRules) expect(rule).not.toMatch(/display:/)
  })
})
