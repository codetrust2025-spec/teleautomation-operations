// The confirm every page asks through (useConfirm -> CommonModal) must reach
// assistive technology. Its backdrop used to carry aria-hidden="true" with the
// dialog inside it, which hid the whole confirm from screen readers.
import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { ConfirmProvider, useConfirm } from './ConfirmContext.jsx'

afterEach(cleanup)

function Asker({ onResult }) {
  const { confirm } = useConfirm()
  return (
    <button type="button" onClick={async () => onResult(await confirm({ title: 'Delete prompt?', message: 'Remove "Interview prep"?', confirmLabel: 'Delete', variant: 'danger' }))}>
      Ask
    </button>
  )
}

describe('the shared confirm dialog', () => {
  it('is exposed as a named, described modal dialog, nothing around it hidden', async () => {
    render(<ConfirmProvider><Asker onResult={() => {}} /></ConfirmProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    // No `hidden: true`: found only if it is in the accessibility tree.
    const dialog = await screen.findByRole('dialog', { name: 'Delete prompt?' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(dialog).toHaveAccessibleDescription('Remove "Interview prep"?')
    expect(dialog.closest('[aria-hidden="true"]')).toBeNull()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument()
  })

  it('still answers through its buttons: Cancel resolves false, the confirm button true', async () => {
    const results = []
    render(<ConfirmProvider><Asker onResult={r => results.push(r)} /></ConfirmProvider>)
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(results).toEqual([false]))
    expect(screen.queryByRole('dialog')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Ask' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(results).toEqual([false, true]))
  })
})
