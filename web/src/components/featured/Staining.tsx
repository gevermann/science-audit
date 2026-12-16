// PMC10724067, MOESM11, Extended Data Fig 2c. Counts at or below 1,000
// and above 1,000, in column order A–O. F starts at MT19937 draw 1.
// These are observed block sizes, not predictions of the number of positive cells.
export const stainingBands = [
  [183293, 33036], [168586, 11650], [131702, 21840], [209494, 27193], [186710, 6169],
  [191343, 10932], [291430, 19345], [104859, 132], [132357, 1544], [150266, 452],
  [224043, 427], [215635, 7487], [136008, 3303], [191366, 43], [131244, 2490],
] as const

// First entry of each band in F. The same generator continues across the split.
const examples = [
  { cell: 'F2', draw: 0.8147236863931789, published: 815, scale: 1000, offset: 0 },
  { cell: 'F191345', draw: 0.5443791780014395, published: 54894, scale: 99000, offset: 1000 },
]
const total = stainingBands.reduce((n, [low, high]) => n + low + high, 0)
const tallest = Math.max(...stainingBands.map(([low, high]) => low + high))
const clamp = (n: number) => Math.max(0, Math.min(n, 1))
const number = (n: number) => n.toLocaleString('en-US')
const teal = '#007267'
const orange = '#cb3916'
const muted = '#716772'

export function Staining({ progress }: { progress: number }) {
  const scan = clamp((progress - 0.42) / 0.46) * stainingBands.length
  const matches = stainingBands.reduce((n, [low, high], i) =>
    n + Math.floor(clamp(scan - i) * (low + high)), 0)
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Seed 5489 reproduces all 2,794,379 cell staining intensities across 15 people after scaling and rounding separately in two bands."
      fontFamily='"DM Sans", sans-serif' fontSize="14" fill="#21172a">
      <text x="18" y="25" fontWeight="700">Seed 5489 · two scales</text>
      <text x="342" y="25" textAnchor="end" fill={muted}>Ext. Fig. 2c</text>
      <path d="M18 37H342" stroke="#d4cdbc" />
      <g fontWeight="600" fill={muted} fontSize="13">
        <text x="18" y="55">Scaled draw</text>
        <text x="236" y="55" textAnchor="end">Rounded</text>
        <text x="342" y="55" textAnchor="end">Published</text>
      </g>
      {examples.map(({ cell, draw, scale, offset, published }, i) => {
        const t = clamp((progress - i * 0.2) / 0.18)
        const value = Math.round(draw * scale + offset)
        return (
          <g key={cell} transform={`translate(0 ${78 + i * 24})`} fontFamily='"IBM Plex Mono", monospace'>
            <text x="18" fontSize="13">
              {offset ? offset + '+' : ''}{scale}×<tspan fill={orange}>{String(draw).slice(0, 6)}…</tspan>
            </text>
            <text x="236" textAnchor="end" fill={teal} opacity={t}>{number(value)}</text>
            <text x="257" textAnchor="middle" fill={teal} opacity={clamp(4 * t - 3)}>{value === published ? '=' : '≠'}</text>
            <text x="342" textAnchor="end">{number(published)}</text>
          </g>
        )
      })}
      {stainingBands.map(([low, high], i) => {
        const count = low + high
        const t = clamp(scan - i)
        const height = 56 * count / tallest
        return (
          <g key={i} transform={`translate(${18 + 22 * i} 174)`}>
            <rect width="16" y={-height} height={height} fill="#e3ded3" />
            <rect width="16" y={-height * t} height={height * t} fill={teal} />
            <text x="8" y="16" textAnchor="middle" fill={muted} fontSize="12">{String.fromCharCode(65 + i)}</text>
          </g>
        )
      })}
      <text x="18" y="219" fontWeight="700" fill={matches === total ? teal : '#21172a'}>
        {scan === 0 ? '15 people · one column each' : number(matches) + ' of ' + number(total) + ' values match'}
      </text>
    </svg>
  )
}
