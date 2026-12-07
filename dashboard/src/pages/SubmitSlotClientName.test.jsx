/**
 * Client name from the invite.
 *
 * The invite names the candidate. On profile service that name is matched against the existing clients, and a
 * client is picked only when the invite gives a full name that matches exactly one of them; the booking then
 * carries that client's id, exactly as if it had been picked by hand. Anything less reliable (one word, initials,
 * two clients with the same words, no client at all) leaves the box empty and offers the read name for
 * confirmation. Round-wise names are typed and are the payment identity, so they are never filled. A name the
 * candidate typed or picked is never replaced.
 *
 * Since 25 Oct a profile-service client is chosen from the subscribed list, never typed: the box searches it,
 * and `pick` below is choosing from it (SubmitSlotProfileService.test.jsx has the rest of that).
 */
import React from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SubmitSlotPage, inviteNamesAnotherClient, matchClientFromInvite } from './SubmitSlotPage.jsx'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function upcomingDate() {
  const date = new Date()
  date.setDate(date.getDate() + 7)
  return date.toISOString().slice(0, 10)
}

const CLIENTS = [
  { id: 'c-ira', name: 'Ira Testwala', needs_payment_proof: false, balance_due: 0 },
  { id: 'c-nova', name: 'Nova Q Fakename', needs_payment_proof: false, balance_due: 0 },
  { id: 'c-ravi-1', name: 'Ravi K Sample', needs_payment_proof: false, balance_due: 0 },
  { id: 'c-ravi-2', name: 'Ravi P Sample', needs_payment_proof: false, balance_due: 0 },
  { id: 'c-tcs', name: 'Gangadhar Mallipudi', needs_payment_proof: false, balance_due: 0 },
]

function stubFetch(candidateName) {
  const calls = { confirms: [], invite: { candidate_name: candidateName } }
  vi.stubGlobal('fetch', vi.fn((url, options) => {
    const target = String(url)
    const reply = body => Promise.resolve({ ok: true, status: 200, headers: { get: () => 'application/json' }, json: () => Promise.resolve(body) })
    if (target.includes('/payment-requirement')) return reply({ status: 'ok', service_type: 'profile_service', amount_due: 0, payment_required: false, re_service: true })
    if (target.includes('/extract-invite-ai')) {
      return reply({ status: 'ok', success: true, data: {
        interview_date: upcomingDate(), start_time: '11:00 AM', company: 'Contoso Ltd', interview_round: 'L1', confidence_score: 95, ...calls.invite,
      } })
    }
    if (target.includes('/bookings/confirm')) {
      calls.confirms.push(options?.body)
      return reply({ status: 'ok', candidate: { name: 'x' } })
    }
    if (target.includes('/public/slots/booked')) return reply({ status: 'ok', slots: [] })
    return reply({ status: 'ok', candidates: CLIENTS })
  }))
  vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() })
  return calls
}

const nameBox = () => document.querySelector('.sbs-field--client input')

/** Choose a profile-service client from the list, as a person does: search, then pick. */
function pick(name) {
  fireEvent.focus(nameBox())
  fireEvent.change(nameBox(), { target: { value: name } })
  fireEvent.click(screen.getByRole('option', { name: new RegExp(`^${name}`) }))
}
/** Helper text was removed from the booking page (24 Nov): only warnings and actions remain under the name. */
const neutralHint = () => nameBox().closest('label').querySelector('.sbs-hint:not(.sbs-hint--warn)')
const inviteInput = () => [...document.querySelectorAll('input[type="file"]')].find(i => !i.multiple)

async function readInvite() {
  Object.defineProperty(inviteInput(), 'files', { value: [new File(['x'], 'invite.jpg', { type: 'image/jpeg' })], configurable: true })
  fireEvent.change(inviteInput())
  await waitFor(() => expect(document.querySelector('.ai-node-progress')?.textContent || '').toMatch(/^✓/))
}

async function openForm(candidateName, { typed } = {}) {
  const calls = stubFetch(candidateName)
  render(<SubmitSlotPage />)
  const confirm = await screen.findByRole('button', { name: /Confirm booking/i })
  await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled())
  if (typed !== undefined) pick(typed)
  await readInvite()
  return { confirm, calls }
}

