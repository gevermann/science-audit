import { gutGroups } from './SourceRows'

const teal = '#007267'
const readings = gutGroups.flat()
const ticks = gutGroups.flatMap((group, i) => {
  const start = gutGroups.slice(0, i).flat().length
  return group.map((_, j) => `M${19 + (start + j) * 2.1 + i * 3} 176v14`)
})

// Hold the first and last rows long enough to read. First compare five
// entries individually, then sweep through the remaining worksheet cells.
export function Gut({ progress }: { progress: number }) {
  const t = Math.max(0, Math.min(1, (progress - 0.32) / 0.57))
  const count = Math.min(5, Math.floor(progress / 0.06)) +
    Math.floor((readings.length - 5) * t * t * (3 - 2 * t))
  const start = Math.max(0, count - 5)
  const complete = count === readings.length
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Figure 3d, colon tissue in culture for 24 hours, and Figure 3f, mice dosed by mouth for seven days. All 129 measurements match across 18 groups."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <g textAnchor="middle">
        <text x="109" y="23" fontWeight="650">3d · Colon tissue</text>
        <text x="270" y="23" fontWeight="650">3f · Live mice</text>
        <text x="109" y="41" fontSize="13" fill="#645b69">24 h in culture</text>
        <text x="270" y="41" fontSize="13" fill="#645b69">7 days of dosing</text>
      </g>
      <path d="M18 50H342" stroke="#d4cdbc" />
      {readings.slice(start, start + 5).map((reading, i) => {
        const checked = start + i < count
        return (
          <g key={i} transform={`translate(0 ${69 + i * 22})`} fontFamily="IBM Plex Mono, monospace">
            {checked && <rect x="51" y="-15" width="291" height="20" fill="#e3f1e8" />}
            <text x="43" textAnchor="end" fill="#756d78" fontSize="12">{start + i + 1}</text>
            <text x="109" textAnchor="middle">{reading.toFixed(6)}</text>
            {checked && <text x="190" textAnchor="middle" fill={teal} fontWeight="700">=</text>}
            <text x="270" textAnchor="middle" fill={checked ? teal : undefined}>{reading.toFixed(6)}</text>
          </g>
        )
      })}
      <g strokeWidth="1.55">
        <path d={ticks.join('')} stroke="#d4cdbc" />
        <path d={ticks.slice(0, count).join('')} stroke={teal} />
      </g>
      <text x="18" y="220" fill={teal} fontWeight="650">
        {complete ? '129 identical measurements in 18 groups' : `${count} / 129 measurements matched`}
      </text>
    </svg>
  )
}
