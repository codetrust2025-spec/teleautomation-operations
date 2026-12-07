import { useEffect, useState } from 'react'

// Keep typing responsive and avoid querying for every intermediate prefix.
export function useRequestSearch(input) {
  const [committed, setCommitted] = useState(input)
  useEffect(() => {
    if (!input || input === committed) {
      setCommitted(input)
      return
    }
    const timer = setTimeout(() => setCommitted(input), 200)
    return () => clearTimeout(timer)
  }, [input, committed])
  const query = input ? committed : ''
  return { query, pending: input !== query }
}
