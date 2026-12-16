// PMC10067939, Source Data_1/Fig s12.xlsx, Fig s12g, J4:M4.
// Nicotinic acid at 12.5 µM. Display rounded values only after checking
// full precision. Columns B:I are controls, J:AC cover five treated doses.
const row = [4.605496177664783, 4.569588316774495, 4.587542251558891, 4.578565284166693]
const average = (row[1] + row[2]) / 2
const mono = '"IBM Plex Mono", monospace'
const teal = '#007267'
const orange = '#c63916'
const muted = '#645b69'
const clamp = (v: number) => Math.max(0, Math.min(v, 1))
const squares = Array.from({ length: 70 }, (_, i) =>
  `M${19 + (i % 14) * 12} ${142 + Math.floor(i / 14) * 12}h9v9h-9Z`)

export function Midpoint({ progress }: { progress: number }) {
  const travel = clamp((progress - 0.08) / 0.23)
  const t = travel * travel * (3 - 2 * travel)
  const reveal = clamp((progress - 0.32) / 0.12)
  const count = Math.floor(70 * clamp((progress - 0.47) / 0.39))
  const controls = Math.floor(28 * clamp((progress - 0.47) / 0.39))
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Reading 4 equals the average of readings 2 and 3 in all 70 treated groups and none of the 28 controls. Example rounded to three decimals."
      fontFamily='"DM Sans", sans-serif' fontSize="14" fill="#21172a">
      <text x="18" y="23" fontWeight="700">Nicotinic acid</text>
      <text x="342" y="23" textAnchor="end" fill={muted} fontSize="13">Fig. S12g · rounded</text>
      {row.map((v, i) => (
        <g key={i} transform={`translate(${57 + 82 * i} 0)`} textAnchor="middle">
          <rect x="-38" y="34" width="76" height="45" rx="4" fill={i === 0 ? '#eeeae1' : i === 3 ? '#d8eee7' : '#ffe8d6'} />
          <text y="50" fontSize="12" fontWeight="600" fill={muted}>Reading {i + 1}</text>
          <text y="70" fontFamily={mono} fontWeight="600" fontSize="16"
            fill={i === 0 ? muted : i === 3 ? teal : orange}>{v.toFixed(3)}</text>
        </g>
      ))}
      <g textAnchor="middle" fontFamily={mono} fontSize="16">
        <g opacity={t}>
          <text x="28" y="111">(</text><text x="101" y="111">+</text>
          <text x="175" y="111">)</text><text x="205" y="111">÷ 2</text>
        </g>
        {[1, 2].map(i => (
          <text key={i} x={57 + i * 82 - t * (i === 1 ? 76 : 81)} y={70 + 41 * t}
            opacity={clamp(3 * t)} fill={orange} fontWeight="600">{row[i].toFixed(3)}</text>
        ))}
        <g opacity={reveal} fill={teal} fontWeight="600">
          <text x="251" y="111">=</text>
          <text x="303" y="111">{average.toFixed(3)}</text>
          <path d="M277 116h52" stroke={teal} strokeWidth="2" />
        </g>
      </g>
      <path d="M18 128H342" stroke="#d4cdbc" />
      <path d={squares.join('')} fill="#e5dfd4" />
      <path d={squares.slice(0, count).join('') || undefined} fill={teal} />
      <path d={squares.slice(0, 28).join('')} transform="translate(201 0) scale(.81 1)" fill="#e5dfd4" />
      <text x="216" y="190" fill={muted} fontSize="13">{controls === 28 ? 'No matches' : controls + ' checked'}</text>
      <g fontWeight="700">
        <text x="18" y="222" fill={teal}>Treated · {count} of 70</text>
        <text x="216" y="222" fill={muted}>Control · {controls === 28 ? 0 : '–'} of 28</text>
      </g>
    </svg>
  )
}
