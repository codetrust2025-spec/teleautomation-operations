/**
 * The booking form's screenshot drop zone is the control: a named button that
 * opens the file chooser. The file input behind it only receives the file, so
 * it is hidden from assistive technology (Phase 4): exposed, it was an unnamed
 * control nested inside that button.
 */
import React from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { SubmitSlotFileDrop } from './SubmitSlotFileDrop.jsx'

afterEach(cleanup)

describe('the screenshot drop zone', () => {
  it('is one named button, with the file input hidden from screen readers', () => {
    const { container } = render(<SubmitSlotFileDrop label="Interview invite screenshot" onFile={() => {}} />)
    expect(screen.getByRole('button', { name: /Drop invite screenshot here/ })).toBeTruthy()
    const input = container.querySelector('input[type="file"]')
    expect(input.getAttribute('aria-hidden')).toBe('true')
    expect(input.tabIndex).toBe(-1)
  })

  it('still opens the file chooser from the button, by click and by keyboard', () => {
    const { container } = render(<SubmitSlotFileDrop onFile={() => {}} />)
    const input = container.querySelector('input[type="file"]')
    const click = vi.spyOn(input, 'click').mockImplementation(() => {})
    const button = screen.getByRole('button', { name: /Drop invite screenshot here/ })
    fireEvent.click(button)
    fireEvent.keyDown(button, { key: 'Enter' })
    fireEvent.keyDown(button, { key: ' ' })
    expect(click).toHaveBeenCalledTimes(3)
  })

  it('still hands over the chosen file', () => {
    const onFile = vi.fn()
    const { container } = render(<SubmitSlotFileDrop onFile={onFile} />)
    const chosen = new File(['png'], 'invite.png', { type: 'image/png' })
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [chosen] } })
    expect(onFile).toHaveBeenCalledWith(chosen)
  })
})
