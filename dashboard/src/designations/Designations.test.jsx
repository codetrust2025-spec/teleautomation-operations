/**
 * Designations in the dashboard: one taxonomy, read the server's way, and a
 * verification workflow that confirms nothing by itself.
 *
 * Synthetic names and ids only (the repository is public).
 */
import React from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import { aliasKey, designationOptionsFromRows, fromTechnology, resetTaxonomyCache } from './designationsApi.js'
import { ClassificationBadge } from './ClassificationBadge.jsx'
import { DesignationReviewPanel } from './DesignationReviewPanel.jsx'
import { CandidateDesignationField } from './CandidateDesignationField.jsx'
import { buildRosterCsv } from '../candidates/candidatesRosterUtils.js'
import { buildReport } from '../bookingsAnalytics/analyticsData.js'
import { DailyOpsFilterMenu } from '../dailyOps/DailyOpsFilterMenu.jsx'

const HERE = dirname(fileURLToPath(import.meta.url))
// The served taxonomy is this file without its comments; the test reads the
// file itself so the browser and server readings are checked against one source.
const TAXONOMY = JSON.parse(readFileSync(resolve(HERE, '../../../features/designation_taxonomy.json'), 'utf8'))

const row = (over = {}) => ({
  id: 'c-1',
  name: 'Asha Example',
  technology: 'React JS',
  designation_id: 'react_js_developer',
  designation: 'React.js Developer',
  designation_specific: true,
  technology_stack_id: 'react',
  technology_stack: 'React.js',
  secondary_skills: [],
  classification_status: 'provisional',
  classification_status_label: 'Provisional',
  resumes: [{ id: 'r-1', original_name: 'resume.pdf', uploaded_at: '2026-11-01' }],
  duplicates: [],
  ...over,
})

function mockFetch(routes) {
  const calls = []
  global.fetch = vi.fn(async (url, init = {}) => {
    const path = String(url).replace(/^https?:\/\/[^/]+/, '')
    calls.push({ path, method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : undefined })
    const handler = Object.entries(routes).find(([prefix]) => path.startsWith(prefix))
    const result = handler ? handler[1]({ path, init }) : { status: 'error', message: 'unexpected' }
    const code = result?.__status || 200
    return {
      ok: code < 400,
      status: code,
      headers: { get: () => 'application/json' },
      json: async () => result,
    }
  })
  return calls
}

beforeEach(() => resetTaxonomyCache())
afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('the taxonomy, read in the browser exactly as on the server', () => {
  // The same table as tests/test_designation_taxonomy.py.
  it.each([
    ['React JS', 'react_js_developer', 'react'],
    ['react-js', 'react_js_developer', 'react'],
    ['Java Full Stack', 'java_full_stack_developer', 'java_full_stack'],
    ['AzureDataFactory', 'azure_data_engineer', 'azure_data_factory'],
    ['Selenium WebDriver', 'selenium_automation_test_engineer', 'selenium'],
    ['Salesforce', 'salesforce_professional', 'salesforce'],
    ['Azure', null, 'azure'],
    ['Java', null, 'java'],
    ['GoogleCloudPlatform(GCP)', null, 'gcp'],
    ['Custom Software Engineer', null, null],
    ['', null, null],
  ])('%s', (value, designation, stack) => {
    expect(fromTechnology(TAXONOMY, value)).toEqual({ designation_id: designation, stack_id: stack })
  })

  it('compares spellings the server way', () => {
    expect(aliasKey(' React.JS ')).toBe('react js')
    expect(aliasKey('react_js')).toBe('react js')
  })

  it('builds filter options from what the rows hold, most common first', () => {
    const options = designationOptionsFromRows([
      row(), row({ id: 'c-2' }), row({ id: 'c-3', designation_id: 'unclassified', designation: 'Unclassified (verification required)' }),
    ])
    expect(options.map((o) => [o.value, o.count])).toEqual([['react_js_developer', 2], ['unclassified', 1]])
  })
})

