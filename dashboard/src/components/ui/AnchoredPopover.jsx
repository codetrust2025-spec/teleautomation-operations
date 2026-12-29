import React, { forwardRef, useCallback, useLayoutEffect, useRef } from 'react'

/**
 * Anchored popovers: the one way a filter popup sits under its button.
 *
 *   const buttonRef = useRef(null)
 *   <button ref={buttonRef} ...>Filters</button>
 *   {open && (
 *     <AnchoredPopover anchorRef={buttonRef} className="my-filter-pop" role="dialog">
 *       ...
 *     </AnchoredPopover>
 *   )}
 *
 * The panel is position: fixed, measured against its button and the viewport:
 *
 * - under the button, its left edge on the button's (align="end": its right
 *   edge on the button's), the other edge when that runs past the viewport,
 *   then shifted sideways to stay `margin` px inside it;
 * - above the button when it does not fit below and fits above, or when there
 *   is more room above; its height is capped to the room on the side it opens
 *   to, so its last control is never under the fold (the panel scrolls);
 * - placed again on resize, on any scroll (the page or a box around the
 *   button), and when the panel or the button changes size.
 *
 * Fixed, not absolute: an absolute panel belongs to whichever ancestor is
 * positioned. On the Candidates page that was not the toolbar (its controls
 * box is display: contents), so the popup opened at the bottom right of the
 * page, made the page taller, and focusing its first field scrolled there.
 * A fixed panel takes no room in the page and no box around it can clip it.
 *
 * It stays where it is rendered, not portalled to <body>: page-scoped rules
 * (".cand-page .cand-filter-field > select") still style what is inside, the
 * outside-click checks of each component (wrap.contains(target)) still count
 * it as inside, and React events bubble as before. An ancestor with a
 * transform, filter or containment makes itself the box a fixed panel is
 * placed in; its offset is subtracted, so the panel still lands by the button.
 */

const DEFAULTS = { align: 'start', gap: 6, margin: 8 }

/**
 * Where the panel goes, in viewport pixels. Pure: rects in, numbers out.
 *
 * anchor    the button's rect: { top, bottom, left, right }
 * panel     the panel's natural size: { width, height }
 * viewport  { width, height }
 *
 * Returns { top, left, placement: 'bottom' | 'top', maxHeight, maxWidth }:
 * maxHeight / maxWidth are null when the panel fits as it is.
 */
export function placePopover({ anchor, panel, viewport, align = DEFAULTS.align, gap = DEFAULTS.gap, margin = DEFAULTS.margin }) {
  const minX = margin
  const maxX = Math.max(margin, viewport.width - margin)
  const minY = margin
  const maxY = Math.max(margin, viewport.height - margin)

  const room = maxX - minX
  const width = Math.min(panel.width, room)
  const maxWidth = panel.width > room ? room : null

  // Horizontal: the preferred edge on the button's, else the other, else clamped.
  const atStart = anchor.left
  const atEnd = anchor.right - width
  const fits = (left) => left >= minX && left + width <= maxX
  let left
  if (align === 'end') left = fits(atEnd) || !fits(atStart) ? atEnd : atStart
  else left = fits(atStart) || !fits(atEnd) ? atStart : atEnd
  left = Math.min(Math.max(left, minX), maxX - width)

  // Vertical: below if it fits, above if only that fits, else the roomier side.
  const below = maxY - (anchor.bottom + gap)
  const above = anchor.top - gap - minY
  let placement
  if (panel.height <= below) placement = 'bottom'
  else if (panel.height <= above) placement = 'top'
  else placement = below >= above ? 'bottom' : 'top'

  const space = Math.max(0, placement === 'bottom' ? below : above)
  const height = Math.min(panel.height, space)
  const maxHeight = panel.height > space ? space : null
  let top = placement === 'bottom' ? anchor.bottom + gap : anchor.top - gap - height
  // A button scrolled out of view: the panel stays on screen.
  top = Math.min(Math.max(top, minY), Math.max(minY, maxY - height))

  return { top, left, placement, maxHeight, maxWidth }
}

function hasValue(value, none = 'none') {
  return Boolean(value) && value !== none
}

/**
 * The box a fixed element is placed in: the viewport, unless an ancestor has
 * a transform, perspective, filter, backdrop-filter, will-change of one of
 * those, or paint/layout containment. Returns that box's top-left in viewport
 * pixels ({ top: 0, left: 0 } for the viewport).
 */
