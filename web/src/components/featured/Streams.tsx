const orange = '#cb3916'
const teal = '#007267'
const muted = '#716772'
const mono = '"IBM Plex Mono", monospace'
const clamp = (t: number) => Math.max(0, Math.min(1, t))

type Samples = readonly [number, number, number, number]

type Example = {
  generator: string
  source: string
  column: string
  firstRow: number
  offset: number
  scale: number
  decimals: number
  draws: Samples
  published: Samples
  // Matched and examined entries per block, in the audit output's order.
  blocks: [number, number][]
  result: string
  scope: string
}

const uniform5489: Samples = [0.8147236863931789, 0.9057919370756192, 0.12698681629350606, 0.9133758561390194]

// Four consecutive readings per example, independently checked against the
// source files. Each recipe applies to this block only. Totals cover the
// finding's full verification, including other blocks with different scales.
const examples: Partial<Record<number, Example>> = {
  // PMC11437077 MOESM8, Fig3d B16:B19, MATLAB randn draws 16001–16004.
  4049: {
    generator: 'MATLAB · seed 0', source: 'Fig. 3d · tension', column: 'B', firstRow: 16,
    offset: 2100, scale: 900, decimals: 3,
    draws: [0.9318176767169956, -1.180450993476322, 1.1751491638455143, -0.23443927573146986],
    published: [2938.636, 1037.594, 3157.634, 1889.005],
    blocks: [
      [40, 40], [34, 34], [46, 46], [44, 44], [31, 31], [36, 40],
      [31, 31], [38, 38], [43, 44], [45, 46], [27, 30], [46, 46],
      [42, 47], [35, 45], [44, 44], [40, 46], [28, 30], [39, 44],
      [39, 46], [42, 47], [43, 44], [42, 42], [43, 43], [43, 43],
      [45, 45], [28, 30], [48, 48], [43, 43], [34, 34], [46, 46],
      [44, 44], [36, 40], [38, 38],
    ],
    result: '1,303 of 1,359 values match',
    scope: 'Across 33 blocks with different scales',
  },
  // PMC10915158 MOESM9, Fig. 2f A2:A5, MT19937 uniform draws 1–4.
  3855: {
    generator: 'MT19937 · seed 5489', source: 'Fig. 2f', column: 'A', firstRow: 2,
    offset: 96, scale: 2.9, decimals: 5,
    draws: uniform5489,
    published: [98.36270, 98.62680, 96.36826, 98.64879],
    blocks: [
      [60, 60], [84, 84], [128, 128], [42, 42], [80, 80],
    ],
    result: '394 of 394 values match at five decimals',
    scope: '33 columns with separate scales and offsets',
  },
  // PMC12214963 MOESM7, Figure 3h B46:B49, MATLAB randn draws 1–4.
  4468: {
    generator: 'MATLAB · seed 0', source: 'Fig. 3h · force (N)', column: 'B', firstRow: 46,
    offset: -1, scale: 0.001, decimals: 5,
    draws: [0.5376671395460999, 1.8338850145950842, -2.258846861003651, 0.8621733203681184],
    published: [-0.99946, -0.99817, -1.00226, -0.99914],
    // B2:B35, B46:B90 and B101:B128. No model for the two gaps.
    blocks: [
      [34, 34], [0, 10], [45, 45], [0, 10], [28, 28],
    ],
    result: '107 readings match in three stretches',
    scope: '34, 45 and 28 readings · two gaps untested',
  },
  // PMC11144272 MOESM21, supp23.csv, first four LPIPS scores.
  4074: {
    generator: 'NumPy · seed 42', source: 'Fig. S23 · LPIPS', column: '', firstRow: 1,
    offset: 0.18, scale: 0.03, decimals: 9,
    draws: [0.4967141530112327, -0.13826430117118466, 0.6476885381006925, 1.5230298564080254],
    published: [0.194901425, 0.175852071, 0.199430656, 0.225690896],
    blocks: [
      [946, 1000], [960, 1000], [937, 1000], [982, 1000], [1000, 1000], [997, 1000],
      [988, 1000], [1000, 1000], [993, 1000], [998, 1000], [1000, 1000], [997, 1000],
      [924, 1000], [721, 1000], [1000, 1000], [1000, 1000], [1000, 1000], [1000, 1000],
      [996, 1000], [988, 1000], [1000, 1000], [949, 1000], [982, 1000], [1000, 1000],
      [998, 1000], [946, 1000], [902, 1000], [913, 1000],
    ],
    result: '27,117 of 28,000 scores match directly',
    scope: 'The other 883 match after a further shift',
  },
  // PMC10724067 MOESM11, Extended Data Fig 2c F2:F5, low block.
  4266: {
    generator: 'MT19937 · seed 5489', source: 'Ext. Fig. 2c', column: 'F', firstRow: 2,
    offset: 0, scale: 1000, decimals: 0,
    draws: uniform5489,
    published: [815, 906, 127, 913],
    blocks: [
      [216329, 216329], [180236, 180236], [153542, 153542], [236687, 236687], [192879, 192879], [202275, 202275],
      [310775, 310775], [104991, 104991], [133901, 133901], [150718, 150718], [224470, 224470], [223122, 223122],
      [139311, 139311], [191409, 191409], [133734, 133734],
    ],
    result: 'All 2,794,379 intensities match',
    scope: '15 columns · two scales split at 1,000',
  },
  // PMC11443074 MOESM11, Figure S7 K111:K114, normal draws 73–76.
  3872: {
    generator: 'NumPy · seed 42', source: 'Fig. S7b', column: 'K', firstRow: 111,
    offset: 20, scale: 10, decimals: 5,
    draws: [-0.03582603910995154, 1.5646436558140062, -2.6197451040897444, 0.8219025043752238],
    published: [19.64174, 35.64644, 6.19745, 28.21903],
    // J:L, rows 99–158, with exceptions at K113, K118 and K149.
    blocks: [
      [60, 60], [14, 14], [0, 1], [4, 4], [0, 1], [30, 30],
      [0, 1], [9, 9], [60, 60],
    ],
    result: '177 of 180 values match at five decimals',
    scope: 'Exceptions in K113, K118 and K149',
  },
}

