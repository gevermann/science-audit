import {
  conversionEnd, durability, filmLines, films, recordings, scaled, segments, series, stationary, type Trace,
} from './SeriesData'

export const seriesCatalog: Record<number, string> = {
  4748: 'PMC12089319',
  4641: 'PMC10356781',
  4573: 'PMC11696154',
  4739: 'PMC11081512',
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

const shiftedCount = segments.reduce((sum, segment) => sum + segment.count, 0)

function Coherence({ progress }: { progress: number }) {
  const stage = progress < 0.33 ? 0 : progress < 0.59 ? 1 : progress < 0.82 ? 2 : 3
  const steps = [
    ['Female NCL0243 · add 0.10 to 14 values', 'Move the segment 11 frequency bins left'],
    ['Female NCL0246 · add 0.07 to 22 values', 'Move the segment 17 frequency bins right'],
    ['Four shorter segments · 14 more values', 'Add a constant to each at the same frequencies'],
    [`${shiftedCount} of 101 match within 10⁻¹⁵ after shifts`, '36 at different frequencies, 14 at the same ones'],
  ]
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Supp. Fig. 4Ai. Six stationary coherence segments from three female rats match 50 of the male rat’s 101 values within 10⁻¹⁵ after adding constants. Two segments also shift in frequency."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="22" fontWeight="650">Supp. Fig. 4Ai · Stationary coherence</text>
      <path d="M20 40h18" stroke={teal} strokeWidth="4" />
      <text x="45" y="45">Male NCL0248</text>
      <path d="M164 40h18" stroke={orange} strokeWidth="3" />
      <text x="189" y="45">Female rats’ traces</text>
      <g stroke="#dfd8cd" strokeDasharray="2 4">
        {[20, 100, 180, 260, 340].map(x => <path key={x} d={`M${x} 55v101`} />)}
      </g>
      <g fill="none" strokeLinejoin="round" strokeLinecap="round">
        <polyline points={stationary} stroke={teal} strokeWidth="5" />
        {segments.map(({ points, dx, dy }, i) => {
          const start = [0.09, 0.38, 0.63][Math.min(i, 2)]
          const align = ease(progress, start, start + 0.18)
          return <polyline key={i} points={points} stroke={orange} strokeWidth="2.5"
            opacity={ease(progress, start - 0.09, start)}
            transform={`translate(${dx * align} ${dy * align})`} />
        })}
      </g>
      <text x="180" y="142" textAnchor="middle" fontWeight="600" opacity={ease(progress, 0.81, 0.88)}>
        Six segments from three female rats
      </text>
      <g fontSize="13" fill={muted}>
        <text x="20" y="174">0.98 Hz</text>
        <text x="340" y="174" textAnchor="end">49.80 Hz</text>
      </g>
      <path d="M20 184H340" stroke="#d4cdbc" />
      <text x="20" y="205" fontWeight="600" fill={stage === 3 ? teal : undefined}>{steps[stage][0]}</text>
      <text x="20" y="225" fontSize="13">{steps[stage][1]}</text>
    </svg>
  )
}

const filmMatches = films.filter(row => row.match).length