export function fixedContainingBlockOffset(element) {
  if (typeof window === 'undefined' || !element) return { top: 0, left: 0 }
  for (let node = element.parentElement; node && node !== document.documentElement; node = node.parentElement) {
    const style = window.getComputedStyle(node)
    const contain = style.contain || ''
    const willChange = style.willChange || ''
    if (
      hasValue(style.transform)
      || hasValue(style.perspective)
      || hasValue(style.filter)
      || hasValue(style.backdropFilter)
      || hasValue(style.webkitBackdropFilter)
      || /\b(paint|layout|strict|content)\b/.test(contain)
      || /\b(transform|perspective|filter)\b/.test(willChange)
      || hasValue(style.containerType, 'normal')
    ) {
      const rect = node.getBoundingClientRect()
      return {
        top: rect.top + (parseFloat(style.borderTopWidth) || 0),
        left: rect.left + (parseFloat(style.borderLeftWidth) || 0),
      }
    }
  }
  return { top: 0, left: 0 }
}

function viewportSize() {
  const root = document.documentElement
  return {
    width: root.clientWidth || window.innerWidth,
    height: root.clientHeight || window.innerHeight,
  }
}

/**
 * Keeps `panelRef`'s element anchored to `anchorRef`'s while `open`.
 * The panel's inline top, left, max-height and max-width are this hook's;
 * its width, look and inner scrolling are the component's CSS.
 */
export function useAnchoredPopover(anchorRef, panelRef, { open = true, align = DEFAULTS.align, gap = DEFAULTS.gap, margin = DEFAULTS.margin } = {}) {
  useLayoutEffect(() => {
    if (!open || typeof window === 'undefined') return undefined
    const panel = panelRef.current
    const anchor = anchorRef.current
    if (!panel || !anchor) return undefined

    function place() {
      const style = panel.style
      // Measure the panel as its CSS lays it out, at the viewport's corner.
      style.position = 'fixed'
      style.top = '0px'
      style.left = '0px'
      style.right = 'auto'
      style.bottom = 'auto'
      style.maxHeight = ''
      style.maxWidth = ''
      const size = panel.getBoundingClientRect()
      const spot = placePopover({
        anchor: anchor.getBoundingClientRect(),
        panel: { width: size.width, height: size.height },
        viewport: viewportSize(),
        align,
        gap,
        margin,
      })
      const offset = fixedContainingBlockOffset(panel)
      style.top = `${Math.round(spot.top - offset.top)}px`
      style.left = `${Math.round(spot.left - offset.left)}px`
      if (spot.maxHeight != null) style.maxHeight = `${Math.floor(spot.maxHeight)}px`
      if (spot.maxWidth != null) style.maxWidth = `${Math.floor(spot.maxWidth)}px`
      panel.dataset.placement = spot.placement
    }

    // A scroll inside the panel (a long list) does not move the button.
    function onScroll(event) {
      if (event.target instanceof Node && panel.contains(event.target)) return
      place()
    }

    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', onScroll, true)
    const visual = window.visualViewport
    visual?.addEventListener('resize', place)
    let observer = null
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(() => place())
      observer.observe(panel)
      observer.observe(anchor)
    }
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', onScroll, true)
      visual?.removeEventListener('resize', place)
      observer?.disconnect()
    }
  }, [open, anchorRef, panelRef, align, gap, margin])
}

/**
 * The panel itself: a div kept under `anchorRef`'s element. Mount it only
 * while open. Every other prop (role, id, aria-*, handlers) goes to the div.
 */
export const AnchoredPopover = forwardRef(function AnchoredPopover(
  { anchorRef, align = DEFAULTS.align, gap = DEFAULTS.gap, margin = DEFAULTS.margin, className = '', children, ...props },
  ref,
) {
  const panelRef = useRef(null)
  const setRef = useCallback((node) => {
    panelRef.current = node
    if (typeof ref === 'function') ref(node)
    else if (ref) ref.current = node
  }, [ref])
  useAnchoredPopover(anchorRef, panelRef, { align, gap, margin })
  return (
    <div ref={setRef} className={['ui-popover', className].filter(Boolean).join(' ')} {...props}>
      {children}
    </div>
  )
})
