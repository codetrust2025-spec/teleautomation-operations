/**
 * One rule for turning a stored phone number into something a link can dial.
 *
 * Every screen that offers Call / WhatsApp goes through `contactNumber`, so a
 * number is read the same way everywhere (15 Dec 2026):
 *   - a number written with a country code (`+44 7700 900123`, `0044...`) keeps it;
 *   - a 10-digit number gets the default country code (India, 91);
 *   - a trunk zero in front of 10 digits (`09000000001`) is dropped first;
 *   - 11 to 15 digits without a `+` are taken as already carrying a code;
 *   - anything else -- too short, masked (`XXXXXX1234`), letters only -- is no
 *     number at all, so no link is ever built from it.
 * A field holding two numbers ("9000000001 / 9000000002") is read for its first.
 */
export const DEFAULT_COUNTRY_CODE = '91'

const SEPARATORS = /\s*(?:[,;/|]|\bor\b)\s*/i

/**
 * The number in international form, or null when it cannot be dialled.
 * `{ digits: '919000000001', e164: '+919000000001', display: '+91 90000 00001' }`.
 */
export function contactNumber(raw, defaultCountry = DEFAULT_COUNTRY_CODE) {
  const first = String(raw ?? '').split(SEPARATORS).map(part => part.trim()).find(Boolean) || ''
  // A masked number is not a shorter number: never dial what is left of it.
  if (!first || /[x*•]/i.test(first)) return null
  const plus = /^\+/.test(first)
  let digits = first.replace(/\D/g, '')
  let international = plus
  if (!plus && digits.startsWith('00')) {
    digits = digits.slice(2)
    international = true
  }
  if (!international) {
    if (digits.length === 11 && digits.startsWith('0')) digits = digits.slice(1)
    if (digits.length === 10) {
      if (digits.startsWith('0')) return null
      digits = String(defaultCountry).replace(/\D/g, '') + digits
    } else if (digits.length < 11 || digits.startsWith('0')) {
      return null
    }
  }
  if (digits.length < 8 || digits.length > 15 || digits.startsWith('0')) return null
  return { digits, e164: `+${digits}`, display: displayNumber(digits) }
}

/** "+91 90000 00001" for an Indian mobile; "+447700900123" as dialled otherwise. */
function displayNumber(digits) {
  if (digits.length === 12 && digits.startsWith('91')) return `+91 ${digits.slice(2, 7)} ${digits.slice(7)}`
  return `+${digits}`
}

/** `tel:+919000000001`, or '' when the number cannot be dialled. */
export function callHref(raw, defaultCountry) {
  const number = contactNumber(raw, defaultCountry)
  return number ? `tel:${number.e164}` : ''
}

/** `https://wa.me/919000000001`, with `message` ready to send, or ''. */
export function whatsappHref(raw, { message = '', defaultCountry } = {}) {
  const number = contactNumber(raw, defaultCountry)
  if (!number) return ''
  const text = String(message || '').trim()
  return `https://wa.me/${number.digits}${text ? `?text=${encodeURIComponent(text)}` : ''}`
}

/**
 * An email address a `mailto:` link can open, or null (15 Dec 2026). The first
 * of several addresses in one field is used ("Asha <asha@example.com>" gives
 * the address); anything without one `@`, a
 * domain with a dot, or with spaces is no address, so no link is built.
 */
export function contactEmail(raw) {
  const parts = String(raw ?? '').split(/[\s,;]+/).map(part => part.trim()).filter(Boolean)
  const address = (parts.find(part => part.includes('@')) || '').replace(/^mailto:/i, '').replace(/^<|>$/g, '')
  return /^[^\s@<>()"]+@[^\s@<>()"]+\.[^\s@<>()".]{2,}$/.test(address) ? address : null
}

/** `mailto:asha@example.com`, or '' when there is no address. */
export function mailtoHref(raw) {
  const address = contactEmail(raw)
  return address ? `mailto:${encodeURIComponent(address).replace(/%40/g, '@').replace(/%2B/g, '+')}` : ''
}
