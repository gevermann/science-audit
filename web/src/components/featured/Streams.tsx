export const streamsCatalog: Record<number, string> = {
  4049: 'PMC11437077',
  3855: 'PMC10915158',
  4468: 'PMC12214963',
  4074: 'PMC11144272',
  3872: 'PMC11443074',
  4519: 'PMC5698486',
  4614: 'PMC11329676',
  4615: 'PMC12571087',
  4736: 'PMC9622911',
  4737: 'PMC9556596',
  4624: 'PMC11445562',
  4658: 'PMC12540712',
  4620: 'PMC12246429',
  4691: 'PMC13597485',
  4634: 'PMC11718251',
}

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

function matchedBlocks(sizes: number[]): Example['blocks'] {
  return sizes.map(size => [size, size])
}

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
  // PMC5698486 41467_2017_1587_MOESM4_ESM.xlsx, acetate H4 (s) B8:B11,
  // MT19937 uniform draws 6–9. B3:B7 fit the offset and scale.
  4519: {
    generator: 'MT19937 · seed 5489', source: 'Data 2 · acetate (ppm)', column: 'B', firstRow: 8,
    offset: 1.923, scale: 0.007, decimals: 8,
    draws: [0.09754040499940952, 0.2784982188670484, 0.5468815192049838, 0.9575068354342976],
    published: [1.923682782835, 1.92494948753207, 1.92682817063443, 1.92970254784804],
    // Observed shifts only. Data 2 B3:B42 (mixtures), Data 3 (MOESM5) C2:C121 (urine).
    blocks: matchedBlocks([...Array(46).fill(40), ...Array(18).fill(120)]),
    result: '4,000 shifts match across 64 columns',
    scope: '320 used to fit · 3,680 within 2 × 10⁻¹⁴ ppm',
  },
  // PMC11329676 41467_2024_51096_MOESM18_ESM.zip, Source Data/Source Data.xlsx,
  // Fig3 B60:B63 (CTL+IgG), R set.seed(42) runif draws 2684–2687.
  4614: {
    generator: 'R · seed 42', source: 'Fig. 3F · Ki67+ cells (%)', column: 'B', firstRow: 60,
    offset: 39, scale: 8, decimals: 8,
    draws: [0.6993049883749336, 0.061733939219266176, 0.7648492318112403, 0.24521273211576045],
    published: [44.5944399069995, 39.4938715137541, 45.1187938544899, 40.9617018569261],
    // Full workbook sweep in sheet, column and row order, including the
    // 36 blocks beyond the initial verification script's 68.
    blocks: matchedBlocks([
      ...Array(46).fill(8), // Fig2, Fig3, Fig6
      40, 41, 40, 41, 40, 41, 40, 41, // Fig7
      ...Array(6).fill(8), // Fig9
      8, 6, 6, 11, 6, 6, 7, 6, 6, 6, 6, 6, 6, 6, 6, 8, 8, 8, 11, 11, 11, 7, 7, 7, // Figs1
      ...Array(20).fill(8), // Figs5, Figs6, Figs8
    ]),
    result: '1,076 values match within 0.000000005',
    scope: '104 blocks with separate scales across 9 sheets',
  },
  // PMC12571087 sciadv.adx5951_data_s1_to_s4.zip, adx5951_data_s4.xlsx,
  // Fig. 1I A4:A7 (control), R set.seed(1234) rnorm draws 1–4.
  4615: {
    generator: 'R rnorm · seed 1234', source: 'Fig. 1I · control (mg)', column: 'A', firstRow: 4,
    offset: 1.2525, scale: 0.25, decimals: 2,
    draws: [-1.2070657493854209, 0.27742924211066, 1.084441176683056, -2.3456977026293493],
    published: [0.95, 1.32, 1.52, 0.67],
    // A4:A73, B4:B74 and C4:C78 use draws 1–70, 71–141 and 142–216
    // with offsets of 1.2525, 0.9525 and 0.8025 mg respectively.
    blocks: matchedBlocks([70, 71, 75]),
    result: '216 of 216 larval weights match',
    scope: 'First 3 groups · different offsets · nearest 0.01 mg',
  },
  // PMC9622911 41467_2022_33986_MOESM4_ESM.xlsx, Fig.1 N6:N9,
  // MATLAB rng(0) randn draws 1–4 (predocked control).
  4736: {
    generator: 'MATLAB · seed 0', source: 'Fig. 1e · predocked control', column: 'N', firstRow: 6,
    offset: 17.4, scale: 2.2, decimals: 2,
    draws: [0.5376671395460999, 1.8338850145950842, -2.258846861003651, 0.8621733203681184],
    published: [18.58, 21.43, 12.43, 19.30],
    // N6:N20 and O6:O20 use draws 1–15 and 16–30. Q6:Q17 uses 494–505
    // in the newcomer knockdown table only (the Fig. 1f dots differ).
    // SEMs F8:F22, I8:I22 and K8:K22 use draws 53–67, 55–69 and 128–142.
    blocks: matchedBlocks([15, 15, 12, 15, 15, 15]),
    result: 'All 30 control and knockdown values match',
    scope: '12 more in the newcomer table · 45 standard errors',
  },
  // PMC9556596 41467_2022_33727_MOESM13_ESM.xlsx, fig1 e J23:J26,
  // MT19937(5489) uniform draws 4–7 (loose groups, cable fraction).
  4737: {
    generator: 'MT19937 · seed 5489', source: 'Fig. 1e · cable intensity', column: 'J', firstRow: 23,
    offset: 0.38, scale: 0.08, decimals: 9,
    draws: [0.9133758561390194, 0.6323592462254095, 0.09754040499940952, 0.2784982188670484],
    published: [0.453070068491122, 0.430588739698033, 0.387803232399953, 0.402279857509364],
    // Rows 10–19 are unmatched in each group. Loose J20:J51 and J52:J111
    // use draws 1–32 and 33–92. Balanced cables I20:I49 and I50:I102 use
    // 93–122 and 123–175 except I100. Tight protrusions O20:O113 use
    // 476–569, leaving O114 unmatched.
    blocks: [
      [0, 10], [32, 32], [60, 60],
      [0, 10], [30, 30], [50, 50], [0, 1], [2, 2],
      [0, 10], [94, 94], [0, 1],
    ],
    result: 'Loose groups · 92 of 102 cable values match',
    scope: 'Cables and protrusions · 268 of 300 within 7 × 10⁻¹⁶',
  },
  // PMC11445562 41467_2024_52961_MOESM4_ESM.zip, Source Data.xlsx,
  // Fig 2I A2:A5 (resonance wavelength), MATLAB rng(0) rand draws 1001–1004.
  4624: {
    generator: 'MATLAB · seed 0', source: 'Fig. 2I · wavelength (nm)', column: 'A', firstRow: 2,
    offset: 518.5, scale: 6.65, decimals: 5,
    draws: [0.6311887342690112, 0.355073651878849, 0.9970032716066477, 0.22417149898312716],
    published: [522.69741, 520.86124, 525.13007, 519.99074],
    // Fig 2I A2:C51 starts at draws 1001, 1151 and 1601. Fig 3C B2:B366
    // adds 4 × draws 5570–5770 and 6173–6336 to a fitted trend.
    // Count readings in complete randn groups of ten only. Fig 4A A2:J11
    // uses draws 31–40, 161–180, 61–130. Fig 4B A2:C11 uses 131–160,
    // 4C A4:S13 (blank I) uses 1–120 and 131–190, 5B A7:BH16 uses 11–610.
    blocks: [[150, 150], [365, 365], [90, 100], [30, 30], [130, 180], [440, 600]],
    result: '150 chip values and 69 of 91 sets of 10 match',
    scope: '365 points fit within 0.0000054 after detrending',
  },
  // PMC12540712 41467_2025_64380_MOESM8_ESM.xlsx, Fig 2h B2:B5
  // (siGL2), NumPy RandomState(42) standard normal draws 1–4.
  4658: {
    generator: 'NumPy · seed 42', source: 'Fig. 2H · control EdU', column: 'B', firstRow: 2,
    offset: 1, scale: 0.2, decimals: 6,
    draws: [0.4967141530112327, -0.13826430117118466, 0.6476885381006925, 1.5230298564080254],
    published: [1.099343, 0.972347, 1.129538, 1.304606],
    // B2:D101 uses draws 1–100, 601–700 and 201–300 respectively.
    blocks: [
      [20, 20], [0, 1], [50, 50], [0, 1], [5, 5], [0, 1], [13, 13], [0, 2], [7, 7],
      [100, 100], [100, 100],
    ],
    result: '295 of 300 EdU values match at six decimals',
    scope: 'Exceptions in B22, B73, B79, B93 and B94',
  },
  // PMC12246429 41467_2025_61596_MOESM4_ESM.xlsx, Fig 1 D53:D56
  // (control), R set.seed(123) rnorm draws 1–4.
  4620: {
    generator: 'R rnorm · seed 123', source: 'Fig. 1c · cell viability (%)', column: 'D', firstRow: 53,
    offset: 100, scale: 3, decimals: 2,
    draws: [-0.5604756465522126, -0.23017748948327996, 1.558708314149124, 0.070508391424576],
    published: [98.32, 99.31, 104.68, 100.21],
    // Fig 1 B53:E60 uses draws 1–16 twice. SFig 6 A36:B43, Fig 3 A37:B44
    // and Fig 6 A194:D199 use draws 113–168. Fig 6 B113:Y116 uses draws
    // 1–24 and 49–96, except group A at baseline (B113:G113).
    blocks: [[32, 32], [16, 16], [16, 16], [24, 24], [0, 6], [90, 90]],
    result: '178 of 184 values match across five panels',
    scope: 'Fig. 6g · six baseline values do not match',
  },
  // PMC13597485 41467_2026_77081_MOESM8_ESM.xlsx, Supplementary Fig. 19
  // C12:C15 (24 h UV, cycle 1), Python Random(0) uniform draws 1–4.
  // The fitted coefficients rounded to four decimals still match C12:C17.
  4691: {
    generator: 'Python · seed 0', source: 'Fig. S19 · ice adhesion (kPa)', column: 'C', firstRow: 12,
    offset: 4.0858, scale: 4.9694, decimals: 4,
    draws: [0.8444218515250481, 0.7579544029403025, 0.420571580830845, 0.25891675029296335],
    published: [8.2821, 7.8524, 6.1758, 5.3725],
    // Supplementary Fig. 18c E12:E17 and G12:G17 use NumPy default_rng
    // normal draws 1–6 (seeds 100 and 101). Supplementary Fig. 19 C12:C17,
    // E12:E17, G12:G17, C18:C23 and C24:C29 start at Python draws 1, 43, 49, 61 and 67.
    blocks: matchedBlocks([6, 6, 6, 6, 6, 6, 6]),
    result: '42 matches in 7 groups · Figs. S18c and S19',
    scope: 'Python and NumPy · two numbers fitted per group',
  },
  // PMC11718251 41467_2024_55782_MOESM3_ESM.xlsx, Fig.6 G3:G6
  // (SF Densified), NumPy RandomState(834) standard normal draws 1–4.
  4634: {
    generator: 'NumPy · seed 834', source: 'Fig. 6b · strength (MPa)', column: 'G', firstRow: 3,
    offset: 402, scale: 30, decimals: 8,
    draws: [-1.2598805124025565, 0.4796585972525052, -1.4365158301596874, 0.5823154416975767],
    published: [364.20358463, 416.38975792, 358.90452510, 419.46946325],
    // Fig. 6b G3:I22 reuses draws 1–20 at three scales. Fig. 6a B3:B22
    // uses draws 21–40. The other two Fig. 6a groups are outside this match.
    blocks: matchedBlocks([20, 20, 20, 20]),
    result: '80 wood strengths match at eight decimals',
    scope: 'Three groups share draws 1–20 · one uses 21–40',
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

export function Streams({ id, progress }: { id: number; progress: number }) {
  const example = examples[id]
  if (!example) return null
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${example.generator}. ${example.result}. ${example.scope}.`}
      fontFamily='"DM Sans", sans-serif' fontSize="14" fill="#21172a">
      <Replay example={example} progress={progress} />
    </svg>
  )
}
