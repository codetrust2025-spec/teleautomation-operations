import React from 'react'
import { Icon } from './Icon.jsx'
import { callHref, contactEmail, contactNumber, mailtoHref, whatsappHref } from './contactNumber.js'
import './ContactActions.css'

/**
 * Call, WhatsApp and Email for one person: the only way a regular screen
 * shows a phone number or a contact email address (15 Dec 2026). Round icons
 * side by side, the same size, colours, spacing, hover and focus everywhere
 * they appear.
 *
 *   - Call opens `tel:+<country><number>`; WhatsApp opens `https://wa.me/<digits>`
 *     in a new tab, with `message` written in when a screen supplies one. Both
 *     are plain links: nothing is dialled or sent until the person chooses to.
 *   - `phone` is read by `contactNumber`: India's +91 is added to a 10-digit
 *     number, a number that already carries a country code keeps it.
 *   - No number at all: `fallback` (nothing by default). A number that cannot
 *     be dialled (too short, masked): both icons shown greyed out, never a link.
 *   - `email` adds a third icon, Email (`mailto:`), after the other two; with
 *     no phone given, it stands alone. An address that cannot be mailed is
 *     greyed out the same way. Screens that use an address as an account's
 *     identity (a connected Gmail, a login) keep it as text.
 *   - Each link is named for the person ("Call Asha Rao", "WhatsApp Asha Rao",
 *     "Email Asha Rao"); its tooltip adds the number or address, so it can
 *     still be read off the screen.
 *   - A click or Enter on an icon stays with the icon: a table row that opens a
 *     dialog on click does not open it as well.
 *
 * Whoever cannot see a number today gets no icons: the component only ever
 * shows what the screen was given, and the screens pass the same field they
 * used to print.
 */
export function ContactActions({
  phone,
  whatsapp,
  name,
  email,
  message = '',
  defaultCountry,
  fallback = null,
  className = '',
}) {
  const callRaw = String(phone ?? '').trim() || String(whatsapp ?? '').trim()
  const chatRaw = String(whatsapp ?? '').trim() || String(phone ?? '').trim()
  const mailRaw = String(email ?? '').trim()
  const hasNumber = Boolean(callRaw || chatRaw)
  if (!hasNumber && !mailRaw) return fallback

  const who = String(name ?? '').trim() || 'this contact'
  const call = hasNumber ? contactNumber(callRaw, defaultCountry) : null
  const chat = hasNumber ? contactNumber(chatRaw, defaultCountry) : null
  const mail = mailRaw ? contactEmail(mailRaw) : null

  return (
    <span
      className={`contact-actions${className ? ` ${className}` : ''}`}
      onClick={keepToIcons}
      onKeyDown={keepKeysToIcons}
    >
      {hasNumber && (call ? (
        <a
          className="contact-actions__btn contact-actions__btn--call"
          href={callHref(callRaw, defaultCountry)}
          aria-label={`Call ${who}`}
          title={`Call ${who} · ${call.display}`}
        >
          <Disc icon="phone" />
        </a>
      ) : (
        <Unavailable kind="call" label={`Call ${who}`} />
      ))}
      {hasNumber && (chat ? (
        <a
          className="contact-actions__btn contact-actions__btn--whatsapp"
          href={whatsappHref(chatRaw, { message, defaultCountry })}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`WhatsApp ${who}`}
          title={`WhatsApp ${who} · ${chat.display}`}
        >
          <Disc icon="whatsapp" />
        </a>
      ) : (
        <Unavailable kind="whatsapp" label={`WhatsApp ${who}`} />
      ))}
      {mailRaw && (mail ? (
        <a
          className="contact-actions__btn contact-actions__btn--email"
          href={mailtoHref(mailRaw)}
          aria-label={`Email ${who}`}
          title={`Email ${who} · ${mail}`}
        >
          <Disc icon="mail" />
        </a>
      ) : (
        <Unavailable kind="email" label={`Email ${who}`} />
      ))}
    </span>
  )
}

function Disc({ icon }) {
  return (
    <span className="contact-actions__disc" aria-hidden="true">
      <Icon name={icon} size={16} strokeWidth={1.9} />
    </span>
  )
}

/** A greyed icon: there is a number or address on file, but not one a link can open. */
const UNAVAILABLE_ICON = { call: 'phone', whatsapp: 'whatsapp', email: 'mail' }

function Unavailable({ kind, label }) {
  const what = kind === 'email' ? 'email address' : 'phone number'
  return (
    <span
      className={`contact-actions__btn contact-actions__btn--${kind} contact-actions__btn--disabled`}
      role="img"
      aria-disabled="true"
      aria-label={`${label}: no valid ${kind === 'email' ? 'address' : 'number'}`}
      title={`No valid ${what} on file`}
    >
      <Disc icon={UNAVAILABLE_ICON[kind]} />
    </span>
  )
}

function keepToIcons(event) {
  event.stopPropagation()
}

function keepKeysToIcons(event) {
  if (event.key === 'Enter' || event.key === ' ') event.stopPropagation()
}

export default ContactActions
