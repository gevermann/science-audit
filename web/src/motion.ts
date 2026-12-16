import { useSyncExternalStore } from 'react'

const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
function subscribe(listener: () => void) {
  reduced.addEventListener('change', listener)
  return () => reduced.removeEventListener('change', listener)
}

export function useReducedMotion() {
  return useSyncExternalStore(subscribe, () => reduced.matches)
}

export function scrollToFindings() {
  document.getElementById('findings')?.scrollIntoView({ behavior: reduced.matches ? 'instant' : 'smooth' })
}
