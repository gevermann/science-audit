import type { ReactNode } from 'react'

export function Tag({
  children,
  className = '',
  title,
}: {
  children: ReactNode
  className?: string
  title?: string
}) {
  return (
    <span className={`tag ${className}`} title={title}>
      {children}
    </span>
  )
}
