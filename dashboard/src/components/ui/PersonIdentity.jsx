import React from 'react'
import './commonActions.css'

/**
 * A person as every list names them: the name (whole on hover), then what
 * marks them (a Selected badge, a role), then how to reach them (Call,
 * WhatsApp). One box, so on a phone the name and its contact stay together.
 * The Daily Ops roster's identity, made shared.
 */
export function PersonIdentity({ name, badge, contact, meta, className = '', as: Tag = 'span' }) {
  const shown = name || '—'
  return (
    <Tag className={['ops-interview-identity', 'ui-person-identity', className].filter(Boolean).join(' ')}>
      <strong title={name || undefined}>{shown}</strong>
      {badge}
      {contact}
      {meta && <small className="ui-person-identity__meta">{meta}</small>}
    </Tag>
  )
}

export default PersonIdentity