function Coverage({ blocks, progress }: { blocks: Example['blocks']; progress: number }) {
  const total = blocks.reduce((sum, [, size]) => sum + size, 0)
  const scan = clamp((progress - 0.57) / 0.32)
  const gap = blocks.some(([n]) => !n) ? 0 : 2
  const unit = (324 - gap * (blocks.length - 1)) / total
  let offset = 0
  return (
    <g>
      {blocks.map(([matches, size], i) => {
        const x = 18 + offset * unit + i * gap
        const filled = Math.max(0, Math.min(matches, total * scan - offset))
        offset += size
        return (
          <g key={i}>
            <rect x={x} y="177" width={size * unit} height="10" fill="#d8d3c9" />
            <rect x={x} y="177" width={filled * unit} height="10" fill={teal} />
          </g>
        )
      })}
      {scan > 0 && scan < 1 && <path d={`M${18 + 324 * scan} 174v16`} stroke={orange} strokeWidth="2" />}
      {scan > 0 && scan < 1 && <text x="18" y="207" fontWeight="600">
        {Math.floor(total * scan).toLocaleString('en-US')} / {total.toLocaleString('en-US')} checked
      </text>}
    </g>
  )
}

function Replay({ example, progress }: { example: Example; progress: number }) {
  const { generator, source, column, firstRow, offset, scale, decimals, draws, published, result, scope } = example
  const clock = (progress - 0.04) / 0.135
  const current = Math.floor(clock)
  const draw = draws[current]
  const recipe = (offset ? offset + ' + ' : '') + scale + '×'
  const calculate = (value: number) => (offset + scale * value).toFixed(decimals)
  return (
    <g>
      <text x="18" y="24" fontWeight="700">{generator}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <g fontFamily={mono}>
        <text x="18" y="49">
          {recipe}<tspan fill={orange}>{draw === undefined ? 'draw' : String(draw).slice(0, 7) + '…'}</tspan>
        </text>
        <text x="318" y="49" textAnchor="end" fill={orange} fontWeight="600">
          {draw === undefined ? '→ round' : '→ ' + calculate(draw)}
        </text>
      </g>
      <path d="M18 61H342" stroke="#d4cdbc" />
      <g fill={muted} fontSize="13" fontWeight="600">
        <text x="18" y="79">{column ? 'Cell' : 'Score'}</text>
        <text x="110" y="79" textAnchor="middle">Published</text>
        <text x="232" y="79" textAnchor="middle">Calculated</text>
      </g>
      {published.map((value, i) => {
        const y = 100 + i * 21
        const travel = clamp((clock - i - 0.13) / 0.49)
        const reveal = clamp((clock - i - 0.46) / 0.25)
        const checked = clamp((clock - i - 0.7) / 0.18)
        const calculated = calculate(draws[i])
        const shown = value.toFixed(decimals)
        const matches = shown === calculated
        return (
          <g key={i} fontFamily={mono}>
            <text x="18" y={y} fill={muted}>{column}{firstRow + i}</text>
            <text x="110" y={y} textAnchor="middle">{shown}</text>
            {travel > 0 && travel < 1 && (
              <path d={`M311 45H327Q337 45 337 55V${y - 14}q0 10-10 10H289`}
                fill="none" stroke={orange} strokeWidth="2" pathLength="1"
                strokeDasharray="0.23 1" strokeDashoffset={0.23 - travel * 1.23} />
            )}
            <text x="232" y={y} textAnchor="middle" fill="#b9b2a8" opacity={1 - reveal}>—</text>
            <g fill={matches ? teal : orange} fontWeight="600">
              <text x={232 + 16 * (1 - reveal)} y={y} textAnchor="middle" opacity={reveal}>{calculated}</text>
              <text x="171" y={y + 1} fontSize="18" textAnchor="middle" opacity={checked}>
                {matches ? '=' : '≠'}
              </text>
            </g>
          </g>
        )
      })}
      <Coverage blocks={example.blocks} progress={progress} />
      {progress <= 0.57 && <text x="18" y="207" fontWeight="600">Four consecutive readings</text>}
      {progress >= 0.89 && <text x="18" y="207" fontWeight="700" fill={teal}>{result}</text>}
      <text x="18" y="227" fontSize="13" fill={muted}>
        {progress >= 0.57 ? scope : 'Scale each draw and round to the precision shown'}
      </text>
    </g>
  )
}

