import React from 'react'
import { Icon } from './Icon.jsx'
import { ActionMenu } from './ActionMenu.jsx'
import './commonActions.css'

/**
 * The common download action. One format: a Download button carrying the
 * number of records it holds. Several: one Download button with the formats
 * inside, each with that number. While a download runs it says so; with
 * nothing to download, or while the list is reloading, it waits.
 *
 *   formats   [{ format, label }]   e.g. [{ format: 'csv', label: 'CSV' }]
 *   count     how many records the file will hold (shown, and 0 disables)
 *   busy      a download is running (true, or the format being downloaded)
 *   onExport  (format) => void
 */
export function ExportActions({
  formats = [{ format: 'csv', label: 'CSV' }],
  count,
  busy = false,
  waiting = false,
  disableWhenEmpty = true,
  onExport,
  label = 'Download',
  busyLabel = 'Downloading…',
  className = '',
  buttonClassName = 'cand-btn',
  menuClasses,
  icon = 'download',
  title,
}) {
  const known = count !== undefined && count !== null
  const disabled = (disableWhenEmpty && known && !count) || waiting || Boolean(busy)
  const text = busy ? busyLabel : (known && formats.length === 1 ? `${label} (${count})` : label)

  if (formats.length === 1) {
    return (
      <button
        type="button"
        className={['ui-export-action', buttonClassName, className].filter(Boolean).join(' ')}
        disabled={disabled}
        aria-busy={busy ? true : undefined}
        title={title}
        onClick={() => onExport?.(formats[0].format)}
      >
        <Icon name={icon} size={14} strokeWidth={2.2} />
        <span>{text}</span>
      </button>
    )
  }
  return (
    <div className={['ui-export-action', className].filter(Boolean).join(' ')}>
      <ActionMenu
        label="Download format"
        title={title}
        disabled={disabled}
        trigger={<><Icon name={icon} size={16} strokeWidth={2.2} /><span>{text}</span><Icon name="chevron-down" size={14} strokeWidth={2.2} /></>}
        classes={{ wrap: 'ui-export-action__wrap', button: buttonClassName, buttonOpen: 'ui-export-action__button--open', menu: 'cand-more__menu', item: 'cand-more__item', ...menuClasses }}
        items={formats.map(entry => ({
          key: entry.format,
          label: known ? `${entry.label} (${count})` : entry.label,
          prefix: entry.icon,
          onSelect: () => onExport?.(entry.format),
        }))}
      />
    </div>
  )
}

export default ExportActions
