export function Mark() {
  return (
    <svg width="35" height="35" viewBox="-20 -20 40 40" aria-hidden="true">
      {Array.from({ length: 16 }, (_, i) => (
        <path
          key={i}
          d="M6.54 -.88 L17.52 7.35 14.98 11.70 6.54 .88Z"
          fill="currentColor"
          transform={'rotate(' + i * 22.5 + ')'}
        />
      ))}
    </svg>
  )
}
