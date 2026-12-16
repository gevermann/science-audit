// Finding #4740 · PMC12612160 · Supplementary Fig. 4j–k
// 41467_2025_64892_MOESM4_ESM.zip / Supplymentary Figure 4.xlsx · sheet “j+k”
// Workbook SHA-256 522db7942ab181099b48bf8775e381d23cc42e081130cc95cc5ab78ebab5cd22
// C25:G44, successive differences in grams. Rows 25–34 (HFD+LR) and
// 35–44 (HFD+LR/ABX) share this sequence before antibiotics start at week 8.
const gains = [2.8, 2.4, 2.3, 2.2]
const groups = ['No antibiotics', 'Antibiotics']
const mice = Array.from({ length: 10 }, (_, i) => i)

// K5:K44 = week 10 minus baseline. Four-group Tukey HSD, A vs C.
// Exchanging K17/21/23 (B) with K25/28/30 (C) reproduces L59:L64 and
// P59:P64 to the printed precision. This is one possible grouping only.
const comparisons = [
  { label: 'Published gap', gap: 1.91, p: 0.0354 },
  { label: 'Gap in labeled data', gap: 1.25, p: 0.3018 },
]

const mono = 'IBM Plex Mono, monospace'
const teal = '#007267'
const orange = '#cb3916'
const muted = '#716772'

function phase(progress: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

export function Finding4740({ progress }: { id?: number; progress: number }) {
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Supplementary Figure 4j–k. All 20 mice on low lysine, ten per group with or without later antibiotics, gained 2.8, 2.4, 2.3 and 2.2 grams in successive two-week intervals through week 8. At week 10, high fat versus high fat with low lysine, both without antibiotics, gives a published mean gain difference of 1.91 grams, Tukey P = 0.0354. The labeled rows give 1.25 grams, P = 0.3018. Exchanging three pairs of gains between the antibiotics-only and low-lysine-only groups can reproduce all six published Tukey P values."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="22" fontWeight="700">Low lysine · 20 of 20 mice share all 4 gains</text>
      <g fontSize="13" fontWeight="500">
        <text x="20" y="42" fill={muted}>Weeks</text>
        {groups.map((label, i) => <text key={label} x="20" y={64 + i * 25}>{label}</text>)}
        <text x="20" y="111" fill={teal} fontWeight="700">Per mouse</text>
      </g>
      {gains.map((gain, i) => {
        const start = 0.03 + i * 0.1
        const reveal = phase(progress, start, start + 0.12)
        const height = gain * 7
        return (
          <g key={i} transform={`translate(${140 + i * 59} 0)`} textAnchor="middle" fontFamily={mono}>
            <text y="42" fontSize="13" fill={muted}>{2 * i}–{2 * i + 2}</text>
            {groups.map((label, j) => (
              <g key={label} transform={`translate(0 ${67 + j * 25})`}>
                {mice.map(mouse => (
                  <g key={mouse} transform={`translate(${5 * mouse - 22.5} 0)`}>
                    <rect x="-1.8" y={-height} width="3.6" height={height} fill="#e4dfd5" />
                    <rect x="-1.8" y={-height * reveal} width="3.6" height={height * reveal} fill={teal} />
                  </g>
                ))}
              </g>
            ))}
            <text y="111" fontSize="13" fontWeight="600" fill={teal} opacity={reveal}>+{gain} g</text>
          </g>
        )
      })}
      <path d="M20 121H340" stroke="#d8d3c9" />
      <text x="20" y="141" fontWeight="700">10-week gain · High fat vs. high fat + low lysine</text>
      {comparisons.map(({ label, gap, p }, i) => (
        <g key={label} transform={`translate(0 ${163 + 22 * i})`} fontWeight="600"
          opacity={phase(progress, 0.43 + i * 0.12, 0.55 + i * 0.12)}>
          <text x="20">{label}</text>
          <g textAnchor="end" fontFamily={mono}>
            <text x="229">{gap.toFixed(2)} g</text>
            <text x="340" fill={i === 0 ? orange : teal}>P = {p.toFixed(4)}</text>
          </g>
        </g>
      ))}
      <g opacity={phase(progress, 0.67, 0.78)} fontSize="13" fontWeight="500">
        <text x="20" y="207">Swapping 3 pairs can match all 6 Tukey P values.</text>
        <text x="20" y="225" fill={muted}>Gains from low lysine only ↔ antibiotics only</text>
      </g>
    </svg>
  )
}
