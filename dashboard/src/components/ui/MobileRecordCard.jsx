import React from 'react'
import './commonActions.css'

/**
 * The phone's record card, after Daily Ops' interview card (12 Dec 2026): a
 * record reads in three short lines -- who or what it is; its details; its
 * date and where it stands -- and a fourth only for what can be done there.
 *
 *   title     line 1 (a name: PersonIdentity, or plain text); `badge` beside it
 *   details   line 2: an array of short facts, kept on one line where they fit
 *   when      line 3, left: the date and time
 *   status    line 3, right: a status chip
 *   actions   line 4 (optional)
 *   tone      'success' | 'warning' | 'danger' | 'info' | 'muted' -- the
 *             card's edge, as Daily Ops colours an interview by its status
 *   onOpen    makes the card open the record (Enter and Space as well)
 */
export function MobileRecordCard({ title, badge, details = [], when, status, actions, tone, onOpen, label, className = '', as: Tag = 'article', ...props }) {
  const facts = (Array.isArray(details) ? details : [details]).filter(item => item !== null && item !== undefined && item !== false && item !== '')
  const open = onOpen
    ? {
        role: 'button',
        tabIndex: 0,
        onClick: event => { if (!event.target.closest('button, a, input, select, textarea')) onOpen(event) },
        onKeyDown: event => {
          if (event.target !== event.currentTarget) return
          if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onOpen(event) }
        },
      }
    : {}
  return (
    <Tag
      className={['m-record-card', tone ? `m-record-card--${tone}` : '', onOpen ? 'm-record-card--action' : '', className].filter(Boolean).join(' ')}
      aria-label={label}
      {...open}
      {...props}
    >
      <div className="m-record-card__line m-record-card__title">
        <div className="m-record-card__name">{title}</div>
        {badge}
      </div>
      {facts.length > 0 && (
        <div className="m-record-card__line m-record-card__details">
          {facts.map((fact, index) => <span key={index} className="m-record-card__fact">{fact}</span>)}
        </div>
      )}
      {(when || status) && (
        <div className="m-record-card__line m-record-card__when">
          {when && <span className="m-record-card__time">{when}</span>}
          {status && <span className="m-record-card__status">{status}</span>}
        </div>
      )}
      {actions && <div className="m-record-card__actions">{actions}</div>}
    </Tag>
  )
}

export default MobileRecordCard
