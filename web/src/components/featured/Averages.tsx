// Each example is from the finding's original source workbook. The entire
// panel's result is stated separately from the selected row's comparison.
type Midpoint = {
  title: string
  source: string
  inputs: [string, string]
  cells: [string, string, string]
  value: string
  errorBar?: string
  result: string
}

const midpoints: Record<number, Midpoint> = {
  // PMC8169200, Extended Data Fig 5, Panel D. Both channels, rows 3–303.
  3454: {
    title: 'Red signal', source: 'Ext. Fig. 5d',
    inputs: ['1.441998', '1.477946'], cells: ['B3', 'C3', 'D3'], value: '1.459972',
    result: 'Both colors within 0.00003 at all 301 times',
  },
  // PMC6368552, Figure 2 C1520:F1525 and five adjacent blocks.
  3853: {
    title: 'Catalyst runs', source: 'Fig. 2c · row 1523',
    inputs: ['53.2', '57.0'], cells: ['Run 2', 'Run 1', 'Run 3'], value: '55.1', errorBar: '1.9',
    result: '34 of 36 sets follow the ± error bar rule',
  },
  // PMC8131593, Sup Fig 5 L5:O7, Q5:T7, L12:O14, Q12:T14.
  3267: {
    title: 'TNF-α · ng/mL', source: 'Supp. Fig. 5a',
    inputs: ['0.10412', '0.16230'], cells: ['L5', 'L6', 'L7'], value: '0.13321',
    result: '16 of 16 within 0.00001 across 5a and 5b',
  },
  // PMC11286534, Fig S10a S3:U502.
  3462: {
    title: 'Panc 04.03', source: 'Ext. Fig. 10a',
    inputs: ['193,120', '203,560'], cells: ['S4', 'T4', 'U4'], value: '198,340',
    result: '500 of 500 midpoints across five cell lines',
  },
  // PMC10382535, figure 4c G6:I11 and O6:Q11. Uncoated group.
  3363: {
    title: 'Uncoated · 10 μm', source: 'Fig. 4c',
    inputs: ['1,114,350', '1,533,825'], cells: ['O6', 'P6', 'Q6'], value: '1,324,087.5',
    result: '12 of 12 midpoints in two of four groups',
  },
  // PMC6754459, FigS4b S4:U18.
  3854: {
    title: 'Mosquito survival', source: 'Fig. S4b',
    inputs: ['98%', '100%'], cells: ['S8', 'T8', 'U8'], value: '99%',
    result: 'All 15 within 0.000006 percentage points',
  },
  // PMC10067939, Fig s12g K5:M5. Rounded after checking the full-precision values.
  3761: {
    title: 'Celastrol · rounded', source: 'Supp. Fig. 12g',
    inputs: ['0.99035', '1.01781'], cells: ['K5', 'L5', 'M5'], value: '1.00408',
    result: '70 of 70 treated sets match vs 0 of 28 controls',
  },
  // PMC11186790, fig2i C:E, G:I and K:M, rows 2–8.
  3762: {
    title: 'Heart', source: 'Fig. 2i',
    inputs: ['0.974844', '1.009704'], cells: ['C2', 'D2', 'E2'], value: '0.992274',
    result: '19 of 21 sets within 0.0000005',
  },
  // PMC6940392, Figure 6 F:H, J:L and N:P, rows 17–19.
  3274: {
    title: 'Butyrate · Iγ1', source: 'Fig. 6d',
    inputs: ['1.4541', '2.1715'], cells: ['G17', 'H17', 'F17'], value: '1.8128',
    result: '9 of 9 first entries are exact midpoints',
  },
  // PMC6702226, Fig5d I4:K9.
  3807: {
    title: 'IL-2 · pg/mL', source: 'Fig. 5d · lymph node',
    inputs: ['1,720', '1,800'], cells: ['I6', 'J6', 'K6'], value: '1,760',
    result: '6 of 6 lymph node IL-2 groups match',
  },
}

const orange = '#cb3916'
const teal = '#007267'
const muted = '#645b69'
const mono = 'IBM Plex Mono, monospace'
const rule = '#d4cdbc'

function ease(p: number, start: number, duration: number) {
  const t = Math.min(1, Math.max(0, (p - start) / duration))
  return t * t * (3 - 2 * t)
}

