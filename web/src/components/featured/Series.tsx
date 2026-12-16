import { recordings, scaled, series, type Trace } from './SeriesData'

export const seriesCatalog: Record<number, string> = {
  4660: 'PMC9259671',
  4708: 'PMC10322970',
  4742: 'PMC11911411',
  4725: 'PMC11126687',
  3415: 'PMC9361972',
  3261: 'PMC5826565',
  3316: 'PMC4297291',
  3305: 'PMC6883167',
  3356: 'PMC10066039',
  1162: 'PMC10086027',
  774: 'PMC9849227',
  3448: 'PMC6715656',
  3452: 'PMC10984943',
  3428: 'PMC7817668',
  3476: 'PMC7998027',
}

const teal = '#007267'
const orange = '#e74a23'
const muted = '#716878'

function ease(p: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (p - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

// PMC6883167, Fig 4d B4:AN28 = Fig 4e B6:AN30. Three wells per dose.
// Show the example pair first, then reveal all 39 matched columns.
const wells = Array.from({ length: 39 }, (_, i) =>
  `M${22 + i * 8 + Math.floor(i / 3)} 151v39`)

function Overlay({ data, p, showWells }: { data: Trace; p: number; showWells: boolean }) {
  const align = ease(p, 0.22, 0.62)
  const scan = ease(p, 0.62, 0.88)
  const expand = showWells ? ease(p, 0.53, 0.68) : 0
  const count = Math.floor(ease(p, 0.67, 0.88) * wells.length)
  const height = data.shift ? 100 * data.span / (data.span + data.shift) : 42
  const offset = (100 - height) * (1 - align)
  return (
    <>
      <g fontWeight="600">
        <path d="M20 47H38" stroke={teal} strokeWidth="3" />
        <text x="45" y="52">{data.a}</text>
        <path d="M182 47H200" stroke={orange} strokeWidth="3" />
        <text x="207" y="52">{data.b}{data.shift && align === 1 ? ' + ' + data.shiftLabel : ''}</text>
      </g>
      <g transform={`translate(0 ${26 * expand}) scale(1 ${1 - 0.42 * expand})`}>
        {[20, 100, 180, 260, 340].map(x => (
          <path key={x} d={`M${x} 64V168`} stroke="#dfd8cd" strokeDasharray="2 4" />
        ))}
        <path d="M20 115H340" stroke="#d4cdbc" opacity={1 - align} />
        {[teal, orange].map((color, i) => (
          <polyline key={color} points={data.points}
            transform={`translate(0 ${66 + i * offset}) scale(1 ${data.shift ? height / 100 : 1 - offset / 100})`}
            fill="none" stroke={color} strokeWidth={2 + (i ? 0 : 2.5 * align)}
            vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round"
            opacity={0.6 + 0.4 * ease(p, 0, 0.22)} />
        ))}
        {scan > 0 && scan < 1 && <path d={`M${20 + 320 * scan} 62v108`} stroke="#21172a" />}
      </g>
      {showWells && <g opacity={expand}>
        <text x="20" y="143" fill={muted} fontSize="13">39 wells × 25 time points</text>
        <text x="340" y="143" textAnchor="end" fontFamily="IBM Plex Mono, monospace" fill={teal}>{25 * count} / 975</text>
        <g strokeWidth="5.5" strokeDasharray="1.1 0.46">
          <path d={wells.join('')} stroke="#d4cdbc" />
          <path d={wells.slice(0, count).join('')} stroke={teal} />
        </g>
      </g>}
      <g fontSize="13" fill={muted} opacity={1 - expand}>
        <text x="20" y="186">{data.left}</text>
        <text x="340" y="186" textAnchor="end">{data.right}</text>
      </g>
    </>
  )
}

function Recordings({ data, progress }: { data: NonNullable<typeof recordings[number]>; progress: number }) {
  const { plots, title, result } = data
  const rowHeight = 164 / plots.length
  const common = plots.every(p => p.labels[0] === plots[0].labels[0] && p.labels[1] === plots[0].labels[1])
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${title}. ${plots.map(p => p.labels.join(' and ')).join('. ')}. ${result}.`}
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="18" y="24" fontWeight="650">{title}</text>
      {plots.map(({ labels, points }, i) => {
        const y = 34 + i * rowHeight
        const offset = 0.32 * i / plots.length
        const align = ease(progress, 0.1 + offset, 0.36 + offset) - ease(progress, 0.7, 0.91)
        const matched = progress >= 0.36 + offset
        const labelHeight = i === 0 || !common ? 18 : 0
        return (
          <g key={i} transform={`translate(0 ${y})`}>
            <path d="M18 0H342" stroke="#dfd8cd" />
            {labels.map((label, j) => {
              const color = j ? orange : teal
              const h = rowHeight - labelHeight - 10
              const x = j ? 209 - 94 * align : 21 + 94 * align
              return (
                <g key={j}>
                  {labelHeight > 0 && <text x={j ? 274 : 86} y="14" textAnchor="middle" fill={color}
                    fontWeight="600" fontSize="13">{label}</text>}
                  <g transform={`translate(${x} ${labelHeight + 4})`}>
                    {data.marks === 'dots' ? (
                      <path d={points.map(([cx, cy]) => `M${cx.toFixed(2)} ${(cy * h).toFixed(2)}h0.01`).join('')}
                        stroke={color} strokeWidth={j ? 2.5 : 2.5 + 2 * align} strokeLinecap="round" />
                    ) : (
                      <polyline points={points.map(([cx, cy]) => `${cx.toFixed(2)},${(cy * h).toFixed(2)}`).join(' ')}
                        stroke={color} strokeWidth={j ? 1.7 : 1.7 + 2.6 * align} fill="none" strokeLinejoin="round"
                        strokeLinecap="round" />
                    )}
                  </g>
                </g>
              )
            })}
            <text x="180" y={(rowHeight + labelHeight) / 2 + 5} fontWeight="700" fontSize="20"
              opacity={1 - ease(align, 0, 0.2)} textAnchor="middle" fill={matched ? teal : muted}>{matched ? '=' : '?'}</text>
          </g>
        )
      })}
      <path d="M18 199H342" stroke="#d4cdbc" />
      <text x="18" y="224" fill={teal} fontWeight="600">{progress < 0.65 ? 'Compare each pair of readings' : result}</text>
    </svg>
  )
}

function Scaled({ data, progress }: { data: NonNullable<typeof scaled[number]>; progress: number }) {
  const align = ease(progress, 0.2, 0.64)
  const scan = ease(progress, 0.64, 0.85)
  const { title, a, b, operation, result, tolerance, scales, plots } = data
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${title}. ${a} and ${b}. ${operation}. ${result}. ${tolerance}.`}
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="24" fontSize="15" fontWeight="650">{title}</text>
      <path d="M20 45h18" stroke={teal} strokeWidth="3" />
      <text x="45" y="50" fontWeight="600">{a}</text>
      <path d="M158 45h18" stroke={orange} strokeWidth="3" />
      <text x="183" y="50" fontWeight="600">{align === 1 ? data.scaledLabel : b}</text>
      {plots.map(({ label, last, low, high, lines }, i) => (
        <g key={label} transform={`translate(${20 + i * 172} 65)`}>
          <path d="M0 0V86H148" stroke="#d4cdbc" fill="none" />
          <path d="M0 43H148" stroke="#dfd8cd" strokeDasharray="2 4" />
          {lines.map((points, j) => {
            const factor = 1 + align * (scales[j] - 1)
            return (
              <polyline key={j} points={points} fill="none" stroke={j ? orange : teal}
                transform={`scale(${148 / last} ${86 / (high - low)}) translate(0 ${high}) scale(1 ${-factor})`}
                strokeWidth={j ? 1.65 : 2.5 + 2 * align} vectorEffect="non-scaling-stroke"
                strokeLinejoin="round" strokeLinecap="round" />
            )
          })}
          {scan > 0 && scan < 1 && <path d={`M${148 * scan} 0v86`} stroke="#21172a" />}
          <text x="74" y="106" textAnchor="middle" fontSize="13" fill={muted}>{label}</text>
        </g>
      ))}
      <path d="M20 183H340" stroke="#d4cdbc" />
      <path d="M20 183H340" stroke={teal} strokeWidth="2" pathLength="1"
        strokeDasharray="1" strokeDashoffset={1 - ease(progress, 0, 0.85)} />
      <text x="20" y="205" fontWeight="600" fill={scan === 1 ? teal : muted}>{scan === 1 ? result : operation}</text>
      <text x="20" y="225" fontSize="13" opacity={scan}>{tolerance}</text>
    </svg>
  )
}

export function Series({ id, progress }: { id: number; progress: number }) {
  const comparison = scaled[id]
  if (comparison) return <Scaled data={comparison} progress={progress} />
  const paired = recordings[id]
  if (paired) return <Recordings data={paired} progress={progress} />
  const data = series[id]
  if (!data) return null
  const { title, result } = data
  const question = data.shift ? `${data.b} + ${data.shiftLabel} · compare each reading` : 'Align the two recordings'
  const done = progress >= 0.88
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${title}. ${data.a} and ${data.b}. ${result}.`}
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="26" fontSize="15" fontWeight="650">{title}</text>
      <Overlay data={data} p={progress} showWells={id === 3305} />
      <path d="M20 199H340" stroke="#d4cdbc" />
      <path d="M20 199H340" stroke={teal} strokeWidth="2" pathLength="1"
        strokeDasharray="1" strokeDashoffset={1 - ease(progress, 0, 0.88)} />
      <text x="20" y="224" fill={done ? teal : muted} fontWeight="600">{done ? result : question}</text>
    </svg>
  )
}