describe('which client an invite name matches', () => {
  it.each([
    ['Ira Testwala', 'Ira Testwala'],
    ['IRA  TESTWALA', 'Ira Testwala'],          // case and spacing
    ['Testwala Ira', 'Ira Testwala'],           // word order
    ['Nova Fakename', 'Nova Q Fakename'],       // a middle initial
    ['Nova Q. Fakename', 'Nova Q Fakename'],
    ['MALIPUDI GANGADHAR', 'Gangadhar Mallipudi'],
    ['Nova Fkaename', 'Nova Q Fakename'],
  ])('%s -> %s', (read, client) => {
    expect(matchClientFromInvite(read, CLIENTS).name).toBe(client)
  })

  it.each([
    ['Ira', 'one_word'],                         // one word is not a full name
    ['I. Testwala', 'one_word'],
    ['Nova P Fakename', 'no_match'],
    ['Ira Testwila', 'no_match'],
    ['Ira Testwalla Smith', 'no_match'],                 // initials aside, one word
    ['Ravi Sample', 'ambiguous'],                // two clients have these words
    ['Ira Testwala Kumar', 'no_match'],
    ['Someone Else', 'no_match'],
    ['', 'none'],
  ])('%s picks nobody (%s)', (read, reason) => {
    const match = matchClientFromInvite(read, CLIENTS)
    expect(match.name).toBe('')
    expect(match.reason).toBe(reason)
  })
})

