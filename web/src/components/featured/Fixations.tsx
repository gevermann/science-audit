import { fixationPhases } from './FixationData'

const teal = '#007267'
const muted = '#716772'
const clamp = (n: number) => Math.min(1, Math.max(0, n))

// Compare both fits against the same 400 observed counts per phase. The
// orange diagonal is exact agreement, not a regression through the dots.
const phases = fixationPhases.map((rows, i) => {
  const mean = rows.reduce((sum, [y]) => sum + y, 0) / rows.length
  const variation = rows.reduce((sum, [y]) => sum + (y - mean) ** 2, 0)
  const explained = (column: 1 | 2) => {
    const error = rows.reduce((sum, row) => sum + (row[0] - row[column]) ** 2, 0)
    return (100 * (1 - error / variation)).toFixed(2) + '%'
  }
  return {
    label: i ? 'Explainable AI' : 'AI',
    before: explained(1),
    after: explained(2),
    points: rows.map(([actual, baseline, seeded]) => ({
      x: (actual * 2.4).toFixed(1), baseline, seeded,
    })),
  }
})

export function Fixations({ progress }: { progress: number }) {
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Adding seed-50 draws to experience and disagreement with AI raises explained variation in fixation counts from 13.50% to 99.04% with AI and from 9.93% to 99.19% with explainable AI."
      fontFamily='"DM Sans", sans-serif' fontSize="14" fill="#21172a">
      <text x="18" y="24" fontWeight="700">Eye fixations · 400 cases per phase</text>
      <text x="18" y="44" fill={muted} fontSize="13">Experience + disagreement</text>
      <text x="342" y="44" fill="#cb3916" textAnchor="end" fontSize="13" fontWeight="700">+ seed 50 draws</text>
      <text transform="translate(17 125) rotate(-90)" textAnchor="middle" fill={muted} fontSize="12">Fitted count</text>
      {phases.map(({ label, before, after, points }, i) => {
        const t = clamp((progress - 0.10 - i * 0.34) / 0.36)
        const shift = t * t * (3 - 2 * t)
        const dots = points.map(({ x, baseline, seeded }) => {
          const fit = baseline + shift * (seeded - baseline)
          return 'M' + x + ' ' + (108 - fit * 2.4).toFixed(1) + 'h0.1'
        }).join('')
        return (
          <g key={label} transform={`translate(${49 + 168 * i} 72)`}>
            <text x="54" y="-8" textAnchor="middle" fontWeight="600">{label}</text>
            <path d="M0 0V108H108" stroke="#bcb2a3" fill="none" />
            <path d="M0 108L108 0" stroke="#e74a23" strokeDasharray="3 3" />
            <path d={dots} stroke={t === 1 ? teal : '#51465b'} strokeWidth="3" strokeLinecap="round" opacity="0.78" />
            <g fontSize="11" fill={muted} textAnchor="middle">
              <text x="-9" y="4">45</text>
              <text x="-6" y="120">0</text>
              <text x="54" y="120" fontSize="12">Reported</text>
              <text x="108" y="120">45</text>
            </g>
            <g fontWeight="700" textAnchor="middle">
              <text x="20" y="139" fill={muted}>{before}</text>
              <text x="54" y="139" fill="#cb3916">→</text>
              <text x="91" y="139" fill={teal} opacity={clamp(5 * t - 4)}>{after}</text>
            </g>
          </g>
        )
      })}
      <text x="186" y="231" fontSize="13" fill={muted} textAnchor="middle">Variation explained before and after adding draws</text>
    </svg>
  )
}