function MidpointScene({ item, progress }: { item: Midpoint; progress: number }) {
  const { title, source, cells, inputs, value, result } = item
  const travel = ease(progress, 0.1, 0.33)
  const reveal = ease(progress, 0.4, 0.16)
  const compare = ease(progress, 0.57, 0.21)
  const confirm = ease(progress, 0.76, 0.13)
  return (
    <g>
      <text x="18" y="25" fontWeight="650" fontSize="15">{title}</text>
      <text x="342" y="25" textAnchor="end" fill={muted}>{source}</text>
      <path d="M18 36H342 M18 196H342" stroke={rule} />
      <path d="M68 104H292 M180 94V114" stroke="#b8afa4" strokeWidth="1.5" />
      <g textAnchor="middle">
        {inputs.map((input, i) => {
          const x = i ? 292 : 68
          return (
            <g key={input}>
              <text x={x} y="58" fill={muted}>{cells[i]}</text>
              <text x={x} y="81" fontFamily={mono} fontSize="16">{input}</text>
              <circle cx={x} cy="104" r="4" />
              <path d={`M${x} 104H${x + (180 - x) * travel}`} stroke={orange} strokeWidth="2" />
              <circle cx={x + (180 - x) * travel} cy="104" r="5" fill={orange} />
              {item.errorBar && (
                <text x={i ? 236 : 124} y="125" fill={orange} opacity={travel}>{i ? '+' : '−'}{item.errorBar}</text>
              )}
            </g>
          )
        })}
        <text x="180" y="85" fill={orange} fontWeight="600">Halfway</text>
        <path d="M180 111V158" stroke={orange} strokeDasharray="3 4" opacity={compare} />
        <text x="93" y="151" fill={muted} opacity={1 - reveal + ease(compare, 0.92, 0.08)}>Average</text>
        <text x="267" y="151" fill={muted}>Reported · {cells[2]}</text>
        <g fontFamily={mono} fontSize="19" fontWeight="600">
          <text x="93" y="178" opacity={1 - reveal} fill={muted}>?</text>
          <text x={180 - 87 * compare} y={128 + 50 * compare} opacity={reveal}
            fill={confirm ? teal : orange} stroke="#fffcf4" strokeWidth="4" paintOrder="stroke">{value}</text>
          <text x="267" y="178" fill={confirm ? teal : undefined}>{value}</text>
        </g>
        <circle cx="180" cy="171" r={13 * confirm} fill={teal} />
        <path d="M174 168H186 M174 174H186" stroke="#fffcf4" strokeWidth="2" opacity={confirm} />
      </g>
      <text x="18" y="222" fontWeight="600" fill={teal} opacity={confirm}>{result}</text>
      <text x="18" y="222" fill={muted} opacity={1 - ease(progress, 0.65, 0.1)}>Compare the average with {cells[2]}</text>
    </g>
  )
}

type Comparison = {
  title: string
  headers: [string, string, string]
  rows: [string, string, string][]
  result: string
}

const comparisons: Record<number, Comparison> = {
  // PMC7611962, Remote Fig 2 Extended Data 4, F3:G13. Display rounded to 2 places.
  1347: {
    title: 'Fig. 2G · Cell counts, rounded',
    headers: ['CA1 (F)', 'Formula', 'ACC (G)'],
    rows: [
      ['67,325.85', 'F3 ÷ 3', '22,441.95'],
      ['57,664.36', 'F4 ÷ 3', '19,221.45'],
      ['59,150.98', 'F5 ÷ 3', '19,716.99'],
      ['89,319.48', 'F6 ÷ 3', '29,773.16'],
    ],
    result: 'All 9 ACC values equal the CA1 count ÷ 3',
  },
  // PMC6277446, Figure 4D C:AG, rows 32–41, selected days.
  3916: {
    title: 'Fig. 4d · Tumor volumes, columns C and AG',
    headers: ['Vehicle', 'Shift', 'Lovastatin'],
    rows: [
      ['300.124', '+5', '305.124'],
      ['500.124', '+5', '505.124'],
      ['1487.397', '−95', '1392.397'],
      ['1851.397', '−195', '1656.397'],
    ],
    result: 'Six shifts recur in 79 of 100 pairs',
  },
  // PMC9588060, Fig.5c C3/E3/F5 vs Fig.4e N17/E14 and Fig.1d G7.
  4130: {
    title: 'Fig. 5c · Collagen in control samples',
    headers: ['Control', 'Also in', 'Treatment'],
    rows: [
      ['13.221%', 'Fig. 4e', 'Ate-Grab'],
      ['8.647%', 'Fig. 4e', 'VEGF-Grab'],
      ['58.375%', 'Fig. 1d', 'Gemcitabine'],
    ],
    result: '62 distinct values in Fig. 5c recur elsewhere',
  },
}

function TableScene({ item, progress }: { item: Comparison; progress: number }) {
  const centers = [68, 166, 276]
  return (
    <>
      <text x="18" y="25" fontWeight="650">{item.title}</text>
      <rect x="18" y="40" width="324" height="28" fill="#eee9df" />
      <g textAnchor="middle">
        {item.headers.map((label, i) => <text key={label} x={centers[i]} y="59" fill={muted}>{label}</text>)}
        {item.rows.map(([first, action, last], i) => {
          const start = 0.04 + i * 0.68 / item.rows.length
          const travel = ease(progress, start, 0.15)
          const match = ease(progress, start + 0.12, 0.1)
          const y = 68 + (i + 0.5) * 128 / item.rows.length + 5
          return (
            <g key={first}>
              <rect x="18" width={324 * travel} y={y - 18} height="26" fill="#ffdbbd" opacity={1 - match} />
              <text x={centers[0]} y={y} fontFamily={mono}>{first}</text>
              <text x={centers[1]} y={y} fill={muted} opacity={1 - travel}>?</text>
              <text x={centers[1]} y={y} fill={orange} fontWeight="600" opacity={travel}>{action}</text>
              <text x={centers[2]} y={y} fontFamily={mono} fill={match ? teal : '#21172a'}>{last}</text>
              <path d={`M221 ${y + 6}h110`} stroke={teal} pathLength="1" strokeDasharray="1" strokeDashoffset={1 - match} />
            </g>
          )
        })}
      </g>
      <path d="M18 197H342" stroke={rule} />
      <text x="18" y="222" fill={teal} fontWeight="600" opacity={ease(progress, 0.78, 0.12)}>{item.result}</text>
    </>
  )
}