// PMC12095463 MOESM4, Fig3a D355:E754. Compare least-squares fits with
// experience groups and disagreement, then add NumPy seed-50 uniform draws.
const phases = [
  { label: 'AI', before: 13.5, after: 99.04 },
  { label: 'Explainable AI', before: 9.93, after: 99.19 },
]

function EyeTracking({ progress }: { progress: number }) {
  return (
    <g>
      <text x="18" y="25" fontWeight="700">Variation in fixation counts explained</text>
      <text x="18" y="46" fill={muted}>Fig. 3a · 400 observations per phase</text>
      {phases.map(({ label, before, after }, i) => {
        const t = clamp((progress - 0.1 - 0.34 * i) / 0.32)
        return (
          <g key={label} transform={`translate(18 ${71 + 62 * i})`}>
            <text fontWeight="600">{label}</text>
            {[before, after].map((value, j) => {
              const color = j ? teal : muted
              return (
                <g key={j} transform={`translate(0 ${8 + 17 * j})`}>
                  <rect width="250" height="10" fill="#eee9df" />
                  <rect width={2.5 * value * (j ? t * t * (3 - 2 * t) : 1)} height="10" fill={color} />
                  <text x="324" y="10" textAnchor="end" fill={color} fontFamily={mono} opacity={j ? t : 1}>
                    {value.toFixed(2)}%
                  </text>
                </g>
              )
            })}
          </g>
        )
      })}
      <path d="M18 181H342" stroke="#d4cdbc" />
      <path d="M18 198h14" stroke={muted} strokeWidth="8" />
      <text x="40" y="203">Experience and disagreement with AI</text>
      <path d="M18 219h14" stroke={teal} strokeWidth="8" />
      <text x="40" y="224" fontWeight="600">Same model + <tspan fill={orange}>seed 50</tspan> random draws</text>
    </g>
  )
}

export function Streams({ id, progress }: { id: number; progress: number }) {
  const example = examples[id]
  if (!example && id !== 4042) return null
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={example ? `${example.generator}. ${example.result}. ${example.scope}.`
        : 'Adding seed-50 draws increases explained variation in fixation counts from 13.50% to 99.04% with AI and from 9.93% to 99.19% with explainable AI.'}
      fontFamily='"DM Sans", sans-serif' fontSize="14" fill="#21172a">
      {example ? <Replay example={example} progress={progress} /> : <EyeTracking progress={progress} />}
    </svg>
  )
}
