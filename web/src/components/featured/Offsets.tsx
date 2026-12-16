export const offsetsCatalog: Record<number, string> = {
  4724: 'PMC10896730',
}

type OffsetExample = {
  title: string
  source: string
  colA: string
  colB: string
  rows: [a: string, b: string, delta: string, sharedTail: string][]
  matched: number
  total: number
  result: string
  scope: string
}

const examples: Record<number, OffsetExample> = {
  // #4724 PMC10896730, 42255_2023_956_MOESM9_ESM.xlsx, “Source data - Ext. Data Fig. 2”.
  // C45:D48 shown, B45:E53 checked. C, D and E agree after the decimal
  // in every row at source precision. B (control) never shares that tail.
  4724: {
    title: 'MitoSOX · % of control', source: 'Ext. Data Fig. 2j',
    colA: 'ETFDH-ko', colB: 'ETF-ko',
    rows: [
      ['201.941748', '204.941748', '+3', '.941748'],
      ['197.572816', '220.572816', '+23', '.572816'],
      ['203.398058', '206.398058', '+3', '.398058'],
      ['244.53125', '247.53125', '+3', '.53125'],
    ],
    matched: 9, total: 9,
    result: 'rows share decimal endings',
    scope: 'Triple-ko matches in all 9 rows, control in none.',
  },
}

function ease(p: number, start: number, duration: number) {
  const t = Math.max(0, Math.min(1, (p - start) / duration))
  return t * t * (3 - 2 * t)
}

const teal = '#007267'
const muted = '#716772'
const digitWidth = 16 * 0.6 // IBM Plex Mono

export function Offsets({ id, progress }: { id: number; progress: number }) {
  const example = examples[id]
  if (!example) return null
  const { title, source, colA, colB, rows, matched, total, result, scope } = example
  const tally = ease(progress, 0.62, 0.22)
  const caption = `${matched} of ${total} ${result}`
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${title}, ${source}. ${colA} to ${colB}: ${rows.map(r => r[2]).join(', ')} points. ${caption}. ${scope}`}
      fontFamily="DM Sans, sans-serif" fill="#21172a" fontSize="14">
      <text x="20" y="25" fontWeight="700" fontSize="15">{title}</text>
      <text x="340" y="25" fill={muted} textAnchor="end">{source}</text>
      <path d="M20 36H340" stroke="#d4cdbc" />
      <g textAnchor="middle" fontWeight="600">
        <text x="76" y="56">{colA}</text>
        <text x="180" y="56" fill={muted}>Shift</text>
        <text x="284" y="56">{colB}</text>
      </g>
      <g fontFamily="IBM Plex Mono, monospace" fontSize="16">
        {rows.map(([a, b, delta, tail], i) => {
          const reveal = ease(progress, 0.15 + i * 0.11, 0.14)
          const y = 80 + 25 * i
          return (
            <g key={i}>
              {[a, b].map((value, j) => {
                const x = j ? 264 : 56
                const prefix = value.slice(0, -tail.length)
                const suffix = value.slice(-tail.length)
                return (
                  <g key={j}>
                    <rect x={x} y={y - 16} width={digitWidth * tail.length * reveal} height="21" rx="3" fill="#d9eee6" />
                    <text x={x - digitWidth * prefix.length} y={y}>
                      {prefix}<tspan fill={reveal > 0.5 ? teal : undefined}>{suffix}</tspan>
                    </text>
                  </g>
                )
              })}
              <text x={168 + 12 * reveal} y={y} textAnchor="middle" fill="#cb3916"
                fontWeight="600" opacity={reveal}>{delta}</text>
            </g>
          )
        })}
      </g>
      <rect x="20" y="173" width="320" height="7" rx="2" fill="#e3dfd6" />
      <rect x="20" y="173" width={320 * tally * matched / total} height="7" rx="2" fill={teal} />
      <g opacity={ease(progress, 0.74, 0.13)}>
        <text x="20" y="202" fontWeight="700" fontSize="15" fill={teal}>{caption}</text>
        <text x="20" y="223" fill={muted} fontSize="13">{scope}</text>
      </g>
    </svg>
  )
}
