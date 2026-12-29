import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { useRequestSearch } from './useRequestSearch.js'

it('commits only the settled search and clears it immediately on reset', () => {
  vi.useFakeTimers()
  try {
    const search = renderHook(value => useRequestSearch(value), { initialProps: '' })
    search.rerender('exa')
    act(() => vi.advanceTimersByTime(150))
    search.rerender('example')
    act(() => vi.advanceTimersByTime(150))
    expect(search.result.current).toEqual({ query: '', pending: true })
    act(() => vi.advanceTimersByTime(50))
    expect(search.result.current).toEqual({ query: 'example', pending: false })
    search.rerender('')
    expect(search.result.current).toEqual({ query: '', pending: false })
    search.unmount()
  } finally {
    vi.useRealTimers()
  }
})
