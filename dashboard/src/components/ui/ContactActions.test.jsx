/**
 * Call + WhatsApp, one shared control (15 Dec 2026). Every number here is a
 * synthetic 900000xxxx number.
 */
import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ContactActions } from './ContactActions.jsx'
import { callHref, contactEmail, contactNumber, mailtoHref, whatsappHref } from './contactNumber.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const SRC = join(HERE, '..', '..')

afterEach(cleanup)

describe('contactNumber', () => {
  it('adds +91 to a 10-digit number and keeps one that carries a country code', () => {
    expect(contactNumber('9000000101')?.e164).toBe('+919000000101')
    expect(contactNumber('90000 00101')?.e164).toBe('+919000000101')
    expect(contactNumber('09000000101')?.e164).toBe('+919000000101')
    expect(contactNumber('+91 90000-00101')?.e164).toBe('+919000000101')
    expect(contactNumber('919000000101')?.e164).toBe('+919000000101')
    expect(contactNumber('+44 7700 900123')?.e164).toBe('+447700900123')
    expect(contactNumber('0044 7700 900123')?.e164).toBe('+447700900123')
    expect(contactNumber('+1 (415) 555-0100')?.e164).toBe('+14155550100')
  })

  it('can use another default country', () => {
    expect(contactNumber('4155550100', '1')?.e164).toBe('+14155550100')
  })

  it('reads the first of two numbers in one field', () => {
    expect(contactNumber('9000000101 / 9000000102')?.e164).toBe('+919000000101')
    expect(contactNumber('9000000101, 9000000102')?.e164).toBe('+919000000101')
  })

  it('gives nothing for a number that cannot be dialled', () => {
    for (const raw of ['', null, undefined, '12345', '0000000000', 'not added', 'XXXXXX0101', '90000*****', '+12', '1234567890123456']) {
      expect(contactNumber(raw)).toBeNull()
    }
    expect(callHref('12345')).toBe('')
    expect(whatsappHref('12345', { message: 'Hi' })).toBe('')
  })

  it('builds tel: and wa.me links, with a message only when one is given', () => {
    expect(callHref('9000000101')).toBe('tel:+919000000101')
    expect(whatsappHref('9000000101')).toBe('https://wa.me/919000000101')
    expect(whatsappHref('9000000101', { message: 'Hi Asha, see you at 10' }))
      .toBe('https://wa.me/919000000101?text=Hi%20Asha%2C%20see%20you%20at%2010')
  })
})

describe('contactEmail', () => {
  it('reads an address, and the address out of a name or a list', () => {
    expect(contactEmail('asha.rao@example.com')).toBe('asha.rao@example.com')
    expect(contactEmail('  Asha.Rao+jobs@example.co.in ')).toBe('Asha.Rao+jobs@example.co.in')
    expect(contactEmail('Asha Rao <asha@example.com>')).toBe('asha@example.com')
    expect(contactEmail('asha@example.com, ravi@example.com')).toBe('asha@example.com')
    expect(contactEmail('mailto:asha@example.com')).toBe('asha@example.com')
  })

  it('gives nothing for what is not an address', () => {
    for (const raw of ['', null, undefined, 'not added', 'asha@', '@example.com', 'asha@example', 'asha@@example.com']) {
      expect(contactEmail(raw)).toBeNull()
    }
    expect(mailtoHref('asha@example')).toBe('')
  })

  it('builds a mailto: link', () => {
    expect(mailtoHref('asha.rao+jobs@example.com')).toBe('mailto:asha.rao+jobs@example.com')
  })
})

