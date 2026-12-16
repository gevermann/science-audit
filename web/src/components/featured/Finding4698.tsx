// Finding #4698 · PMC8991263 · 41467_2022_29560_MOESM8_ESM.xlsx · sheet “Fig.3a”
// gic1Δ K9:K67 and spa2Δ L9:L67, in plotted order (PDF p. 5 excludes row 68).
// K − L in hundredths, residual < 1e-15 for every pair. Examples use the
// original K and L cells, including the only two ratios below one.
const runs = [
  [30, 14], [16, 1], [30, 14], [25, 15], [27, 4],
  [15, 1], [27, 6], [15, 1], [20, 1], [27, 2],
]
const gaps = runs.flatMap(([gap, length]) => Array<number>(length).fill(gap))
const examples = [
  { row: 18, gic: 1.22, spa: 0.92 },
  { row: 46, gic: 1.21, spa: 0.96 },
  { row: 53, gic: 1.46, spa: 1.19 },
]
const repeated = examples.map(({ row }) => gaps[row - 9])
const categories = gaps.map(gap => repeated.includes(gap) ? gap : null)
const lanes = [...repeated, null].map(gap => ({
  label: gap === null ? 'Other' : (gap / 100).toFixed(2),
  indices: categories.flatMap((value, i) => value === gap ? [i] : []),
}))
const matches = categories.filter(gap => gap !== null).length
const mono = 'IBM Plex Mono, monospace'
const teal = '#007267'
const orange = '#cb3916'
const muted = '#716772'

function phase(progress: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

export function Finding4698({ progress }: { id?: number; progress: number }) {
  const checked = Math.floor(gaps.length * phase(progress, 0.35, 0.82))
  const complete = checked === gaps.length

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Figure 3a. Cable length divided by end-to-end distance must be at least 1. The spa2Δ ratios 0.92 and 0.96 fall below that minimum. Across 59 plotted rows, gic1Δ minus spa2Δ is 0.30 in 28 rows, 0.25 in 15 and 0.27 in 12. These three gaps account for 55 pairs. Four have other gaps."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="21" fontWeight="600">Fig. 3a · Cable length ÷ end-to-end distance</text>
      <g textAnchor="middle" fontWeight="600">
        <text x="36" y="40" fill={muted}>Row</text>
        <text x="101" y="40">gic1Δ</text>
        <text x="208" y="40">spa2Δ</text>
        <text x="313" y="40" fill={teal}>Gap</text>
      </g>
      <path d="M20 45H340 M20 106H340" stroke="#d8d3c9" />
      {examples.map(({ row, gic, spa }, i) => {
        const reveal = phase(progress, 0.04 + i * 0.11, 0.15 + i * 0.11)
        return (
          <g key={row} transform={`translate(0 ${61 + i * 20})`} textAnchor="middle"
            fontFamily={mono} fontSize="15" fontWeight="500">
            <text x="36" fill={muted} fontSize="14">{row}</text>
            <text x="101">{gic.toFixed(2)}</text>
            <text x="208">{spa.toFixed(2)}</text>
            {spa < 1 && <path d="M188 3h40" stroke={orange} strokeWidth="1.5" opacity={phase(progress, 0.82, 0.9)} />}
            <g opacity={reveal}>
              <text x="154" fill={orange}>−</text>
              <text x="261" fill={orange}>=</text>
              <text x={313 - 14 * (1 - reveal)} fill={teal} fontWeight="600">{(repeated[i] / 100).toFixed(2)}</text>
            </g>
          </g>
        )
      })}
      <g fontSize="13" fill={muted} fontWeight="600">
        <text x="20" y="118.5">Gap</text>
        <text x="182" y="118.5" textAnchor="middle">Sheet rows 9–67</text>
        <text x="340" y="118.5" textAnchor="end">Pairs</text>
      </g>
      {lanes.map(({ label, indices }, i) => (
        <g key={label} transform={`translate(0 ${132 + i * 17.25})`} fill={i === repeated.length ? muted : teal}>
          <text x="20" y="4" fontFamily={mono} fontSize="13">{label}</text>
          <path d="M64 0H300" stroke="#e6e1d7" />
          {indices.map(index => (
            <rect key={index} x={64.5 + index * 4} y="-5" width="3" height="10" rx="1"
              fill={index < checked ? undefined : '#dedad1'} />
          ))}
          <text x="340" y="4" textAnchor="end" fontFamily={mono} fontSize="13" fontWeight="600">
            {indices.filter(index => index < checked).length}
          </text>
        </g>
      ))}
      <text x="20" y="207" fontSize="15" fontWeight="700" fill={complete ? teal : '#21172a'}>
        {complete ? `${matches} of ${gaps.length} pairs have one of three gaps` : checked
          ? `Checked ${checked} of ${gaps.length} pairs`
          : 'Subtract the two ratios in each row'}
      </text>
      <text x="20" y="227" fill={orange} opacity={phase(progress, 0.82, 0.9)}>
        Two spa2Δ ratios fall below the minimum of 1.
      </text>
    </svg>
  )
}
