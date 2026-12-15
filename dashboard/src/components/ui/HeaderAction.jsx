import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'

/** The shell header's page-action slot (App.jsx), before Search and the bell. */
export const PAGE_HEADER_SLOT_ID = 'page-header-actions'

/** The slot, once the shell has put it on the page; null anywhere else. */
export function usePageHeaderSlot() {
  const [slot, setSlot] = useState(null)
  useEffect(() => {
    setSlot(document.getElementById(PAGE_HEADER_SLOT_ID))
  }, [])
  return slot
}

/**
 * Puts `children` in the shell header, before the Search and notification
 * actions, when the page runs inside the app shell; anywhere else (a panel
 * rendered on its own, a test) they stay where they are written. A page
 * that unmounts takes its header action with it.
 */
export function HeaderAction({ children, fallback = true }) {
  const slot = usePageHeaderSlot()
  if (slot) return createPortal(children, slot)
  return fallback ? children : null
}