describe('profile service: a reliable match is picked', () => {
  it('uses the registered spelling for the TCS subject and keeps a missing round blank', async () => {
    const calls = stubFetch('MALIPUDI GANGADHAR')
    calls.invite.interview_round = ''
    render(<SubmitSlotPage />)
    await screen.findByRole('button', { name: 'Confirm booking' })
    await readInvite()
    expect(nameBox()).toHaveValue('Gangadhar Mallipudi')
    expect(screen.getByRole('option', { name: 'Round not specified' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm booking' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Choose the interview round')
    expect(calls.confirms).toHaveLength(0)
  })

  it('does not reuse a previously extracted round for a new invite', async () => {
    const { calls } = await openForm('Ira Testwala')
    calls.invite.interview_round = ''
    await readInvite()
    expect(screen.getByRole('option', { name: 'Round not specified' }).selected).toBe(true)
  })

  it('keeps a round explicitly picked by the user when the next invite omits it', async () => {
    const { calls } = await openForm('Ira Testwala')
    const roundSelect = screen.getByRole('option', { name: 'L2' }).closest('select')
    fireEvent.change(roundSelect, { target: { value: 'L2' } })
    calls.invite.interview_round = ''
    await readInvite()
    expect(roundSelect).toHaveValue('L2')
  })

  it('treats different IDs as competing even with an exact spelling or word order', () => {
    const rows = [
      { id: 'a', name: 'Gangadhar Malipudi' },
      { id: 'b', name: 'Gangadhar Mallipudi' },
      { id: 'c', name: 'Malipudi Gangadhar' },
    ]
    const match = matchClientFromInvite('Gangadhar Malipudi', rows)
    expect(match.name).toBe('')
    expect(match.suggestions.map(row => row.id)).toEqual(['a', 'b', 'c'])
  })

  it('fills the client and books under that client exactly as if picked by hand', async () => {
    const { confirm, calls } = await openForm('Ira Testwala')
    expect(nameBox().value).toBe('Ira Testwala')
    expect(neutralHint()).toBeNull()
    await waitFor(() => expect(confirm.disabled).toBe(false))
    fireEvent.click(confirm)
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    expect(calls.confirms[0].get('name')).toBe('Ira Testwala')
    expect(calls.confirms[0].get('candidate_id')).toBe('c-ira')
  })

  it('matches across case, word order and a middle initial, and uses the client\'s own spelling', async () => {
    await openForm('fakename nova')
    expect(nameBox().value).toBe('Nova Q Fakename')
  })
})

describe('anything less reliable is left for the candidate to confirm', () => {
  it.each([['no client has the name', 'Someone Else'], ['two clients have those words', 'Ravi Sample'], ['one word only', 'Ira']])(
    '%s: nothing is picked, and a click asks for the candidate', async (_, read) => {
      const { confirm, calls } = await openForm(read)
      expect(nameBox().value).toBe('')
      if (read === 'Ravi Sample') {
        expect(screen.getByRole('button', { name: 'Ravi K Sample' })).toBeInTheDocument()
        expect(screen.getByRole('button', { name: 'Ravi P Sample' })).toBeInTheDocument()
      } else {
        expect(neutralHint()).toBeNull()
      }
      fireEvent.click(confirm)
      expect(await screen.findByText('Choose the candidate from the list of subscribed Profile Service candidates.')).toBeInTheDocument()
      expect(calls.confirms).toHaveLength(0)
    })

  it('offers an initial as a suggestion and allows manual selection', async () => {
    const { confirm, calls } = await openForm('I. Testwala')
    expect(nameBox()).toHaveValue('')
    fireEvent.click(screen.getByRole('button', { name: 'Ira Testwala' }))
    expect(nameBox()).toHaveValue('Ira Testwala')
    fireEvent.click(confirm)
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    expect(calls.confirms[0].get('candidate_id')).toBe('c-ira')
  })

  it('an invite that names nobody leaves the box empty, with no helper text', async () => {
    await openForm('')
    expect(nameBox().value).toBe('')
    expect(neutralHint()).toBeNull()
  })

  it('once the candidate picks a client, that client is the one shown', async () => {
    await openForm('Someone Else')
    pick('Ira Testwala')
    expect(nameBox().value).toBe('Ira Testwala')
    expect(neutralHint()).toBeNull()
  })
})

describe('the candidate stays in charge', () => {
  it('a name typed or picked before the invite is read is never replaced', async () => {
    await openForm('Ira Testwala', { typed: 'Nova Q Fakename' })
    expect(nameBox().value).toBe('Nova Q Fakename')
    expect(neutralHint()).toBeNull()
  })

  it('a matched name the candidate then changes is theirs: the next invite does not touch it', async () => {
    const { calls } = await openForm('Ira Testwala')
    pick('Nova Q Fakename')
    calls.invite = { candidate_name: 'Ira Testwala' }
    await readInvite()
    expect(nameBox().value).toBe('Nova Q Fakename')
  })

  it('a name already matched is not replaced by a later invite naming someone else (a payment may be filed under it)', async () => {
    const { calls } = await openForm('Ira Testwala')
    calls.invite = { candidate_name: 'Nova Fakename' }
    await readInvite()
    expect(nameBox().value).toBe('Ira Testwala')
  })
})

describe('round-wise', () => {
  it('never fills the client name by itself; it offers the read name as one tap', async () => {
    const calls = stubFetch('Ira Testwala')
    render(<SubmitSlotPage />)
    await screen.findByRole('button', { name: /Confirm booking/i })
    fireEvent.click(screen.getByRole('button', { name: /Profile service/i }))
    fireEvent.click(screen.getByText('Round-wise'))
    await readInvite()
    const typed = screen.getByPlaceholderText('Type client name')
    expect(typed.value).toBe('')
    expect(typed.closest('label').querySelector('.sbs-hint').textContent).toBe('Use “Ira Testwala”')
    expect(calls.confirms).toHaveLength(0)
    // One tap enters it, exactly as typing it would.
    fireEvent.click(screen.getByRole('button', { name: 'Use “Ira Testwala”' }))
    expect(typed.value).toBe('Ira Testwala')
  })
})

describe('an invite addressed to someone other than the chosen client (11 Oct)', () => {
  // On 11 Oct an invite addressed to one candidate was booked under another, with
  // nothing on the form saying the two names disagreed. Invented names.
  const check = () => document.querySelector('.sbs-name-check')

  it('says so, and books only once the person ticks that it is for this client', async () => {
    const { confirm, calls } = await openForm('Lata Fakename', { typed: 'Ravi K Sample' })
    expect(check().textContent).toContain('The invite is addressed to “Lata Fakename”, not Ravi K Sample.')
    fireEvent.click(confirm)
    await new Promise(resolve => setTimeout(resolve, 50))
    expect(calls.confirms).toHaveLength(0)
    fireEvent.click(check().querySelector('input[type="checkbox"]'))
    fireEvent.click(confirm)
    await waitFor(() => expect(calls.confirms).toHaveLength(1))
    expect(calls.confirms[0].get('name')).toBe('Ravi K Sample')
  })

  it('stays quiet when the invite uses part of the same name', async () => {
    await openForm('Ira', { typed: 'Ira Testwala' })
    expect(check()).toBeNull()
  })

  it.each([
    ['Lata Fakename', 'Kiran Sample', true],
    ['Lata Fakename', 'Lata', false],
    ['Ravikanth Fakename', 'Ravu', true],
    ['Venkat Rao', 'Venkatesh Rao', false],
    ['', 'Ira Testwala', false],
    ['Ira Testwala', '', false],
  ])('%s vs %s -> %s', (read, client, expected) => {
    expect(inviteNamesAnotherClient(read, client)).toBe(expected)
  })
})