function Resistance({ progress }: { progress: number }) {
  const index = Math.round(ease(progress, 0.08, 0.85) * (films.length - 1))
  const row = films[index]
  const done = index === films.length - 1
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Heating resistance on a log scale. The transferred 8-cycle film in Fig. 4d and the as-grown 10-cycle film in Supp. Fig. 17a match at 15 of 26 temperatures, including all nine from 82 to 120 °C. Eleven readings differ."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="22" fontWeight="650">Heating · Sheet resistance (Ω/□, log scale)</text>
      <g fontSize="13" fontWeight="600">
        <path d="M20 40h14" stroke={teal} strokeWidth="4" />
        <text x="40" y="45">4d · Transferred</text>
        <path d="M159 40h14" stroke={orange} strokeWidth="3" />
        <text x="179" y="45">S17a · As-grown, 10 cycles</text>
      </g>
      <path d="M20 61H340M20 103H340M20 145H340" stroke="#dfd8cd" strokeDasharray="2 4" />
      {filmLines.map((points, i) => (
        <polyline key={i} points={points} fill="none" stroke={i ? orange : teal} strokeWidth={i ? 2 : 4.5}
          strokeLinejoin="round" strokeLinecap="round" />
      ))}
      <path d={`M${row.x} 56V152`} stroke="#21172a" />
      {films.map(({ x, match }, i) => (
        <g key={i} transform={`translate(${x} 160)`}>
          {i > index ? <circle r="2" fill="#d4cdbc" /> : match ? <circle r="2.9" fill={teal} /> :
            <path d="M-2.5 -2.5L2.5 2.5M-2.5 2.5L2.5 -2.5" stroke="#21172a" strokeWidth="1.6" />}
        </g>
      ))}
      <g fontSize="13" fill={muted}>
        <text x="20" y="181">25 °C</text>
        <text x={films[17].x} y="181" textAnchor="middle">82 °C</text>
        <text x="340" y="181" textAnchor="end">120 °C</text>
      </g>
      <text x="20" y="204" fontFamily="IBM Plex Mono, monospace">
        {row.temperature} °C<tspan x="110" fill={teal}>{row.transferred}</tspan>
        <tspan x="196">{row.match ? '=' : '≠'}</tspan><tspan x="223">{row.grown}</tspan>
      </text>
      <g fontWeight="600">
        <text x="20" y="226" fill={teal}>● {done ? `${filmMatches} of ${films.length} match exactly` : 'Same reading'}</text>
        <text x="340" y="226" textAnchor="end">× {done ? `${films.length - filmMatches} differ` : 'Different readings'}</text>
      </g>
    </svg>
  )
}

function Durability({ progress }: { progress: number }) {
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Fig. 1d. In reading order, all 21 powder conversion readings at 779–919 h are one percentage point below those at 636–765 h. All 21 shaped catalyst selectivities at 5–63 h are two points below powder at 6–126 h. The last 12 conversion steps in the workbook each drop 0.0152 percentage points."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="21" fontWeight="650">Fig. 1d · Catalyst source data</text>
      <text x="340" y="21" textAnchor="end" fill={muted} fontSize="13">In reading order</text>
      {durability.map(({ title, labels, lines, firstY, rise, example, result }, i) => {
        const phase = progress - 0.34 * i
        const align = ease(phase, 0.16, 0.30) - ease(phase, 0.39, 0.50)
        const showFirst = phase >= 0 && phase < 0.30
        return (
          <g key={title} transform={`translate(0 ${42 + 88 * i})`}>
            <text x="20" fontWeight="600">{title}</text>
            {showFirst && <text x="340" textAnchor="end" fontSize="13" fontFamily="IBM Plex Mono, monospace">
              {example}
            </text>}
            {phase >= 0.30 && <text x="340" textAnchor="end" fill={teal} fontWeight="600">{result}</text>}
            {lines.map((points, j) => {
              const color = j ? orange : teal
              return (
                <g key={j}>
                  <g transform={`translate(${j ? 188 : 20} 14)`}>
                    <path d="M0 0h14" stroke={color} strokeWidth="3" />
                    <text x="20" y="4" fontSize="13">{labels[j]}</text>
                  </g>
                  <g transform={`translate(0 ${27 - j * rise * align})`}>
                    <polyline points={points} stroke={color} strokeWidth={j ? 2 : 2.5 + 2.5 * align}
                      fill="none" strokeLinejoin="round" strokeLinecap="round" />
                    {showFirst && <circle cx="20" cy={firstY[j]} r="3" fill={color} />}
                  </g>
                </g>
              )
            })}
          </g>
        )
      })}
      <path d="M20 211H340" stroke="#d4cdbc" />
      <text x="20" y="229" fontSize="13" opacity={ease(progress, 0.79, 0.87)}>
        Conversion ends with {conversionEnd.steps} drops of {conversionEnd.drop} points
      </text>
    </svg>
  )
}

export function Series({ id, progress }: { id: number; progress: number }) {
  if (id === 4748) return <Durability progress={progress} />
  if (id === 4641) return <Coherence progress={progress} />
  if (id === 4573) return <Resistance progress={progress} />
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
