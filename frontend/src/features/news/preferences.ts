import { useEffect, useState } from 'react'

export function usePreference<T>(key: string, fallback: T) {
  const name = 'castorst.reader.' + key
  const [value, setValue] = useState<T>(() => {
    try {
      const saved = localStorage.getItem(name)
      return saved === null ? fallback : JSON.parse(saved)
    } catch {
      return fallback
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(name, JSON.stringify(value))
    } catch {
      // The reader also works in sessions without persistent storage.
    }
  }, [value, name])
  return [value, setValue] as const
}

export function useMedia(query: string) {
  const [matches, setMatches] = useState(() => matchMedia(query).matches)
  useEffect(() => {
    const media = matchMedia(query)
    const update = () => setMatches(media.matches)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [query])
  return matches
}
