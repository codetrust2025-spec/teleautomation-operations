import React from 'react'
import { Icon } from './Icon.jsx'
import { callHref, contactNumber, whatsappHref } from './contactNumber.js'
import './ContactActions.css'

/**
 * Call and WhatsApp for one person: the only way a regular screen shows a
 * phone number (15 Dec 2026). Two round icons side by side, the same size,
 * colours, spacing, hover and focus everywhere they appear.
 *
 *   - Call opens `tel:+<country><number>`; WhatsApp opens `https://wa.me/<digits>`
 *     in a new tab, with `message` written in when a screen supplies one. Both
 *     are plain links: nothing is dialled or sent until the person chooses to.
 *   - `phone` is read by `contactNumber`: India's +91 is added to a 10-digit
 *     number, a number that already carries a country code keeps it.
 *   - No number at all: `fallback` (nothing by default). A number that cannot
 *     be dialled (too short, masked): both icons shown greyed out, never a link.
 *   - Each link is named for the person ("Call Asha Rao", "WhatsApp Asha Rao");
 *     its tooltip adds the number, so it can still be read off the screen.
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
  message = '',
  defaultCountry,
  fallback = null,
  className = '',
}) {
  const callRaw = String(phone ?? '').trim() || String(whatsapp ?? '').trim()
  const chatRaw = String(whatsapp ?? '').trim() || String(phone ?? '').trim()
  if (!callRaw && !chatRaw) return fallback

  const who = String(name ?? '').trim() || 'this contact'
  const call = contactNumber(callRaw, defaultCountry)
  const chat = contactNumber(chatRaw, defaultCountry)

  return (
    <span
      className={`contact-actions${className ? ` ${className}` : ''}`}
      onClick={keepToIcons}
      onKeyDown={keepKeysToIcons}
    >
      {call ? (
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
      )}
      {chat ? (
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
      )}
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

/** A greyed icon: there is a number on file, but not one a link can dial. */
function Unavailable({ kind, label }) {
  return (
    <span
      className={`contact-actions__btn contact-actions__btn--${kind} contact-actions__btn--disabled`}
      role="img"
      aria-disabled="true"
      aria-label={`${label}: no valid number`}
      title="No valid phone number on file"
    >
      <Disc icon={kind === 'call' ? 'phone' : 'whatsapp'} />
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