describe('the badge', () => {
  it('says how sure the designation is', () => {
    render(<ClassificationBadge row={row()} />)
    expect(screen.getByText('React.js Developer')).toBeInTheDocument()
    expect(screen.getByText('Provisional')).toBeInTheDocument()
  })

  it('marks a target role as one', () => {
    render(<ClassificationBadge row={row({ designation_id: 'sap_abap_developer', designation: 'SAP ABAP Developer',
      designation_basis: 'target' })} />)
    expect(screen.getByText('SAP ABAP Developer')).toBeInTheDocument()
    expect(screen.getByText('Target role')).toBeInTheDocument()
    expect(screen.getByText('Provisional')).toBeInTheDocument()
  })

  it('shows no target marker for an experience designation', () => {
    render(<ClassificationBadge row={row()} />)
    expect(screen.queryByText('Target role')).toBeNull()
  })

  it('never shows a missing classification as verified', () => {
    render(<ClassificationBadge row={{ id: 'x', technology: 'Azure' }} />)
    expect(screen.getByText('Unclassified')).toBeInTheDocument()
    expect(screen.getByText('Verification required')).toBeInTheDocument()
  })
})

describe('exports and filters carry the designation', () => {
  it('Active candidates CSV keeps its first columns and adds the classification', () => {
    const csv = buildRosterCsv([row({ technology_canonical: 'React JS', secondary_skills: ['Redux'] })])
    const [head, first] = csv.replace('﻿', '').trim().split('\r\n')
    expect(head).toBe('"#","Name","Technology","Designation","Technology stack","Secondary skills","Classification status"')
    expect(first).toBe('"1","Asha Example","React JS","React.js Developer","React.js","Redux","Provisional"')
  })

  it('Bookings Analytics report has a Designation section and names the filter', () => {
    const csv = buildReport({
      range: { from: '2026-11-01', to: '2026-11-30' },
      comparison: null,
      filters: { designation: 'React.js Developer' },
      summary: { interviews: { count: 2 } },
      previous: null,
      candidates: [],
      levels: [],
      technologies: [],
      designations: [{ id: 'react_js_developer', name: 'React.js Developer', count: 2, percent: 100 }],
    })
    expect(csv).toContain('\r\nDesignation,React.js Developer\r\n')
    expect(csv).toContain('Designation,Bookings,Share %\r\nReact.js Developer,2,100')
  })

  it('Daily Ops Filters offers designations and applies them with the rest', () => {
    const onApply = vi.fn()
    render(
      <DailyOpsFilterMenu
        designationOptions={[{ id: 'react_js_developer', label: 'React.js Developer', count: 3 }]}
        onApply={onApply}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    const group = screen.getByRole('group', { name: 'Designation filter' })
    fireEvent.click(within(group).getByLabelText('React.js Developer'))
    fireEvent.click(screen.getByRole('button', { name: /Apply/ }))
    expect(onApply).toHaveBeenCalledWith(expect.objectContaining({ designation: ['react_js_developer'] }))
  })

  it('Daily Ops Filters without designation options is unchanged', () => {
    render(<DailyOpsFilterMenu onApply={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    expect(screen.queryByRole('group', { name: 'Designation filter' })).toBeNull()
  })
})

describe('the verification workflow', () => {
  const queue = (canEdit) => ({
    status: 'ok',
    records: 2,
    by_status: { provisional: 1, verification_required: 1 },
    can_edit: canEdit,
    items: [
      row({ id: 'c-2', name: 'Bina Example', technology: 'Azure', designation_id: 'unclassified',
        designation: 'Unclassified (verification required)', designation_specific: false,
        classification_status: 'verification_required', duplicates: [{ id: 'c-3' }] }),
      row(),
    ],
  })

  it('an administrator corrects a record; the request carries only the classification', async () => {
    const calls = mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }),
      '/designations/review': () => queue(true),
      '/candidates/c-2/classification': ({ init }) => (init.method === 'PUT'
        ? { status: 'ok', stored: {}, also_applied_to: ['c-3'] }
        : { status: 'ok', classification: queue(true).items[0], history: [] }),
    })
    render(<DesignationReviewPanel open onClose={() => {}} />)
    const item = await screen.findByRole('article', { name: 'Bina Example' })
    expect(within(item).getByText('Azure')).toBeInTheDocument() // the value as entered
    fireEvent.click(within(item).getByRole('button', { name: 'Review' }))
    await waitFor(() => expect(within(item).getByLabelText('Designation')).toBeInTheDocument())
    fireEvent.change(within(item).getByLabelText('Designation'), { target: { value: 'azure_data_engineer' } })
    // Choosing a designation fills in a stack that claims nothing more than its name...
    expect(within(item).getByLabelText('Technology stack')).toHaveValue('azure_data_platform')
    // ...and the reviewer picks the stack the resume shows.
    fireEvent.change(within(item).getByLabelText('Technology stack'), { target: { value: 'azure_data' } })
    fireEvent.change(within(item).getByLabelText('Classification status'), { target: { value: 'verified' } })
    fireEvent.click(within(item).getByRole('checkbox'))
    fireEvent.click(within(item).getByRole('button', { name: 'Save designation' }))
    await screen.findByText(/on 1 other record/)
    const put = calls.find((c) => c.method === 'PUT')
    expect(put.path).toBe('/candidates/c-2/classification')
    expect(put.body).toMatchObject({
      designation_id: 'azure_data_engineer', stack_id: 'azure_data', status: 'verified', basis: 'experience',
      evidence_source: 'resume', apply_to_duplicates: true,
    })
    expect(Object.keys(put.body)).not.toContain('technology')
  })

  it('a target role cannot be verified and is saved as a target', async () => {
    const calls = mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }),
      '/designations/review': () => queue(true),
      '/candidates/c-2/classification': ({ init }) => (init.method === 'PUT'
        ? { status: 'ok', stored: {}, also_applied_to: [] }
        : { status: 'ok', classification: queue(true).items[0], history: [] }),
    })
    render(<DesignationReviewPanel open onClose={() => {}} />)
    const item = await screen.findByRole('article', { name: 'Bina Example' })
    fireEvent.click(within(item).getByRole('button', { name: 'Review' }))
    await waitFor(() => expect(within(item).getByLabelText('Designation')).toBeInTheDocument())
    fireEvent.change(within(item).getByLabelText('Designation'), { target: { value: 'sap_abap_developer' } })
    fireEvent.change(within(item).getByLabelText('Classification status'), { target: { value: 'verified' } })
    fireEvent.change(within(item).getByLabelText('Designation basis'), { target: { value: 'target' } })
    expect(within(item).getByLabelText('Classification status')).toHaveValue('provisional')
    const verified = within(item).getByRole('option', { name: 'Verified' })
    expect(verified).toBeDisabled()
    fireEvent.change(within(item).getByLabelText('Technology stack'), { target: { value: 'not_recorded' } })
    fireEvent.click(within(item).getByRole('button', { name: 'Save designation' }))
    await screen.findByText('Saved.')
    expect(calls.find((c) => c.method === 'PUT').body).toMatchObject({
      designation_id: 'sap_abap_developer', stack_id: 'not_recorded', status: 'provisional', basis: 'target',
    })
  })

  it('a placeholder stack cannot be verified until the resume stack is chosen', async () => {
    mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }),
      '/designations/review': () => queue(true),
      '/candidates/': () => ({ status: 'ok', history: [] }),
    })
    render(<DesignationReviewPanel open onClose={() => {}} />)
    const item = await screen.findByRole('article', { name: 'Bina Example' })
    fireEvent.click(within(item).getByRole('button', { name: 'Review' }))
    await waitFor(() => expect(within(item).getByLabelText('Designation')).toBeInTheDocument())
    fireEvent.change(within(item).getByLabelText('Designation'), { target: { value: 'servicenow_developer' } })
    expect(within(item).getByLabelText('Technology stack')).toHaveValue('servicenow')
    expect(within(item).getByRole('option', { name: 'Verified' })).toBeDisabled()
    expect(within(item).getByText(/a stack that is not recorded is never verified/)).toBeInTheDocument()
    fireEvent.change(within(item).getByLabelText('Technology stack'), { target: { value: 'servicenow_itsm_itom_cmdb' } })
    expect(within(item).getByRole('option', { name: 'Verified' })).not.toBeDisabled()
  })

  it('a generic designation cannot be marked verified', async () => {
    mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }),
      '/designations/review': () => queue(true),
      '/candidates/': () => ({ status: 'ok', history: [] }),
    })
    render(<DesignationReviewPanel open onClose={() => {}} />)
    const item = await screen.findByRole('article', { name: 'Bina Example' })
    fireEvent.click(within(item).getByRole('button', { name: 'Review' }))
    await waitFor(() => expect(within(item).getByLabelText('Classification status')).toBeInTheDocument())
    const verified = within(item).getByRole('option', { name: 'Verified' })
    expect(verified).toBeDisabled()
  })

  it('a handler reads the queue but has nothing to save', async () => {
    mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: false }),
      '/designations/review': () => queue(false),
      '/candidates/': () => ({ status: 'ok', history: [] }),
    })
    render(<DesignationReviewPanel open onClose={() => {}} />)
    const item = await screen.findByRole('article', { name: 'Bina Example' })
    fireEvent.click(within(item).getByRole('button', { name: 'Details' }))
    expect(await within(item).findByText(/Only an administrator/)).toBeInTheDocument()
    expect(within(item).queryByRole('button', { name: 'Save designation' })).toBeNull()
  })
})

