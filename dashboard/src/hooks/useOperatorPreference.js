import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'

export const OperatorPreferenceScope = createContext(null)

function readPreference(key, fallback, isValid) {
  if (!key) return fallback
  try {
    const value = JSON.parse(window.localStorage.getItem(key))
    return isValid(value) ? value : fallback
  } catch {
    return fallback
  }
}

/** Persist presentation choices. Never pass record identifiers or search text. */
export function useOperatorPreference(name, fallback, isValid) {
  const account = useContext(OperatorPreferenceScope)
  const key = account ? `operations.preferences.v1.${encodeURIComponent(account)}.${name}` : null
  // Reading once per account prevents an earlier account's state from being
  // displayed or persisted during a same-tab identity change.
  const initial = useMemo(() => readPreference(key, fallback, isValid), [key])
  const [selection, setSelection] = useState(null)
  const value = selection?.key === key ? selection.value : initial
  useEffect(() => {
    if (!key || selection?.key !== key) return
    try { window.localStorage.setItem(key, JSON.stringify(value)) } catch { /* storage may be disabled */ }
  }, [key, selection, value])

  const validator = useRef(isValid)
  validator.current = isValid
  const setValue = useCallback(next => {
    setSelection(previous => {
      const current = previous?.key === key ? previous.value : initial
      const proposed = typeof next === 'function' ? next(current) : next
      const value = validator.current(proposed) ? proposed : initial
      if (Object.is(current, value)) return previous
      return { key, value }
    })
  }, [key, initial])
  return [value, setValue]
}

export function useChoicePreference(name, fallback, choices) {
  return useOperatorPreference(name, fallback, value => choices.includes(value))
}
