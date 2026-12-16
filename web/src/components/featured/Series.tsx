import { series, type Table, type Trace } from './SeriesData'

const teal = '#007267'
const orange = '#e74a23'
const muted = '#716878'
const mono = 'IBM Plex Mono, monospace'

function ease(p: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (p - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

function Rows({ data, p }: { data: Table; p: number }) {
  return (
    <>
      <g fontWeight="600" fontSize="13">
        <text x="20" y="52" fill={muted}>{data.field}</text>
        <text x="130" y="52" textAnchor="middle">{data.a}</text>
        <text x="276" y="52" textAnchor="middle">{data.b}</text>
      </g>
      <path d="M20 62H340" stroke="#d4cdbc" />
      {data.rows.map(([label, value], i) => {
        const sweep = ease(p, 0.05 + i * 0.145, 0.24 + i * 0.145)
        const checked = ease(sweep, 0.72, 1)
        return (
          <g key={label} transform={`translate(0 ${80 + i * 25})`}>
            <rect x="73" y="-16" width={260 * sweep} height="21" rx="3" fill="#dff1e9" />
            <text x="20" fill={muted} fontSize="13">{label}</text>
            <g fontFamily={mono} fontSize="14" textAnchor="middle">
              <text x="130">{value}</text>
              <text x="276" fill={checked === 1 ? teal : '#514855'}>{value}</text>
              <text x="203" opacity={checked} fontWeight="600" fill={teal}>=</text>
            </g>
          </g>
        )
      })}
    </>
  )
}

function Overlay({ data, p }: { data: Trace; p: number }) {
  const align = ease(p, 0.22, 0.62)
  const scan = ease(p, 0.62, 0.88)
  const height = data.shift ? 100 * data.span / (data.span + data.shift) : 42
  const offset = (100 - height) * (1 - align)
  return (
    <>
      <g fontWeight="600">
        <path d="M20 47H38" stroke={teal} strokeWidth="3" />
        <text x="45" y="52">{data.a}</text>
        <path d="M182 47H200" stroke={orange} strokeWidth="3" />
        <text x="207" y="52">{data.b}{data.shift && align === 1 ? ' + ' + data.shift : ''}</text>
      </g>
      {[20, 100, 180, 260, 340].map(x => (
        <path key={x} d={`M${x} 64V168`} stroke="#dfd8cd" strokeDasharray="2 4" />
      ))}
      <path d="M20 115H340" stroke="#d4cdbc" opacity={1 - align} />
      {[teal, orange].map((color, i) => (
        <polyline key={color} points={data.points}
          transform={`translate(0 ${66 + i * offset}) scale(1 ${1 - offset / 100})`}
          fill="none" stroke={color} strokeWidth={2 + (i ? 0 : 2.5 * align)}
          vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round"
          opacity={0.6 + 0.4 * ease(p, 0, 0.22)} />
      ))}
      {scan > 0 && scan < 1 && <path d={`M${20 + 320 * scan} 62v108`} stroke="#21172a" />}
      <g fontSize="13" fill={muted}>
        <text x="20" y="186">{data.left}</text>
        <text x="340" y="186" textAnchor="end">{data.right}</text>
      </g>
    </>
  )
}

// PMC6327034 · Figure 3, R38:W38 vs S69:X69. Approximate bars measured in the audit
// from the raster on PDF page 6. Both groups share the same six source values.
function Bars({ p }: { p: number }) {
  const mean = 1.97225
  const draw = ease(p, 0.02, 0.36)
  const reveal = ease(p, 0.38, 0.78)
  return (
    <>
      <text x="20" y="48" fill={muted} fontSize="13">Relative protein level after UAS03</text>
      {[1.947, 1.41].map((level, i) => (
        <g key={level} transform={`translate(0 ${71 + i * 69})`}>
          <text x="20" fontWeight="600">{i ? 'Fig. 3f · Oral dosing' : 'Fig. 3d · Explants'}</text>
          <text x="20" y="21">Source</text>
          <text x="20" y="42">Graph</text>
          <rect x="85" y="10" width={90 * mean * draw} height="11" fill={teal} />
          <rect x="85" y="31" width={90 * level * reveal} height="11" fill={orange} />
          <g fontFamily={mono} fontSize="14">
            <text x={94 + 90 * mean} y="21" opacity={draw}>{mean.toFixed(3)}</text>
            <text x={94 + 90 * level} y="42" opacity={reveal}>≈{level.toFixed(2)}</text>
          </g>
        </g>
      ))}
    </>
  )
}

export function Series({ id, progress }: { id: number; progress: number }) {
  const data = series[id]
  if (!data && id !== 3268) return null
  const title = data?.title ?? 'NQO1 · Source means and plotted bars'
  const result = data?.result ?? 'The same mean, two different bar heights'
  const question = !data ? 'Do the bars agree with the means?'
    : 'rows' in data ? 'Compare the values row by row'
    : data.shift ? 'Shift the VH5 scan up by 14' : 'Align the two recordings'
  const done = progress >= 0.88
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={data ? `${title}. ${data.a} and ${data.b}. ${result}.` :
        'Both NQO1 source means are 1.972. The plotted bars are about 1.95 and 1.41.'}
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="26" fontSize="15" fontWeight="650">{title}</text>
      {!data ? <Bars p={progress} /> : 'rows' in data
        ? <Rows data={data} p={progress} />
        : <Overlay data={data} p={progress} />}
      <path d="M20 199H340" stroke="#d4cdbc" />
      <path d="M20 199H340" stroke={teal} strokeWidth="2" pathLength="1"
        strokeDasharray="1" strokeDashoffset={1 - ease(progress, 0, 0.88)} />
      <text x="20" y="224" fill={done ? teal : muted} fontWeight="600">{done ? result : question}</text>
    </svg>
  )
}
