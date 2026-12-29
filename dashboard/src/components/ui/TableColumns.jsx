import React from 'react'
import { Button } from './Button.jsx'
import { useOperatorPreference } from '../../hooks/useOperatorPreference.js'

const EMPTY = { order: [], hidden: [], widths: {} }
const MIN_WIDTH = 72
const MAX_WIDTH = 480

function validLayout(value) {
  return !!value && Array.isArray(value.order) && Array.isArray(value.hidden) &&
    value.order.every(key => typeof key === 'string') && value.hidden.every(key => typeof key === 'string') &&
    !!value.widths && typeof value.widths === 'object' && !Array.isArray(value.widths)
}

export function useTableColumns(tableId, columns) {
  const [layout, setLayout] = useOperatorPreference(`table.${tableId}.columns`, EMPTY, validLayout)
  const byKey = new Map(columns.map(column => [column.key, column]))
  const keys = [...new Set([...layout.order, ...byKey.keys()])].filter(key => byKey.has(key))
  const ordered = keys.map(key => byKey.get(key))
  const visible = ordered.filter(column => column.primary || !layout.hidden.includes(column.key))
  const widthStyle = key => {
    const width = layout.widths[key]
    return Number.isInteger(width) && width >= MIN_WIDTH && width <= MAX_WIDTH
      ? { '--table-column-width': `${width}px` }
      : undefined
  }

  return {
    visible: tableId ? visible : columns,
    controls: tableId ? <ColumnControls ordered={ordered} layout={layout} setLayout={setLayout} /> : null,
    widthStyle,
  }
}

function ColumnControls({ ordered, layout, setLayout }) {
  function move(index, direction) {
    const order = ordered.map(column => column.key)
    const next = index + direction
    const previous = order[index]
    order[index] = order[next]
    order[next] = previous
    setLayout(current => ({ ...current, order }))
  }

  function setWidth(key, input) {
    setLayout(current => {
      const widths = { ...current.widths }
      if (input === '') delete widths[key]
      else widths[key] = Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(Number(input))))
      return { ...current, widths }
    })
  }

  return (
    <details className="ui-table-columns">
      <summary className="ui-btn">Columns</summary>
      <ul aria-label="Column display order">
        {ordered.map((column, index) => (
          <li key={column.key}>
            <label>
              <input type="checkbox" checked={column.primary || !layout.hidden.includes(column.key)} disabled={column.primary}
                onChange={event => {
                  const checked = event.target.checked
                  setLayout(current => ({
                    ...current,
                    hidden: checked ? current.hidden.filter(key => key !== column.key) : [...current.hidden, column.key],
                  }))
                }} />
              {column.label || column.header}
            </label>
            <div className="ui-table-columns__actions">
              <Button size="sm" aria-label={`Move ${column.label || column.header} earlier`} onClick={() => move(index, -1)} disabled={index === 0}>↑</Button>
              <Button size="sm" aria-label={`Move ${column.label || column.header} later`} onClick={() => move(index, 1)} disabled={index === ordered.length - 1}>↓</Button>
              <input type="number" aria-label={`Width of ${column.label || column.header} in pixels`}
                min={MIN_WIDTH} max={MAX_WIDTH} placeholder="Auto"
                key={`${column.key}:${layout.widths[column.key] || ''}`}
                defaultValue={layout.widths[column.key] || ''}
                onBlur={event => {
                  if (event.target.validity.badInput) return
                  const input = event.target.value
                  if (input !== String(layout.widths[column.key] || '')) setWidth(column.key, input)
                }}
                onKeyDown={event => { if (event.key === 'Enter') event.currentTarget.blur() }} />
            </div>
          </li>
        ))}
      </ul>
      <Button size="sm" onClick={() => setLayout(EMPTY)}>Reset columns</Button>
    </details>
  )
}