describe('<ContactActions>', () => {
  it('shows exactly a Call and a WhatsApp link, named for the person, and no number', () => {
    const { container } = render(<ContactActions phone="9000000101" name="Asha Rao" />)
    const links = screen.getAllByRole('link')
    expect(links.map(link => link.getAttribute('aria-label'))).toEqual(['Call Asha Rao', 'WhatsApp Asha Rao'])

    const call = screen.getByRole('link', { name: 'Call Asha Rao' })
    expect(call).toHaveAttribute('href', 'tel:+919000000101')
    expect(call).not.toHaveAttribute('target')
    expect(call.querySelector('svg.ta-icon--phone')).not.toBeNull()

    const chat = screen.getByRole('link', { name: 'WhatsApp Asha Rao' })
    expect(chat).toHaveAttribute('href', 'https://wa.me/919000000101')
    expect(chat).toHaveAttribute('target', '_blank')
    expect(chat.getAttribute('rel')).toMatch(/noopener/)
    expect(chat.getAttribute('rel')).toMatch(/noreferrer/)
    expect(chat.querySelector('svg.ta-icon--whatsapp')).not.toBeNull()

    // The number is in the tooltip only, not on the screen.
    expect(container.textContent).toBe('')
    expect(call.getAttribute('title')).toBe('Call Asha Rao · +91 90000 00101')
  })

  it('writes a screen\'s message into WhatsApp, and nothing opens until clicked', () => {
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    render(<ContactActions phone="9000000101" name="Asha" message="Hi Asha, please confirm your attendance." />)
    expect(screen.getByRole('link', { name: 'WhatsApp Asha' }).getAttribute('href'))
      .toBe('https://wa.me/919000000101?text=Hi%20Asha%2C%20please%20confirm%20your%20attendance.')
    expect(open).not.toHaveBeenCalled()
    open.mockRestore()
  })

  it('uses a separate WhatsApp number when one is recorded', () => {
    render(<ContactActions phone="9000000101" whatsapp="+44 7700 900123" name="Partner" />)
    expect(screen.getByRole('link', { name: 'Call Partner' })).toHaveAttribute('href', 'tel:+919000000101')
    expect(screen.getByRole('link', { name: 'WhatsApp Partner' })).toHaveAttribute('href', 'https://wa.me/447700900123')
  })

  it('renders nothing, or the screen\'s placeholder, without a number', () => {
    const { container, rerender } = render(<ContactActions phone="" name="Asha" />)
    expect(container.innerHTML).toBe('')
    rerender(<ContactActions phone={null} name="Asha" fallback="—" />)
    expect(container.textContent).toBe('—')
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('greys both icons out for a number that cannot be dialled: never a broken link', () => {
    const { container } = render(<ContactActions phone="12345" name="Asha" />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(container.querySelector('[href]')).toBeNull()
    const greyed = screen.getAllByRole('img')
    expect(greyed.map(el => el.getAttribute('aria-label'))).toEqual(['Call Asha: no valid number', 'WhatsApp Asha: no valid number'])
    for (const el of greyed) expect(el).toHaveAttribute('aria-disabled', 'true')
  })

  it('adds Email after Call and WhatsApp, the same way', () => {
    const { container } = render(<ContactActions phone="9000000101" email="asha@example.com" name="Asha Rao" />)
    const links = screen.getAllByRole('link')
    expect(links.map(link => link.getAttribute('aria-label'))).toEqual(['Call Asha Rao', 'WhatsApp Asha Rao', 'Email Asha Rao'])
    const mail = screen.getByRole('link', { name: 'Email Asha Rao' })
    expect(mail).toHaveAttribute('href', 'mailto:asha@example.com')
    expect(mail).not.toHaveAttribute('target')
    expect(mail.className).toBe(links[0].className.replace('--call', '--email'))
    expect(mail.querySelector('.contact-actions__disc svg.ta-icon--mail')).not.toBeNull()
    expect(mail.getAttribute('title')).toBe('Email Asha Rao · asha@example.com')
    expect(container.textContent).toBe('')
  })

  it('shows Email alone when there is no phone, and Call / WhatsApp alone when there is no email', () => {
    const { rerender } = render(<ContactActions email="asha@example.com" name="Asha" />)
    expect(screen.getAllByRole('link').map(link => link.getAttribute('aria-label'))).toEqual(['Email Asha'])
    expect(screen.queryByRole('img')).toBeNull()
    rerender(<ContactActions phone="9000000101" email="" name="Asha" />)
    expect(screen.getAllByRole('link').map(link => link.getAttribute('aria-label'))).toEqual(['Call Asha', 'WhatsApp Asha'])
  })

  it('greys Email out for an address that cannot be mailed', () => {
    const { container } = render(<ContactActions email="asha@example" name="Asha" />)
    expect(container.querySelector('[href]')).toBeNull()
    expect(screen.getByRole('img', { name: 'Email Asha: no valid address' })).toHaveAttribute('aria-disabled', 'true')
  })

  it('names the links even without a name', () => {
    render(<ContactActions phone="9000000101" />)
    expect(screen.getByRole('link', { name: 'Call this contact' })).toBeInTheDocument()
  })

  it('keeps a click or Enter on an icon from reaching the row around it', () => {
    const rowClick = vi.fn()
    const rowKey = vi.fn()
    render(
      <table><tbody><tr onClick={rowClick} onKeyDown={rowKey}><td>
        <ContactActions phone="9000000101" name="Asha" />
      </td></tr></tbody></table>,
    )
    const call = screen.getByRole('link', { name: 'Call Asha' })
    call.addEventListener('click', event => event.preventDefault())
    fireEvent.click(call)
    fireEvent.keyDown(call, { key: 'Enter' })
    expect(rowClick).not.toHaveBeenCalled()
    expect(rowKey).not.toHaveBeenCalled()
  })
})

describe('the stylesheet', () => {
  const CSS = readFileSync(join(HERE, 'ContactActions.css'), 'utf8').replace(/\r\n/g, '\n')

  it('gives each icon a 44px target on a phone', () => {
    const phone = CSS.slice(CSS.indexOf('@media (max-width: 767px)'))
    expect(phone).toMatch(/\.contact-actions \.contact-actions__btn \{ width: 44px; height: 44px; \}/)
  })

  it('shows keyboard focus and hover', () => {
    expect(CSS).toMatch(/a\.contact-actions__btn:focus-visible \.contact-actions__disc \{[^}]*box-shadow:/)
    expect(CSS).toMatch(/a\.contact-actions__btn:hover \.contact-actions__disc \{/)
  })
})

describe('one shared control', () => {
  // Files that may build tel: / wa.me links: the shared module and its
  // component, and the email reader, which links numbers written inside an
  // email's own text.
  const ALLOWED = new Set(['components/ui/contactNumber.js', 'components/ui/ContactActions.jsx', 'components/OriginalEmail.jsx'])

  function sources(dir) {
    return readdirSync(dir).flatMap((name) => {
      const path = join(dir, name)
      if (statSync(path).isDirectory()) return name === 'node_modules' || name === '__fixtures__' ? [] : sources(path)
      return /\.(jsx?|tsx?)$/.test(name) && !/\.test\./.test(name) ? [path] : []
    })
  }

  it('builds every call, WhatsApp and mailto link in contactNumber.js', () => {
    const offenders = sources(SRC)
      .map(path => relative(SRC, path).replace(/\\/g, '/'))
      .filter(rel => !ALLOWED.has(rel))
      .filter(rel => /wa\.me\/|[`'"](?:tel|mailto):/.test(readFileSync(join(SRC, rel), 'utf8')))
    expect(offenders).toEqual([])
  })
})
