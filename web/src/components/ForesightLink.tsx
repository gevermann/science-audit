import { useEffect, useRef } from 'react'
import { Link, NavLink, type LinkProps, type NavLinkProps } from 'react-router-dom'
import { ForesightManager } from 'js.foresight'
import { prefetchRoute } from '../api'

let initialized = false

export function initForesight() {
  if (initialized || typeof window === 'undefined') return
  initialized = true
  try {
    ForesightManager.initialize({
      enableMousePrediction: true,
      trajectoryPredictionTime: 100,
      defaultHitSlop: 16,
      enableTabPrediction: true,
      tabOffset: 2,
      enableScrollPrediction: true,
      touchDeviceStrategy: 'onTouchStart',
      minimumConnectionType: '3g',
      setDataAttributes: false,
    })
  } catch {
    // Gracefully degrade if ForesightManager cannot initialize in an unusual environment.
  }
}

function toStringPath(to: LinkProps['to']): string {
  if (typeof to === 'string') return to
  return (to.pathname || '') + (to.search || '') + (to.hash || '')
}

function useForesightPrefetch(ref: React.RefObject<HTMLAnchorElement | null>, href: string) {
  useEffect(() => {
    initForesight()
    const element = ref.current
    if (!element || !href) return
    try {
      const reg = ForesightManager.instance.register({
        element,
        callback: () => prefetchRoute(href),
        name: href,
        hitSlop: 16,
      })
      return () => reg.unregister()
    } catch {
      return undefined
    }
  }, [ref, href])
}

export function ForesightLink({ to, ...props }: LinkProps) {
  const ref = useRef<HTMLAnchorElement>(null)
  const href = toStringPath(to)
  useForesightPrefetch(ref, href)
  return <Link ref={ref} to={to} {...props} />
}

export function ForesightNavLink({ to, ...props }: NavLinkProps) {
  const ref = useRef<HTMLAnchorElement>(null)
  const href = toStringPath(to)
  useForesightPrefetch(ref, href)
  return <NavLink ref={ref} to={to} {...props} />
}