// PMC6728375, Fig. 6a, HYA 100 μM. PDF p. 9 vs Figure 6 B15:E15 and B15:I15.
const errors = [13.6649, 7.4961, 13.6898]
function ErrorBars({ progress }: { progress: number }) {
  const match = ease(progress, 0.69, 0.16)
  return (
    <>
      <text x="18" y="25" fontWeight="650">Fig. 6a · Standard error at 100 μM HYA</text>
      <path d="M18 38H342 M18 194H342" stroke={rule} />
      {[0, 1].map(i => (
        <path key={i} d={`M${196 + (i ? 1 : -1) * errors[0] * 5} 65v112`}
          stroke={teal} strokeDasharray="3 3" opacity={match} />
      ))}
      {['Published', '8 columns', '4 columns'].map((label, i) => {
        const draw = i === 0 ? 1 : ease(progress, i === 1 ? 0.1 : 0.4, 0.28)
        const span = errors[i] * 5 * draw
        const color = i === 1 ? orange : teal
        return (
          <g key={label} transform={`translate(0 ${65 + i * 49})`}>
            <text x="18" y="5">{label}</text>
            <path d="M119 0H273" stroke={rule} />
            <path d={`M${196 - span} -8v16m0 -8h${2 * span}m0 -8v16`} stroke={color} strokeWidth="2.5" />
            <circle cx="196" r="4.5" fill={color} />
            <text x="342" y="5" textAnchor="end" fill={color} fontFamily={mono} fontWeight="600" opacity={draw}>{errors[i].toFixed(2)}</text>
          </g>
        )
      })}
      <text x="18" y="221" fill={teal} fontWeight="600" opacity={match}>4 columns fit all 10 bars tested in 6a and 6b</text>
    </>
  )
}

// PMC7052193, Figures 1b (Sal A) and 1c, rows 4–11. Each offset is
// the third entry minus the mean of the first two, in worksheet order.
const offsets = [0.568, 0.246, 0.788, 0.326, 0.149, 0.568, 0.952, 0.538]
function Offsets({ progress }: { progress: number }) {
  return (
    <>
      <text x="18" y="25" fontWeight="650">Reading 3 minus the mean of 1 and 2</text>
      <path d="M18 38H342 M18 195H342" stroke={rule} />
      <text x="18" y="61">Fig. 1b</text>
      <text x="18" y="79" fill={muted}>Sal A</text>
      <text x="18" y="147">Fig. 1c</text>
      <text x="18" y="165" fill={muted}>3 series</text>
      {offsets.map((offset, i) => {
        const x = 86 + i * 33
        const draw = ease(progress, 0.04 + i * 0.08, 0.16)
        const height = offset * 55
        return (
          <g key={i}>
            <rect x={x} y={106 - height} width="22" height={height} fill={orange} />
            {[0, 1, 2].map(k => (
              <rect key={k} x={x + 8 * k} y="130" width="6" height={height * draw} fill={teal} />
            ))}
            <text x={x + 11} y="122" textAnchor="middle" fontSize="12" fontFamily={mono}>{offset.toFixed(3).slice(1)}</text>
          </g>
        )
      })}
      <text x="18" y="221" fill={teal} fontWeight="600" opacity={ease(progress, 0.78, 0.12)}>The same 8 adjustments in the same order</text>
    </>
  )
}

export function Averages({ id, progress }: { id: number; progress: number }) {
  const midpoint = midpoints[id]
  const comparison = comparisons[id]
  const label = midpoint
    ? `${midpoint.title}. ${midpoint.inputs.join(' and ')} average to ${midpoint.value}, matching ${midpoint.cells[2]}. ${midpoint.result}.`
    : comparison
      ? `${comparison.title}. ${comparison.result}.`
      : id === 3297
        ? 'The published standard error of 13.66 is close to 13.69 using four columns. Eight columns give 7.50.'
        : 'All three Figure 1c series repeat the eight adjustments to the third reading in Figure 1b.'
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img" aria-label={label}
      fill="#21172a" fontFamily="DM Sans, sans-serif" fontSize="14">
      {midpoint && <MidpointScene item={midpoint} progress={progress} />}
      {comparison && <TableScene item={comparison} progress={progress} />}
      {id === 3297 && <ErrorBars progress={progress} />}
      {id === 3808 && <Offsets progress={progress} />}
    </svg>
  )
}
