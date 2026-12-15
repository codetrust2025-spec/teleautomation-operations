import React, { useState } from 'react'
import { Button } from './Button.jsx'
import { useTableColumns } from './TableColumns.jsx'
import { useChoicePreference } from '../../hooks/useOperatorPreference.js'
import './commonActions.css'

/**
 * A table that scrolls inside its card on tablets and, on phones, turns each
 * row into a small card of "label: value" lines (the Daily Ops roster pattern,
 * made shared).
 *
 *   columns: [{ key, header, render?(row), numeric?, primary? }]
 *     primary  the column that titles the row's card on phones (no label)
 *     numeric  right-aligned, tabular figures
 *     card     its place on the phone's record card (MobileRecordCard's
 *              lines): 'title' | 'status' | 'when' | 'actions' | 'hide';
 *              any other column is a detail on line 2
 *   rows, rowKey(row), empty: text when there are no rows,
 *   cards: false keeps a real table on phones (wide data people compare across)
 */
export function DataTable({ columns, rows, rowKey, empty = 'Nothing to show.', loading = false, loadingText = 'Loading…', cards = true, caption, pageSizes, pageLabel = 'Records', tableId, stickyHeader = false, className = '', ...props }) {
  const list = rows || []
  const [page, setPage] = useState(0)
  const [storedPageSize, setPageSize] = useChoicePreference(`table.${tableId || pageLabel}.page-size`, pageSizes?.[0], pageSizes || [])
  const pageSize = pageSizes?.includes(storedPageSize) ? storedPageSize : pageSizes?.[0]
  const layout = useTableColumns(tableId, columns)
  const pageCount = pageSize ? Math.max(1, Math.ceil(list.length / pageSize)) : 1
  const currentPage = Math.min(page, pageCount - 1)
  const start = pageSize ? currentPage * pageSize : 0
  const visible = pageSize ? list.slice(start, start + pageSize) : list
  return (
    <div className={['ui-table-wrap', stickyHeader && 'ui-table-wrap--sticky', className].filter(Boolean).join(' ')} {...props}>
      {layout.controls}
      <table className={['ui-table', cards ? 'ui-table--cards m-record-table' : '', tableId ? 'ui-table--configurable' : ''].filter(Boolean).join(' ')}>
        {caption && <caption className="ui-field__label--hidden">{caption}</caption>}
        <thead>
          <tr>{layout.visible.map(column => <th key={column.key} scope="col" style={layout.widthStyle(column.key)} className={column.numeric ? 'ui-table__num' : undefined}>{column.header}</th>)}</tr>
        </thead>
        <tbody>
          {(loading || list.length === 0) && (
            <tr className="ui-table__empty"><td colSpan={layout.visible.length}>{loading ? loadingText : empty}</td></tr>
          )}
          {!loading && visible.map((row, index) => (
            <tr key={rowKey ? rowKey(row) : start + index}>
              {layout.visible.map(column => (
                <td
                  key={column.key}
                  data-label={column.header}
                  data-primary={column.primary ? '' : undefined}
                  data-card={column.card || (column.primary ? 'title' : undefined)}
                  className={column.numeric ? 'ui-table__num' : undefined}
                >
                  {column.render ? column.render(row) : row[column.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {pageSizes && !loading && list.length > 0 && (
        <nav className="ui-table-pagination" aria-label={`${pageLabel} pagination`}>
          <span aria-live="polite">{start + 1}–{start + visible.length} of {list.length}</span>
          <label>Per page{' '}
            <select value={pageSize} onChange={event => { setPageSize(Number(event.target.value)); setPage(0) }}>
              {pageSizes.map(size => <option key={size} value={size}>{size}</option>)}
            </select>
          </label>
          <Button size="sm" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Previous</Button>
          <Button size="sm" disabled={currentPage + 1 >= pageCount} onClick={() => setPage(currentPage + 1)}>Next</Button>
        </nav>
      )}
    </div>
  )
}

export default DataTable