describe('Add / Edit candidate', () => {
  it('a new candidate sees what the typed technology will read as, provisionally', async () => {
    mockFetch({ '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }) })
    const { rerender } = render(<CandidateDesignationField candidateId={null} technology="React JS" row={null} />)
    expect(await screen.findByText(/Will read as React.js Developer \(provisional/)).toBeInTheDocument()
    rerender(<CandidateDesignationField candidateId={null} technology="Azure" row={null} />)
    expect(screen.getByText(/Verification required: the technology does not name one designation/)).toBeInTheDocument()
  })

  it('a saved candidate shows its stored classification', async () => {
    mockFetch({ '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: false }) })
    render(<CandidateDesignationField candidateId="c-1" technology="React JS" row={row({ classification_status: 'verified' })} />)
    expect(screen.getByText('React.js Developer')).toBeInTheDocument()
    expect(screen.getByText('Verified')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Designation' })).toBeInTheDocument()
  })
})

describe('importing a reviewed audit', () => {
  const seed = { entries: [{ candidate_ids: ['c-1'], designation_id: 'java_full_stack_developer', status: 'verified', evidence: { source: 'resume' } }] }
  const file = () => new File([JSON.stringify(seed)], 'seed.json', { type: 'application/json' })

  it('previews every record, then applies only after confirmation', async () => {
    const calls = mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }),
      '/designations/review': () => ({ status: 'ok', records: 1, by_status: {}, can_edit: true, items: [] }),
      '/designations/import/preview': () => ({
        status: 'ok', records: 53, accounted_for: 53, proposed: 1, actions: { create: 1, unchanged: 52 }, problems: [], changes: [],
      }),
      '/designations/import/apply': () => ({ status: 'ok', applied: 1 }),
    })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    render(<DesignationReviewPanel open onClose={() => {}} />)
    const input = await screen.findByLabelText('Audit seed file')
    fireEvent.change(input, { target: { files: [file()] } })
    expect(await screen.findByText(/53 of 53 records accounted for/)).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/designations/import/apply')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Apply import' }))
    expect(calls.some((c) => c.path === '/designations/import/apply')).toBe(false) // declined
    fireEvent.click(screen.getByRole('button', { name: 'Apply import' }))
    expect(await screen.findByText('Applied 1 classification(s).')).toBeInTheDocument()
    const apply = calls.find((c) => c.path === '/designations/import/apply')
    expect(apply.body).toEqual({ seed, confirm: 'APPLY' })
    expect(confirm).toHaveBeenCalledTimes(2)
  })

  it('a seed with problems cannot be applied', async () => {
    mockFetch({
      '/designations/taxonomy': () => ({ status: 'ok', taxonomy: TAXONOMY, can_edit: true }),
      '/designations/review': () => ({ status: 'ok', records: 1, by_status: {}, can_edit: true, items: [] }),
      '/designations/import/preview': () => ({
        status: 'ok', records: 53, accounted_for: 53, proposed: 1, actions: { create: 1 },
        problems: [{ entry: 0, candidate_id: 'c-x', problem: 'no such candidate record' }], changes: [],
      }),
    })
    render(<DesignationReviewPanel open onClose={() => {}} />)
    fireEvent.change(await screen.findByLabelText('Audit seed file'), { target: { files: [file()] } })
    expect(await screen.findByText(/no such candidate record/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply import' })).toBeDisabled()
  })
})
