// Finding #4669 · PMC12647648 · Source Data 41467_2025_65492_MOESM11_ESM.xlsx
// “Figure S1” A2:A1001 =ROW()-1, B2:B1001 closure ratios. First and last
// pairs of cached values, in cycle order. The published plot uses different values.
const examples = [
  { row: 2, saved: '0.55', x: 108, start: 0 },
  { row: 3, saved: '97.87', x: 168, start: 0.42 },
  { row: 1000, saved: '0.27', x: 250, start: 0.57 },
  { row: 1001, saved: '99.41', x: 310, start: 0.68 },
]

const mono = 'IBM Plex Mono, monospace'
const orange = '#cb3916'
const muted = '#716772'

function ease(progress: number, start: number, duration: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / duration))
  return t * t * (3 - 2 * t)
}

export function Finding4669({ progress }: { id?: number; progress: number }) {
  const active = examples.reduce((current, next) => progress >= next.start ? next : current)
  const even = (active.row - 1) % 2 === 0
  const select = ease(progress, 0.16, 0.08)
  const reveal = ease(progress, 0.21, 0.13)
  const scope = ease(progress, 0.76, 0.1)

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Microneedle durability, Figure S1 source data. All 1,000 closure ratios in B2 to B1001 use Excel’s RAND() function. Odd cycles draw from 0 to 3 percent, even cycles from 97 to 100 percent. The published graph shows different values."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="25" fontWeight="700">Microneedle closure ratios</text>
      <text x="340" y="25" textAnchor="end" fill={muted} fontSize="13">Figure S1 · B2:B1001</text>

      <path d="M20 36H340V57H20Z" fill="#eee9df" />
      <path d="M20 36H340V102H20Z M20 57H340 M20 79H340 M78 36V102 M138 36V102 M280 36V102"
        stroke="#d4cdbc" fill="none" />
      <g fontSize="13" fontWeight="600">
        <text x="28" y="51">Cycle</text>
        <text x="28" y="73">Cell</text>
        <text x="28" y="96">Saved</text>
      </g>
      <text x="209" y="72" textAnchor="middle" fill={muted}>…</text>
      <g fontFamily={mono} textAnchor="middle">
        {examples.map(({ row, saved, x }, i) => (
          <g key={row} opacity={i === 0 ? 1 : ease(progress, (i - 1) * 0.04, 0.08)}>
            {row === active.row && (
              <g opacity={select}>
                <rect x={x - 30} y="36" width="60" height="66" fill="#ffdbbe" fillOpacity="0.55"
                  stroke="#e74a23" strokeWidth="1.5" />
                <path d={`M${x - 5} 102h10l-5 6Z`} fill="#e74a23" />
              </g>
            )}
            <text x={x} y="51">{row - 1}</text>
            <text x={x} y="73" fill={muted}>{`B${row}`}</text>
            <text x={x} y="96" fontWeight="600">{saved}%</text>
          </g>
        ))}
      </g>

      <g opacity={reveal} transform={`translate(0 ${-6 * (1 - reveal)})`}>
        <path d="M20 111H340V181H20Z" fill="#f4f0e7" />
        <rect x="20" y={even ? 136 : 157} width="320" height="21" fill="#ffdfc6" />
        <g fontSize="13" fontWeight="600" fill={muted}>
          <text x="28" y="129" fontFamily={mono} fill={orange}>{`B${active.row}`}</text>
          <text x="28" y="151">Even</text>
          <text x="28" y="172">Odd</text>
        </g>
        <g fontFamily={mono}>
          <text x="80" y="129">{`=IF(ISEVEN(A${active.row}),`}</text>
          <text x="97" y="151">ROUND(97 + <tspan fill={orange} fontWeight="600">RAND()</tspan> * 3, 2),</text>
          <text x="97" y="172">ROUND(<tspan fill={orange} fontWeight="600">RAND()</tspan> * 3, 2))</text>
        </g>
      </g>

      <g opacity={scope}>
        <text x="20" y="204" fill="#007267" fontSize="16" fontWeight="700">All 1,000 cells use random numbers.</text>
        <text x="20" y="224">The published graph shows different values.</text>
      </g>
    </svg>
  )
}
