import { useLayoutEffect, useState } from 'react'

/**
 * The longest of `choices` that fits inside the input's text box, measured in
 * the input's own font, or '' when not even the shortest fits. It follows the
 * box as it grows and shrinks: on the one-row desktop controls the search box
 * takes whatever the other controls leave, so its room changes with every
 * count badge, not only with the screen (owner, 20 Dec 2026: nothing cut).
 *
 * Where the page cannot be measured (no ResizeObserver or canvas, as in
 * tests), it returns `fallback` unchanged.
 */
export function useFittingPlaceholder(inputRef, choices, fallback) {
  const [fitted, setFitted] = useState(null)
  const key = choices.join('\n')

  useLayoutEffect(() => {
    const input = inputRef.current
    if (!input || typeof ResizeObserver === 'undefined') return undefined
    const context = document.createElement('canvas').getContext?.('2d')
    if (!context) return undefined
    const options = key.split('\n')
    const measure = () => {
      const style = getComputedStyle(input)
      const room = input.clientWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0)
      context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`
      setFitted(options.find(text => context.measureText(text).width <= room) ?? '')
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(input)
    return () => observer.disconnect()
  }, [inputRef, key])

  return fitted ?? fallback
}
