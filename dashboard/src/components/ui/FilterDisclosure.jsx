import React from 'react'
import { Icon } from './Icon.jsx'

export function FilterDisclosure({ count = 0, children, label = 'Filters' }) {
  return (
    <details className="ui-filter-disclosure">
      <summary className="ui-btn ui-filter-disclosure__summary">
        <Icon name="filter" size={15} aria-hidden="true" />
        {label}{count > 0 && <span>{count} active</span>}
      </summary>
      <div className="ui-filter-disclosure__fields">{children}</div>
    </details>
  )
}
