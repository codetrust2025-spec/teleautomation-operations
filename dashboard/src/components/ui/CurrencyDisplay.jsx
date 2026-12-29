import React from 'react'
import { formatINR } from '../../utils/formatINR.js'
import './commonActions.css'

/**
 * An amount in rupees, written by formatINR, in tabular figures so columns of
 * amounts line up. A compact amount carries the whole figure as its title.
 *
 *   tone  'positive' | 'negative' | 'muted' (optional colour)
 */
export function CurrencyDisplay({ value, compact = false, tone, strong = false, className = '', ...props }) {
  const text = formatINR(value, { compact })
  const full = formatINR(value)
  const Tag = strong ? 'strong' : 'span'
  return (
    <Tag
      className={['ui-currency', tone ? `ui-currency--${tone}` : '', className].filter(Boolean).join(' ')}
      title={compact && text !== full ? full : undefined}
      {...props}
    >
      {text}
    </Tag>
  )
}

export default CurrencyDisplay
