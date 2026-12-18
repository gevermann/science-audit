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
  4676: 'PMC13482620',
  4646: 'PMC12518840',
  4690: 'PMC13473146',
  4675: 'PMC13408660',
  4661: 'PMC12574955',
  4685: 'PMC13315708',
  4680: 'PMC13793288',
  4679: 'PMC13736489',
  4627: 'PMC12216149',
  4546: 'PMC12215560',
  4485: 'PMC12215560',
  4664: 'PMC13022412',
  9113: 'PMID39939772',
  6553: 'PMC11315930',
  6554: 'PMC9560159',
  6551: 'PMC13592816',
  6550: 'PMC13438844',
  5170: 'PMC12012142',
  4622: 'PMC12343786',
  6549: 'PMC13416042',
  4665: 'PMC13500680',
  6606: 'PMC13796931',
  4263: 'PMC12462500',
  5160: 'PMC11002016',
  6931: 'PMC13526535',
  4760: 'PMC6825196',
  8661: 'PMC12923774',
  8528: 'PMC11491460',
  8744: 'PMC10689436',
  8745: 'PMC12405493',
  8746: 'PMC12037803',
  6552: 'PMC13537684',
  6548: 'PMC13346932',
  4681: 'PMC13652110',
  8492: 'PMC6430136',
  8534: 'PMC11890761',
  8690: 'PMC11195305',
  8602: 'PMC10691799',
  8834: 'PMC9021227',
  6600: 'PMC13473493',
  7639: 'PMC13816937',
  6605: 'PMC13793609',
  6604: 'PMC13796290',
  6602: 'PMC13646291',
  6601: 'PMC13598129',
}

const orange = '#cb3916'
const teal = '#007267'
const muted = '#716772'
const mono = '"IBM Plex Mono", monospace'
const clamp = (t: number) => Math.max(0, Math.min(1, t))

export type Samples = readonly [number, number, number, number]

// Each draw is scaled as offset + scale × draw, then rounded.
export type Affine = { offset: number; scale: number; decimals: number }

// A nonlinear, row-wise or fitted rule, written exactly as audited.
type Custom = {
  // Text before and after the draw, per cell.
  label: (i: number) => readonly [string, string]
  apply: (draw: number, i: number) => number
  format: (value: number) => string
  // Largest gap that still counts as a match, shown as ≈. Exact matches show =.
  tolerance?: number
  headline?: string
  note: string
}

export type Example = {
  generator: string
  source: string
  column: string
  // Labels for cells that do not run down one column.
  cells?: readonly string[]
  firstRow: number
  draws: Samples
  published: Samples
  // Matched and examined entries per block, in the audit output's order.
  blocks: [number, number][]
  result: string
  scope: string
} & (Affine | Custom)

const numpyNormal42: Samples = [0.4967141530112327, -0.13826430117118466, 0.6476885381006925, 1.5230298564080254]
const rGauss123: Samples = [-0.5604756465522126, -0.23017748948328, 1.5587083141491243, 0.070508391424576]
const uniformNumpy42: Samples = [0.3745401188473625, 0.9507143064099162, 0.7319939418114051, 0.5986584841970366]
const uniform5489: Samples = [0.8147236863931789, 0.9057919370756192, 0.12698681629350606, 0.9133758561390194]

function matchedBlocks(sizes: number[]): Example['blocks'] {
  return sizes.map(size => [size, size])
}

// Standard normal CDF from its Maclaurin series, exact to double precision here.
function normalCdf(x: number) {
  let term = x
  let sum = x
  for (let n = 1; Math.abs(term) > 1e-18 * Math.abs(sum) && n < 400; n++) {
    term *= x * x / (2 * n + 1)
    sum += term
  }
  return 0.5 + sum * Math.exp(-x * x / 2) / Math.sqrt(2 * Math.PI)
}

function normalQuantile(p: number) {
  let low = -9
  let high = 9
  for (let i = 0; i < 100; i++) {
    const mid = (low + high) / 2
    if (normalCdf(mid) < p) low = mid
    else high = mid
  }
  return (low + high) / 2
}

// Inverse CDF of a normal distribution cut off below and above.
function truncatedNormal(mean: number, sd: number, lower: number, upper: number) {
  const a = normalCdf((lower - mean) / sd)
  const b = normalCdf((upper - mean) / sd)
  return (u: number) => mean + sd * normalQuantile(a + u * (b - a))
}

// Fig. 7B B3:D3 and B4:D4, seed 42 draws 1–6. Each row's three draws are
// centred and divided by their sample SD before the row's mean and SD apply.
const standardizedRows = [
  { draws: [0.4967141530112327, -0.13826430117118466, 0.6476885381006925], mean: 190, sd: 6.89 },
  { draws: [1.5230298564080254, -0.23415337472333597, -0.23413695694918055], mean: 228, sd: 9.2 },
]
const standardize = (draw: number, i: number) => {
  const row = standardizedRows[i < 3 ? 0 : 1]
  const centre = row.draws.reduce((sum, d) => sum + d, 0) / 3
  const spread = Math.sqrt(row.draws.reduce((sum, d) => sum + (d - centre) ** 2, 0) / 2)
  return row.mean + row.sd * (draw - centre) / spread
}

const lognormal = { mu: -0.72755797149, sigma: 1.10539865697, floor: 0.20443 }
const receptorDensity = truncatedNormal(335.190001, 155.480021, 60.618790, 993.464429)
// Fig. 5e B3:B6 minus draws 3481–3484 are whole numbers of half-seconds.
const halfSeconds = [1, 2, 1, 1]

// Second inputs for rules that combine two cells, in the order shown.
// PMC6825196 Figure 6: Q4, Q9, Q18 = AVERAGE(P, R) and E24 = AVERAGE(D24, F24).
const ctOthers = [22.7856202316284, 23.008723258972168, 22.703168869018555, 21.249707460403442]
// PMC11491460 Fig. S57 B5:B8 (Replicate1) and C5:C8 (Replicate2).
const replicate2 = [1.0853, 1.1751, 1.1536, 1.2558]
// PMC12405493 Supp Fig 2, data AT10:AT13 (5 µM) and AU10:AU13 (10 µM).
const dsf10uM = [0.8940860559128775, 0.8942887160944185, 0.8942887160944185, 0.894112721726238]
// PMC12037803 Figure 3EF D4:D7 and E4:E7.
const ocrWellE = [441.83, 436.24, 428.58, 386.72]
// PMC6430136 Fig S3K-O P15:P18 and Q15:Q18 hold =P−0.05; PMC11890761 Analyzed
// data B6:D9 (the two replicates beside each midpoint); PMC11195305 Fig. 1j
// M2:M5; PMC10691799 Figure 3I-3J S300:S303 = O − offset; PMC9021227
// Fig2d-f_e3 K61:K64 = K23:K26 plus a whole number of hundreds.
const aurkaOthers = [27.8251734741825, 25.2001900998706, 25.131005352883, 24.4245112903228]
const fg7142Others = [0.442031, 0.15563, 0.078256, 0.138292]
const liraglutideOffsets = [0.03, 0.09, 0.09, 0.09]
const kaedeShifts = [1000, 400, 400, 500]
// PMC13816937 Fig.S8j: 15, 9 and 5 times three capped seed-42 blocks of 100
// draws, summed. Their mean and population SD rescale to 0.955 and 0.018.
const interfaceSum = { mean: -1.2001551466798974, sd: 15.947216824065563 }
// Two roundings: six decimals, then five.
const roundTwice = (value: number) => Number(value.toFixed(6)).toFixed(5)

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
  // PMC13482620 41467_2026_74985_MOESM4_ESM.xlsx, Fig5d A2:A5
  // (Group1), NumPy RandomState(2023) standard normal draws 1–4.
  4676: {
    generator: 'NumPy · seed 2023', source: 'Fig. 5d · CD8 cells/mm²', column: 'A', firstRow: 2,
    offset: 105.6, scale: 11.3, decimals: 1,
    draws: [0.7116735302628457, -0.3244849560916726, -1.0018706386598804, 0.23625079403025182],
    published: [113.6, 101.9, 94.3, 108.3],
    // A2:A161 uses draws 1–160. B2:B161 continues with 81.3 + 8.1 × draws 161–320.
    blocks: matchedBlocks([160, 160]),
    result: 'All 320 CD8 densities match in sequence',
    scope: '160 per group · different offsets and scales',
  },
  // PMC12518840 41467_2025_64144_MOESM6_ESM.xlsx, Figure 2 G5:G8
  // (A8cKO), NumPy RandomState(42) standard normal draws 25–28.
  4646: {
    generator: 'NumPy · seed 42', source: 'Fig. 2e · crypt height (µm)', column: 'G', firstRow: 5,
    offset: 175.9484, scale: 35.352, decimals: 3,
    draws: [-0.5443827245251827, 0.11092258970986608, -1.1509935774223028, 0.37569801834567196],
    published: [156.703, 179.870, 135.258, 189.230],
    // F5:F10 (control) uses 175.7293 + 22.3544 × draws 19–24.
    // G5:G10 (knockout) uses draws 25–30. Both fits round to 0.001 µm.
    blocks: matchedBlocks([6, 6]),
    result: 'All 12 crypt heights match at three decimals',
    scope: '6 per group · offset and scale fitted separately',
  },
  // PMC13473146 41467_2026_75091_MOESM3_ESM.xlsx, Figure5 B3:E3
  // (car), NumPy RandomState(12) uniform draws 1–4. Score numbers
  // run left to right across B3:G8, one block per heatmap row.
  4690: {
    generator: 'NumPy · seed 12', source: 'Fig. 5 · social impact', column: '', firstRow: 1,
    offset: 0, scale: 1, decimals: 2,
    draws: [0.15416284237967237, 0.7400496965154048, 0.26331501518513467, 0.5337393933802977],
    published: [0.15, 0.74, 0.26, 0.53],
    blocks: matchedBlocks([6, 6, 6, 6, 6, 6]),
    result: 'All 36 social impact scores match',
    scope: 'Read across each heatmap row · two decimals',
  },
  // PMC13408660 41467_2026_74196_MOESM5_ESM.zip, Source Data_rev/figure4/i/
  // Complex_based.xlsx, Ours A2150:A2153, NumPy default_rng(55) normal draws 3–6.
  4675: {
    generator: 'NumPy PCG64 · seed 55', source: 'Fig. 4i · complex split', column: 'A', firstRow: 2150,
    offset: 6.2, scale: 1.75, decimals: 2,
    draws: [-0.30502388059256774, 1.4498879223987968, -1.2439614718565628, 0.053210597715667794],
    published: [5.67, 8.74, 4.02, 6.29],
    // Ours A2148:A2367 uses draws 1–220. A2149 and A2321 require
    // the 1.31 minimum after rounding (0.99 and 1.20 respectively).
    blocks: matchedBlocks([220]),
    result: 'The last 220 of 2,366 reference labels match',
    scope: '218 match directly · 2 need a minimum of 1.31',
  },
  // PMC12574955 pbio.3003466.s016.xlsx, Fig 5B D4:D7 (rga7Δ),
  // NumPy RandomState(42) normal draws 1–4. The fit to D4:D75 with
  // coefficients shown rounds exactly in 56 rows, all 72 differ by <0.001.
  4661: {
    generator: 'NumPy · seed 42', source: 'Fig. 5B · rga7Δ fluorescence', column: 'D', firstRow: 4,
    offset: 3726.8225, scale: 1399.1592, decimals: 3,
    draws: numpyNormal42,
    published: [4421.805, 3533.369, 4633.042, 5857.784],
    blocks: matchedBlocks([72]),
    result: 'All 72 readings agree within 0.001',
    scope: '56 round to the same three decimals with this fit',
  },
  // PMC13315708 41467_2026_72203_MOESM4_ESM.xlsx, Fig5 A11:A14
  // (control, day 0), NumPy RandomState(42) normal draws 1–4.
  4685: {
    generator: 'NumPy · seed 42', source: 'Fig. 5e · mouse weight (g)', column: 'A', firstRow: 11,
    offset: 13.765, scale: 0.759, decimals: 2,
    draws: numpyNormal42,
    published: [14.14, 13.66, 14.26, 14.92],
    // A11:AN22 in column order, excluding P, X and AF (<8 weights).
    // Fit each column separately. G starts at draw 61. T, AG, AI, AK
    // and AM use seed 123. The other 18 matches restart seed 42.
    blocks: [
      [12, 12], [0, 12], [0, 12], [0, 12], [0, 12], [0, 12], [12, 12], [12, 12],
      [12, 12], [12, 12], [12, 12], [0, 12], [12, 12], [12, 12], [9, 9],
      [0, 12], [0, 12], [12, 12], [12, 12], [12, 12], [0, 12], [8, 8],
      [12, 12], [0, 12], [12, 12], [0, 12], [12, 12], [0, 12], [8, 8],
      [12, 12], [12, 12], [12, 12], [12, 12], [12, 12], [12, 12], [12, 12], [0, 10],
    ],
    result: '277 weights fit in 24 of 37 columns tested',
    scope: 'Seeds 42 and 123 · within 0.005 g per weight',
  },
  // PMC13793288 41467_2026_78646_MOESM2_ESM.xlsx, 1_c B2:B5
  // (MultiVI), NumPy RandomState(42) normal draws 1–4.
  4680: {
    generator: 'NumPy · seed 42', source: 'Fig. 2c · MultiVI accuracy', column: 'B', firstRow: 2,
    offset: 60.124, scale: 1.602, decimals: 2,
    draws: numpyNormal42,
    published: [60.92, 59.90, 61.16, 62.56],
    // B2:H21 = MOESM8 zip, Source Data Figures 2.xlsx, Fig2_c B2:H21.
    // Seven consecutive groups of 20, fitted separately. Source Data
    // Supplementary Figures 1.xlsx, Figs1_b C2:C1001 uses default_rng(42)
    // with 50 separate fits to eight decimals. C1002:C1101 (Ours) does not.
    blocks: [...matchedBlocks(Array(57).fill(20)), [0, 20], [0, 20], [0, 20], [0, 20], [0, 20]],
    result: 'All 140 scores match across seven methods',
    scope: 'Fig. S1b · 1,000 baselines match · last 100 differ',
  },
  // PMC13736489 41592_2026_3255_MOESM4_ESM.xlsx, Fig. 6g A3:A6
  // (intestine), MATLAB rng(1) randn draws 1–4. A3:A902 fits within
  // 0.00005 with the coefficients shown. B3:B902 (liver) does not fit.
  4679: {
    generator: 'MATLAB · seed 1', source: 'Fig. 6g · intestine (a.u.)', column: 'A', firstRow: 3,
    offset: 7029.5686, scale: 703.4964, decimals: 3,
    draws: [-0.6490137651912407, 1.1811660419655339, -0.7584532972836876, -1.109613038501524],
    published: [6572.98971289262, 7860.514626129, 6495.99939559649, 6248.95978037639],
    blocks: matchedBlocks([900]),
    result: 'All 900 control readings fit within 0.00005',
    scope: 'The liver trace does not match this sequence',
  },
  // PMC12216149 41467_2025_60934_MOESM4_ESM.zip, SourceData.xlsx,
  // Supplementary Figure 2 D4:D7 (MEC1), NumPy RandomState(1) normal draws 1–4.
  // D4:D15 uses draws 1–12. Supplementary Figure 3 O4:O15 (hiPSC-epi)
  // continues with 5 + draws 13–24. The plotted doses differ from the tables.
  4627: {
    generator: 'NumPy · seed 1', source: 'Fig. S2a · Torin1 SD', column: 'D', firstRow: 4,
    offset: 3, scale: 0.5, decimals: 8,
    draws: [1.6243453636632417, -0.6117564136500754, -0.5281717522634557, -1.0729686221561705],
    published: [3.81217268183162, 2.69412179317496, 2.73591412386827, 2.46351568892191],
    blocks: matchedBlocks([12, 12]),
    result: 'All 24 standard deviations match within 10⁻¹⁴',
    scope: '12 per dose table · Figs. S2a and S3f',
  },
  // PMC12215560 41467_2025_60835_MOESM4_ESM.zip, Source data/ED Fig 2/
  // ED Fig 2b.xlsx, Sheet1 A3:A6 (ROI_1), NumPy RandomState(42) normal draws 1–4.
  // A3:G13 uses draws 1–77 down columns. Each fitted scale is a multiple
  // of √11. Rounding 2√11 to 6.6332 still reproduces all 11 cells in A.
  4546: {
    generator: 'NumPy · seed 42', source: 'Fig. S2b · fluorescence (a.u.)', column: 'A', firstRow: 3,
    offset: 90.5, scale: 6.6332, decimals: 2,
    draws: numpyNormal42,
    published: [93.79, 89.58, 94.80, 100.60],
    blocks: matchedBlocks([11, 11, 11, 11, 11, 11, 11]),
    result: 'All 77 entries match at two decimals',
    scope: '11 per region · 7 regions fitted separately',
  },
  // PMC12215560 41467_2025_60835_MOESM4_ESM.zip, Source data/ED Fig 1/
  // ED Fig 1e.xlsx, Sheet1 A2:A5 (BT), NumPy RandomState(42) normal draws 1–4.
  // A2:E31 (BT) then A32:E65 (ST), down columns using each printed mean
  // and standard error as offset and scale. The sheet's own summaries differ.
  4485: {
    generator: 'NumPy · seed 42', source: 'Fig. S1e · BT voltage (mV)', column: 'A', firstRow: 2,
    offset: -73.2, scale: 3.75, decimals: 7,
    draws: numpyNormal42,
    published: [-71.33732192620788, -73.71849112939195, -70.7711679821224, -67.4886380384699],
    blocks: matchedBlocks([30, 30, 30, 30, 30, 34, 34, 34, 34, 34]),
    result: 'All 320 values match within 6 × 10⁻¹⁴',
    scope: '5 measures per group · printed means and SEMs',
  },
  // PMC13022412 41467_2026_70582_MOESM6_ESM.xlsx, Fig. 6ef A3:A6
  // (D5 L1_ILL_P), R set.seed(555) rnorm draws 1–4. Rows 3–10002:
  // A:B use draws 1–20000 and D:H use 46055–96054. J:K restart at
  // seed 2025, draws 1–20000. I is blank. C and L:Q do not match.
  // Count direct matches only. E and G clip at 25, F at −5 and H at −22.
  4664: {
    generator: 'R rnorm · seed 555', source: 'Fig. 6e · D5 expression error', column: 'A', firstRow: 3,
    offset: 0.5, scale: 7, decimals: 8,
    draws: [-0.3298603069540712, 0.5036464322032974, 0.37436955486100143, 1.8886198015439388],
    published: [-1.8090221486785, 4.02552502542308, 3.12058688402701, 13.7203386108076],
    blocks: [
      [10000, 10000], [10000, 10000], [0, 10000], [10000, 10000],
      [9999, 10000], [9972, 10000], [9999, 10000], [9998, 10000],
      [10000, 10000], [10000, 10000], [0, 10000], [0, 10000],
      [0, 10000], [0, 10000], [0, 10000], [0, 10000],
    ],
    result: '89,968 fit within 10⁻¹⁰ · 32 need clipping',
    scope: '9 of 16 columns · R seeds 555 and 2025',
  },
  // PMID39939772 41586_2024_8465_MOESM5_ESM.xlsx, sheet Fig. 5a D2:D5
  // (cycles 1–4), NumPy RandomState(42) standard normal draws 1–4. All 12,005
  // cycles use one stream clipped to 99.7–100.1. D5396 and D10007 differ by 0.01.
  9113: {
    generator: 'NumPy · seed 42', source: 'Fig. 5a · Coulombic efficiency', column: 'D', firstRow: 2,
    offset: 99.94319, scale: 0.0625, decimals: 2,
    draws: numpyNormal42,
    published: [99.97, 99.93, 99.98, 100.04],
    blocks: [[12003, 12005]],
    result: '12,003 of 12,005 values match',
    scope: 'The other 2 differ by 0.01 · clipped to 99.7–100.1',
  },
  // PMC11315930 41467_2024_50072_MOESM4_ESM.xlsx, Fig. Sup. 9c C5:C8
  // (lo-GelMA vehicle), R set.seed(123) rnorm draws 1–4. C5:C104, 100 cells.
  6553: {
    generator: 'R rnorm · seed 123', source: 'Supp. Fig. 9c · perimeter/area', column: 'C', firstRow: 5,
    offset: 0.17667, scale: 0.03, decimals: 3,
    draws: rGauss123,
    published: [0.160, 0.170, 0.223, 0.179],
    blocks: matchedBlocks([100]),
    result: 'All 100 cell ratios match exactly',
    scope: 'lo-GelMA vehicle · rounded to three decimals',
  },
  // PMC9560159 elife-80271-fig4-data1.csv, column A rows 2–1429 (age 0,
  // mesopic), R set.seed(90) rnorm draws 1–4. 1.25 and 0.1149989577 are the
  // fitted loc and scale rounded to ten digits, within 5.9 × 10⁻¹⁰ in all 1,428 rows.
  6554: {
    generator: 'R rnorm · seed 90', source: 'Fig. 4 · wild-type response', column: 'A', firstRow: 2,
    offset: 1.25, scale: 0.1149989577, decimals: 9,
    draws: [0.07718129594904123, -0.1510608580752721, -0.8840763622784424, -0.7205931070241959],
    published: [1.258875769, 1.232628159, 1.14833214, 1.167132544],
    blocks: matchedBlocks([1428]),
    result: 'All 1,428 wild-type values match',
    scope: 'Mesopic, age 0 · within 6 × 10⁻¹⁰ per value',
  },
  // PMC13592816 elife-110703-fig2-figsupp1-data1.xlsx, Fig2-S1B A2:A5
  // (Ctrl), NumPy RandomState(42) standard normal draws 1–4. A2:A51, n = 50.
  6551: {
    generator: 'NumPy · seed 42', source: 'Fig. 2–S1B · oocyte diameter', column: 'A', firstRow: 2,
    offset: 64, scale: 5, decimals: 2,
    draws: numpyNormal42,
    published: [66.48, 63.31, 67.24, 71.62],
    blocks: matchedBlocks([50]),
    result: 'All 50 control diameters match',
    scope: 'Fifty oocytes · rounded to two decimals',
  },
  // PMC13438844 41467_2026_74463_MOESM9_ESM.xlsx, sheet Figure 2, C266:C269
  // (300 s, dimension L̃), NumPy RandomState(20) standard normal draws 1–4.
  // C266:C285, n = 20. The rows around it keep full double precision.
  6550: {
    generator: 'NumPy · seed 20', source: 'Fig. 2 · microcube size, 300 s', column: 'C', firstRow: 266,
    offset: 0.952, scale: 0.01, decimals: 6,
    draws: [0.8838931126173458, 0.1958650220376449, 0.3575365158852867, -2.3432619056402113],
    published: [0.960839, 0.953959, 0.955575, 0.928567],
    blocks: matchedBlocks([20]),
    result: 'All 20 microcube values match',
    scope: 'Six decimals · neighbouring rows keep full precision',
  },
  // PMC12012142 41467_2025_58926_MOESM11_ESM.xlsx, Fig7B B3:D3 and B4
  // (cholesterol, mean 190 and 228), NumPy RandomState(42) standard normal
  // draws, restarted for each of 20 blocks. Rows with SD 0 use no draws.
  5170: {
    generator: 'NumPy · seed 42', source: 'Fig. 7B · cholesterol (mg/L)', column: 'B',
    cells: ['B3', 'C3', 'D3', 'B4'], firstRow: 3,
    label: i => [i < 3 ? '190 + 6.89×z(' : '228 + 9.2×z(', ')'],
    apply: standardize, format: value => value.toFixed(2),
    note: 'z centres each row of three draws and divides by its SD',
    draws: numpyNormal42,
    published: [192.67, 182.18, 195.16, 238.62],
    // Triplets per block, in workbook order, three readings each.
    blocks: matchedBlocks([8, 8, 11, 11, 7, 11, 11, 11, 12, 9, 12, 11, 10, 7, 8, 6, 3, 11, 12, 4].map(n => n * 3)),
    result: '549 of 549 readings match in 20 blocks',
    scope: 'Best of 499 other seeds matches 84 of 549',
  },
  // PMC12343786 41467_2025_62433_MOESM4_ESM.xlsx, figure 8 H3:H6 (non-AKI
  // RSDR 2^-ΔCT), NumPy RandomState(42) standard normal draws 1–4.
  // H3:H86 uses draws 1–84 at ten significant digits. I3:I71 (AKI) uses
  // 85–153 as 2^(0.111 + 2.5×draw) at six decimals below 10, except rows 70 and 71.
  4622: {
    generator: 'NumPy · seed 42', source: 'Fig. 8 · RSDR, non-AKI', column: 'H', firstRow: 3,
    label: () => ['2^(2.47+2.8×', ')'],
    apply: draw => 2 ** (2.47 + 2.8 * draw), format: value => value.toPrecision(10),
    note: 'AKI group: 2^(0.111 + 2.5×draw) · draws 85–153',
    draws: numpyNormal42,
    published: [14.52835674, 4.236462083, 19.47468255, 106.4833163],
    blocks: [[84, 84], [67, 69]],
    result: '151 of 153 urine RNA values match',
    scope: 'The last two AKI values differ from the sequence',
  },
  // PMC13416042 41467_2026_74474_MOESM4_ESM.xlsx, Figure4_a_KM_DFS_PD-L1_Immune_I
  // B2:B5, NumPy RandomState(634) uniform draws 1–4. The first draw gives 65.1,
  // capped at 60. Immune_E B2:B738 repeats this with seed 1231. NumPy's
  // exponential(30) is −30·ln(1 − draw).
  6549: {
    generator: 'NumPy · seed 634', source: 'Fig. 4a · disease-free survival', column: 'B', firstRow: 2,
    label: () => ['min(60,−30·ln(1−', '))'],
    apply: draw => Math.min(60, -30 * Math.log(1 - draw)), format: value => value.toFixed(8),
    note: 'Exponential times with mean 30, capped at 60',
    draws: [0.8858218866138711, 0.3270100823227211, 0.3064749132277008, 0.26379237945463896],
    published: [60, 11.8807479183798, 10.9790359719769, 9.1872932070529],
    blocks: matchedBlocks([163, 737]),
    result: 'All 900 survival times match',
    scope: 'Internal cohort seed 634 · external seed 1231',
  },
  // PMC13500680 41467_2026_75631_MOESM8_ESM.xlsx, Fig. 5c Fx (B2:B7),
  // NumPy RandomState(42).normal(size=(6, 44001)) draws 1–6 of row 0. Each
  // value is the second difference of three consecutive readings or draws.
  // Fx, Fy and Fz agree within 0.0002 N, twice the printed precision, in
  // 42,699, 42,957 and 42,160 of 43,999 steps. Torque is clipped and
  // correlates at 0.981–0.983. No other seed from 0 to 999 exceeds 0.027.
  4665: {
    generator: 'NumPy · seed 42', source: 'Fig. 5c · Fx (N)', column: 'B',
    cells: ['B2:B4', 'B3:B5', 'B4:B6', 'B5:B7'], firstRow: 2,
    label: () => ['0.000955×', ''],
    apply: draw => 0.000955 * draw, format: value => value.toFixed(5), tolerance: 0.0002,
    headline: 'Second differences of three readings and three draws',
    note: 'Fitted slope 0.000955 · published to four decimals',
    draws: [1.4209312934542944, 0.08938847903545577, -2.632524549438694, 1.7571996489055168],
    published: [0.0013, 0.0002, -0.0026, 0.0017],
    blocks: [[42699, 43999], [42957, 43999], [42160, 43999]],
    result: '127,816 of 131,997 force steps agree',
    scope: 'Torque follows the same stream · clipped · r = 0.98',
  },
  // PMC13796931 41467_2026_78861_MOESM4_ESM.xlsx, figure 6C A7:A10
  // (0 FUS), NumPy RandomState(101) standard normal draws 4–7. Fitted
  // lognormal with a floor: A10 is clamped to 0.20443 (122 of 500 are).
  6606: {
    generator: 'NumPy · seed 101', source: 'Fig. 6C · dwell time, 0 FUS', column: 'A', firstRow: 7,
    label: () => ['max(0.20443,e^(μ+σ×', '))'],
    apply: draw => Math.max(lognormal.floor, Math.exp(lognormal.mu + lognormal.sigma * draw)),
    format: value => value.toFixed(5), tolerance: 0.00001,
    headline: 'Lognormal with a floor of 0.20443',
    note: 'μ −0.72755797149 · σ 1.10539865697 · fitted to column A',
    draws: [0.5038257538223936, 0.6511179479432686, -0.31931804459303326, -0.8480769834036315],
    published: [0.84314, 0.99222, 0.33941, 0.20443],
    blocks: [[465, 500]],
    result: '465 of 500 dwell times within 0.00001',
    scope: 'All 500 within 0.00029 · other doses use seeds 102–105',
  },
  // PMC12462500 41467_2025_63988_MOESM4_ESM.xlsx, supplementary Figure 9B
  // A4:A7 (MRAP2 1+4), NumPy RandomState(42) uniform draws 1–4, then B4:B138
  // (mock) with draws 86–220 and mean 130.248001, SD 163.940175, 12.9997–998.586173.
  4263: {
    generator: 'NumPy · seed 42', source: 'Fig. S9B · receptor density', column: 'A', firstRow: 4,
    label: () => ['truncnorm(', ')'],
    apply: receptorDensity, format: value => value.toFixed(4),
    headline: 'Truncated normal, limits 60.61879 and 993.464429',
    note: 'Mean 335.190001 · SD 155.480021 · fitted to the column',
    draws: [0.3745401188473625, 0.9507143064099162, 0.7319939418114051, 0.5986584841970366],
    published: [295.2931, 594.9525, 436.3502, 380.3167],
    blocks: matchedBlocks([85, 135]),
    result: 'All 220 values match to seven digits',
    scope: 'Mock group uses draws 86–220 · another fit',
  },
  // PMC11002016 41467_2024_47345_MOESM3_ESM.xlsx, Fig. 5e B3:B6 (rearing
  // duration), MT19937 seed 5489 uniform draws 3481–3484. Each value is a
  // whole number of half-seconds plus the draw. Supplementary Fig. 4b B3:B122 and
  // C3:C122 use draws 1–120. C44 is the one exception.
  5160: {
    generator: 'MT19937 · seed 5489', source: 'Fig. 5e · rearing duration (s)', column: 'B', firstRow: 3,
    label: i => [halfSeconds[i] + ' + ', ''],
    apply: (draw, i) => halfSeconds[i] + draw, format: value => value.toFixed(9),
    note: 'Whole half-seconds from the sheet plus one draw',
    draws: [0.2137775747620313, 0.6456586620613562, 0.3806422912846269, 0.10371284018688853],
    published: [1.21377757476203, 2.64565866206136, 1.38064229128463, 1.10371284018689],
    blocks: [[108, 108], [107, 108], [120, 120]],
    result: '335 of 336 timing entries match',
    scope: 'Fig. 5e draws 3,481–3,600 · latencies draws 1–120',
  },
  // PMC13526535 Supp. Table 2_RV.xlsx, sheet a.Key TF of each cluster C2:C5
  // (correlation), NumPy RandomState(42) uniform draws 1–4. D2:D92 (p-values)
  // equals 0.05 × draws 92–182. All 182 cells agree within 6 × 10⁻¹⁶.
  6931: {
    generator: 'NumPy · seed 42', source: 'Table S2a · correlation', column: 'C', firstRow: 2,
    offset: 0.61019, scale: 0.37869, decimals: 9,
    draws: [0.3745401188473625, 0.9507143064099162, 0.7319939418114051, 0.5986584841970366],
    published: [0.752024597606308, 0.970216000694371, 0.887388785824561, 0.836895981380576],
    blocks: matchedBlocks([91, 91]),
    result: 'All 91 correlations and p-values match',
    scope: 'p-values are 0.05 × draws 92–182 · within 10⁻¹⁵',
  },
  // PMC6825196 41467_2019_12847_MOESM3_ESM.xlsx, sheet Figure 6. Q4, Q9 and
  // Q18 hold =AVERAGE(P,R) of their row, E24 holds =AVERAGE(D24,F24) and D27
  // holds =AVERAGE(E27:F27). Each is the middle of three raw Ct readings. Over
  // the four target blocks (Q4:Q19 with P,R; AK4:AK19; D23:F38; W23:Y38) 36 of
  // 64 triplets have a middle value within 1e-11 of the midpoint: 10, 4, 9, 13.
  4760: {
    generator: 'Excel · =AVERAGE', source: 'Fig. 6 · raw Ct readings', column: 'Q',
    cells: ['Q4', 'Q9', 'Q18', 'E24'], firstRow: 4,
    label: i => ['(', '+' + ctOthers[i].toFixed(4) + ')/2'],
    apply: (draw, i) => (draw + ctOthers[i]) / 2, format: value => value.toFixed(8),
    headline: 'Four of five live formulas',
    note: 'Each cell averages the two readings beside it',
    draws: [22.7432081103324, 22.96533203125, 22.6726319885253, 21.259098052978516],
    published: [22.7644141709804, 22.987027645111084, 22.687900428771925, 21.25440275669098],
    blocks: [[10, 16], [4, 16], [9, 16], [13, 16]],
    result: '36 of 64 triplets are exact midpoints',
    scope: 'Five live formulas · 31 stored numbers',
  },
  // PMC12923774 41467_2026_68626_MOESM6_ESM.xlsx, sheet Figure 2, C120:M149
  // (Ki67+ cells per crypt, 30 crypts per mouse). Vehicle #2 (D) is Vehicle #1
  // (C) + 6 in every row. Offsets from C: D +6, E −17, F −15, G −6, I −43,
  // J −68, K −51, L −46, M −48. All nine columns match C + offset exactly,
  // so each column has the same sample SD, 3.1193. No formulas in the workbook.
  8661: {
    generator: 'Fixed offset · +6', source: 'Fig. 2l · Ki67+ per crypt', column: 'D', firstRow: 120,
    label: () => ['', ' + 6'],
    apply: draw => draw + 6, format: value => value.toFixed(0),
    note: 'Mouse #2 is mouse #1 plus a whole number',
    draws: [119, 118, 122, 119],
    published: [125, 124, 128, 125],
    blocks: matchedBlocks([30, 30, 30, 30, 30, 30, 30, 30, 30]),
    result: '270 of 270 values are shifted copies',
    scope: 'Nine columns · shifts −68 to +6 · same SD',
  },
  // PMC11491460 41467_2024_53191_MOESM9_ESM.xlsx, sheet Fig. S57, D5:D8 (WT
  // AcEst1/(R)-S1 Replicate3). Replicate3 = (Replicate1 + Replicate2) / 2 with
  // zero difference at full precision, including float artefacts such as
  // 1.0874000000000001. Fig. S57 B,V,AA (999, 2,499, 2,499 rows) and Fig. S58
  // Q,V,AA (357 rows each); all-zero first rows excluded; no formulas.
  8528: {
    generator: 'Replicate midpoint', source: 'Fig. S57 · WT RMSD', column: 'D', firstRow: 5,
    label: i => ['(', ' + ' + replicate2[i].toFixed(4) + ') / 2'],
    apply: (draw, i) => (draw + replicate2[i]) / 2, format: value => value.toFixed(5),
    note: 'Replicate 3 is the mean of replicates 1 and 2',
    draws: [1.1205, 1.0771, 1.0212, 1.2947],
    published: [1.1029, 1.1261, 1.0874000000000001, 1.27525],
    blocks: matchedBlocks([999, 2499, 2499, 357, 357, 357]),
    result: '7,068 of 7,068 timepoints match',
    scope: 'Six panels · identical at full precision',
  },
  // PMC10689436 41467_2023_43265_MOESM4_ESM.xlsx, Sheet1, E3:E6 = 2.34 × B3:B6
  // (AOM_10 rep 1 from AD0.5_10 rep 1). Rows 3–40 (38 gene families):
  // F = 0.96E + 10.23, G = (E+F)/2, N = 1.2322K + 10.32 match in 38 of 38,
  // O = 1.323L − 12.233 and P = 1.212M − 12.32 in 33 of 38. The other five
  // rows (8, 19, 21, 29, 40) keep the fractional tail but differ by +10 to +40.
  8744: {
    generator: 'Linear formula', source: 'Dataset S1 · AOM_10 rep 1', column: 'E', firstRow: 3,
    label: () => ['2.34×', ''],
    apply: draw => 2.34 * draw, format: value => value.toFixed(6),
    note: 'AOM_10 rep 1 is 2.34 times AD0.5_10 rep 1',
    draws: [238.469, 324.114, 237.252, 678.299],
    published: [558.0174599999999, 758.42676, 555.16968, 1587.2196599999997],
    blocks: [[38, 38], [38, 38], [38, 38], [38, 38], [33, 38], [33, 38]],
    result: '218 of 228 values follow a formula',
    scope: 'Six columns · 5 rows differ in each of two',
  },
  // PMC12405493 41467_2025_63442_MOESM7_ESM.xlsx, sheet 'Supp Fig 2, data',
  // AV10:AV13 hold =(AT+AU)/2 (20 µM from 5 and 10 µM). AW5:AW145 hold
  // =(AU+AV)/2. 141 temperature rows (25–95 °C) in each; AT and AU are numbers.
  8745: {
    generator: 'Excel · live formula', source: 'Supp. Fig. 2f · 20 µM', column: 'AV', firstRow: 10,
    label: i => ['(', ' + ' + dsf10uM[i].toFixed(4) + ') / 2'],
    apply: (draw, i) => (draw + dsf10uM[i]) / 2, format: value => value.toFixed(9),
    note: '20 µM is the mean of the 5 and 10 µM curves',
    draws: [0.8875581413682729, 0.887482459044826, 0.887460385033821, 0.8876432839821515],
    published: [0.8908220986405753, 0.8908855875696222, 0.8908745505641198, 0.8908780028541947],
    blocks: matchedBlocks([141, 141]),
    result: '282 of 282 cells are live averages',
    scope: '40 µM = mean of 10 and 20 µM · same rows',
  },
  // PMC12037803 41467_2025_59297_MOESM6_ESM.xlsx, sheet Figure 3EF, F4:F7
  // (I-PpoI(−) Etomoxir(+)) = (D+E)/2; rows 4–19, 16 timepoints. Also G =
  // (E+F)/2, L = (I+J+K)/3, P = (N+O)/2, Q = P and V = (S+T+U)/3 − 40 (rows
  // 4–16, then without −40). L and V are stored to ten decimals, so they match
  // within 3.4e-7. No formulas in the workbook.
  8746: {
    generator: 'Replicate midpoint', source: 'Fig. 3E · oxygen use', column: 'F', firstRow: 4,
    label: i => ['(', ' + ' + ocrWellE[i].toFixed(2) + ') / 2'],
    apply: (draw, i) => (draw + ocrWellE[i]) / 2, format: value => value.toFixed(3),
    note: 'Well F is the mean of wells D and E',
    draws: [315.38, 314.82, 304.67, 260.02],
    published: [378.605, 375.53, 366.625, 323.37],
    blocks: matchedBlocks([16, 16, 16, 16, 16, 16]),
    result: '96 of 96 replicate cells follow a rule',
    scope: 'Four groups · 16 timepoints · six columns',
  },
  // PMC13537684 pbio.3003649.s013.xlsx, sheet S5B, B55:B84 (No transgene,
  // Repeats 1–30). round(70 + 8×z), z from NumPy RandomState(42).randn(30).
  // No other seed from 0 to 999 matches more than 6 of the 30 entries.
  6552: {
    generator: 'NumPy · seed 42', source: 'Fig. S5B · No transgene', column: 'B', firstRow: 55,
    offset: 70, scale: 8, decimals: 0,
    draws: numpyNormal42,
    published: [74, 69, 75, 82],
    blocks: matchedBlocks([30]),
    result: 'All 30 control entries match',
    scope: 'Whole numbers · neighbouring groups do not match',
  },
  // PMC13346932 41467_2026_72601_MOESM4_ESM.xlsx, sheet Fig 3c, C2631:C2680
  // (Original, UMAP-1) = 9 + 3U with U from NumPy RandomState(42).rand,
  // draws 1–50. D2631:D2680 (UMAP-2) = −7 + 1.5U, draws 51–100. Within 9e-14;
  // shown to eight decimals so the cells fit.
  // The panel lists 2,678 points in rows 3–2680.
  6548: {
    generator: 'NumPy · seed 42', source: 'Fig. 3c · UMAP-1', column: 'C', firstRow: 2631,
    offset: 9, scale: 3, decimals: 8,
    draws: uniformNumpy42,
    published: [10.123620356542, 11.8521429192297, 11.1959818254342, 10.7959754525911],
    blocks: matchedBlocks([50, 50]),
    result: '100 of 100 coordinates match',
    scope: 'Rows 2631–2680 only · y = −7 + 1.5×draws 51–100',
  },
  // PMC13652110 NIHMS2212242-supplement-2.xlsx, sheet Fig. 2H_right, C12:C15
  // (Mut1, NEG), Python random.Random(42).random() draws 1–4 with a fitted
  // line 0.151 + 3.327×draw. Mut1 NEG rows 12–130 (119), Mut1 POS from 155
  // (seed 99), Mut2 NEG from 33 (77), Mut2 POS from 185 (55), Mut3 NEG from
  // 45 (23), Mut3 POS from 196 (31): 120 each, 719 of 956 readings. r 0.9836
  // to 0.9998; the next best of 2,000 seeds reaches 0.38. Mut4 (63) is unmatched.
  4681: {
    generator: 'Python · seed 42', source: 'Fig. 2H · fiber thickness', column: 'C', firstRow: 12,
    label: () => ['0.151 + 3.327×', ''],
    apply: draw => 0.151 + 3.327 * draw, format: value => value.toFixed(3), tolerance: 0.13,
    headline: 'First four readings of a 119-row block',
    note: 'Fitted line · published to two decimals',
    draws: [0.6394267984578837, 0.025010755222666936, 0.27502931836911926, 0.22321073814882275],
    published: [2.28, 0.3, 1.06, 0.88],
    blocks: [[119, 130], [120, 144], [120, 152], [120, 152], [120, 164], [120, 151], [0, 63]],
    result: '719 of 956 readings follow seeded draws',
    scope: 'Six seeds · r 0.984 to 0.9998 · not exact',
  },
  // PMC6430136 41551_2018_344_MOESM10_ESM.xlsx, sheet Fig S3K-O. Q15:Q24 hold
  // =P15-0.05 … =P24-0.05 (R/R KO, 20 kPa from 10 kPa). Q5:Q100 has 96 numbers,
  // 86 typed. The 15-sheet workbook has no other live formula but a trivial =52.
  // The four lowest plotted points, 0.207, 0.489, 0.514 and 0.597, are Q21, Q24, Q19, Q17.
  8492: {
    generator: 'Excel · live formula', source: 'Fig. S3O · 20 kPa', column: 'Q', firstRow: 15,
    label: () => ['', ' − 0.05'],
    apply: draw => draw - 0.05, format: value => value.toFixed(6),
    headline: 'Live formulas in Q15:Q24',
    note: 'Each 20 kPa cell is its 10 kPa neighbour minus 0.05',
    draws: [0.1520222138212759, 0.15080378535435307, 0.12879595727248166, 0.19549624668654353],
    published: [0.1020222138212759, 0.10080378535435307, 0.07879595727248166, 0.14549624668654354],
    // Q5:Q14, Q15:Q24, Q25:Q100.
    blocks: [[0, 10], [10, 10], [0, 76]],
    result: '10 of 96 cells are live formulas',
    scope: 'The four lowest plotted points are formulas',
  },
  // PMC11890761 41467_2025_57671_MOESM5_ESM.xlsx, sheet Analyzed data, rows 6–2234.
  // B6:D9 (AURKA IP): C6, D7, C8 and D9 are the mean of the other two. Every
  // protein has one such replicate in AURKA IP (B:D) and IgG (E:G), 1,325 in
  // AURKA IP RNase (H:J). All 1,822 AURKA proteins with three positive raw iBAQ
  // values (MS AURKA IP raw data) replace the outlying replicate; none keeps all three.
  8534: {
    generator: 'Replicate midpoint', source: 'Supp. Data 3 · AURKA IP', column: 'C',
    cells: ['C6', 'D7', 'C8', 'D9'], firstRow: 6,
    label: i => ['(', ' + ' + aurkaOthers[i].toFixed(4) + ') / 2'],
    apply: (draw, i) => (draw + aurkaOthers[i]) / 2, format: value => value.toFixed(6),
    headline: 'One replicate is the mean of the other two',
    note: 'Log2 iBAQ intensities · one cell per protein',
    draws: [27.9291432550419, 25.1070133289662, 25.2231721273547, 24.3502307910033],
    published: [27.8771583646122, 25.1536017144184, 25.1770887401189, 24.387371040663],
    blocks: [[2229, 2229], [2229, 2229], [1325, 2229]],
    result: '5,783 of 6,687 triplets hold a midpoint',
    scope: 'AURKA IP and IgG 100% · RNase group 59.4%',
  },
  // PMC11195305 41593_2023_1504_MOESM9_ESM.xlsx (Source Data Fig. 1), sheet 1j,
  // N2:N602 (FG7142 replicate #5, 5.0–65.0 min). Each equals (L + M) / 2 within
  // 5 × 10⁻⁶ (282 exactly), all hardcoded. Control F, G and H (rows 2–201) are
  // repeated verbatim in rows 202–401 and 402–601 (200 of 200, twice each).
  8690: {
    generator: 'Replicate midpoint', source: 'Fig. 1j · trace 5', column: 'N', firstRow: 2,
    label: i => ['(', ' + ' + fg7142Others[i].toFixed(6) + ') / 2'],
    apply: (draw, i) => (draw + fg7142Others[i]) / 2, format: value => value.toFixed(6), tolerance: 0.000005,
    headline: 'Trace N is the mean of traces L and M',
    note: 'Fiber photometry · published to six decimals',
    draws: [-0.23119, -0.25055, -0.08238, -0.23252],
    published: [0.105421, -0.04746, -0.00206, -0.04711],
    blocks: matchedBlocks([601]),
    result: 'All 601 timepoints match within 5 × 10⁻⁶',
    scope: 'Controls F–H also repeat a 200-point block twice',
  },
  // PMC10691799 elife-80944-fig3-data1.zip, eLife PKA Manuscript Rev 2 Figure 3
  // Raw Data.xlsx, sheet Figure 3I-3J. S300:S580 (281) hold =O300-0.03 … =O580-1.7
  // and AX2837:AX2884 (48) hold =AN+0.3, +0.43 or +0.5. O580 to O581 steps by
  // +1.7 g (15.45779 to 17.15779), AN2884 to AN2885 by −1.15 g. Rows 300–303 shown.
  8602: {
    generator: 'Excel · live formula', source: 'Fig. 3I · intake (g)', column: 'S', firstRow: 300,
    label: i => ['', ' − ' + liraglutideOffsets[i]],
    apply: (draw, i) => draw - liraglutideOffsets[i], format: value => value.toFixed(5),
    headline: 'Unlabelled column S = column O minus an offset',
    note: 'Cumulative food intake · WT liraglutide mouse 3',
    draws: [14.418320000000001, 14.42289, 14.42314, 14.49285],
    published: [14.388320000000002, 14.33289, 14.33314, 14.40285],
    blocks: matchedBlocks([281, 48]),
    result: '329 of 329 scratch cells are formulas',
    scope: 'Columns S and AX · exact +1.7 g step at O581',
  },
  // PMC9021227 41467_2022_29855_MOESM16_ESM.xlsx, sheet Fig2d-f_e3. Rows 40–72
  // ("Final raw dta") against rows 2–34 in G, I, K, L, M and N (198 numeric pairs).
  // 45 differ by a multiple of 100 from −3000 to +3000, decimals unchanged. K61:K64
  // are K23:K26 plus 1000, 400, 400 and 500. L40:L49 and N40:N49 are H and J rows 2–11
  // shifted by multiples of 100. No formulas in rows 40–72. Rows 81–101 divide L, N by constants.
  8834: {
    generator: 'Shift · whole hundreds', source: 'Fig. 2d–f · V 3A-G', column: 'K', firstRow: 61,
    label: i => ['', ' + ' + kaedeShifts[i]],
    apply: (draw, i) => draw + kaedeShifts[i], format: value => value.toFixed(6),
    headline: 'Final raw data = raw data plus a round shift',
    note: 'Rows 40–72 copy rows 2–34 · decimals kept',
    draws: [3958.995421, 3839.865429, 3545.353091, 3427.357161],
    published: [4958.995421, 4239.865429, 3945.353091, 3927.357161],
    // Columns G, I, K, L, M and N, 33 row pairs each.
    blocks: [[2, 33], [2, 33], [10, 33], [12, 33], [11, 33], [8, 33]],
    result: '45 of 198 cells shift by whole hundreds',
    scope: 'Shifts −3,000 to +3,000 · 20 more cells in L, N',
  },
  // PMC13473493 41467_2026_75358_MOESM8_ESM.xlsx (sha256 4c508c52…), sheet Figure 2,
  // V46:V85 (NTC replicate, header NTC in row 45). Fitted x = 3054.92243685 −
  // 35.61024024 × z, z from NumPy RandomState(202).randn(40). r = 0.99725, rms 2.2,
  // largest residual 4.89. Seeds 0–1999: next best r = 0.533. Columns T and U vary far less.
  6600: {
    generator: 'NumPy · seed 202', source: 'Fig. 2C · NTC trace V', column: 'V', firstRow: 46,
    label: () => ['3054.92 − 35.61×', ''],
    apply: draw => 3054.92243685 - 35.61024024 * draw, format: value => value.toFixed(2), tolerance: 4.9,
    headline: 'Fitted line through a seeded normal stream',
    note: 'Fitted after the fact · residuals up to 4.9',
    draws: [-0.7358737419555907, -0.8601531614984931, -0.9232824090312614, 0.23845312519838363],
    published: [3085.2, 3083.67, 3085.98, 3045.25],
    blocks: matchedBlocks([40]),
    result: '40 of 40 within 4.9 · r = 0.99725',
    scope: 'Next best of 2,000 seeds: r = 0.53',
  },
  // PMC13816937 41467_2026_79605_MOESM5_ESM.xlsx, sheet Fig.S8j, A2:A101. Three
  // NumPy default_rng(42) blocks of 100 normal draws, capped at 19/9, 8/3 and 8/3 and
  // weighted 15, 9 and 5, summed (mean −1.20016, SD 15.9472), rescaled to mean 0.955
  // and population SD 0.018. Rounding to six places and then five matches 100 of 100,
  // rounding once to five places matches 93. MOESM1 p. 34 caption: 100 AFM topographies.
  7639: {
    generator: 'NumPy · seed 42', source: 'Fig. S8j · score', column: 'A', firstRow: 2,
    label: () => ['.955+.018×(', '+1.2)/15.95'],
    apply: draw => 0.955 + 0.018 * (draw - interfaceSum.mean) / interfaceSum.sd,
    format: roundTwice,
    headline: 'Weighted sum of three seeded normal blocks',
    note: 'Capped, weighted 15, 9, 5 · mean .955, SD .018',
    draws: [2.8551659539566305, 3.13070239303574, 8.503316732052753, 23.965804828456278],
    published: [0.95958, 0.95989, 0.96595, 0.9834],
    blocks: matchedBlocks([100]),
    result: 'All 100 second-interface scores match',
    scope: 'Rounded twice · rounding once matches 93',
  },
  // PMC13793609 41467_2026_79082_MOESM4_ESM.zip, Source Data/Figure 7/Figure 7.xlsx,
  // sheet 7A Melt Curve, derivative (F), E9 rows 6885–6947: NumPy RandomState(30),
  // round(55000 + 1400 × randn, 2) matches 61 of the first 63 (80 of 129). The 120
  // wells (129 readings each) use their own seeds and match 77 to 81 each, 9,500 of
  // 15,480. Blocks are plate rows A–J, 12 wells of 129 each.
  6605: {
    generator: 'NumPy · seed 30', source: 'Fig. 7A · E9 melt curve', column: 'F', firstRow: 6885,
    offset: 55000, scale: 1400, decimals: 2,
    draws: [-1.2640526647764023, 1.5279053516384395, -0.9707109380088592, 0.4705596158864256],
    published: [53230.33, 57139.07, 53641, 55658.78],
    blocks: [
      [949, 1548], [951, 1548], [945, 1548], [948, 1548], [952, 1548],
      [952, 1548], [951, 1548], [950, 1548], [956, 1548], [946, 1548],
    ],
    result: '9,500 of 15,480 readings match',
    scope: '120 wells, one seed each · E9 uses seed 30',
  },
  // PMC13796290 41467_2026_76388_MOESM3_ESM.zip, Supplementary Data 4.xlsx, Sheet1,
  // Tumor (E) rows 1688–1887, the 200 NT_sgRNA controls. floor(5000 + 800 × z) from
  // NumPy RandomState(42).randn(200) matches 166 exactly, the other 34 by ±1 (20 by
  // +1, 14 by −1). E1688 is 5396 against 5397. The paired Inflam column (D) matches 1 of 200.
  6604: {
    generator: 'NumPy · seed 42', source: 'Supp. Data 4 · tumor', column: 'E', firstRow: 1688,
    label: () => ['floor(5000+800×', ')'],
    apply: draw => Math.floor(5000 + 800 * draw), format: value => value.toFixed(0), tolerance: 1,
    headline: 'Control counts from a seeded normal stream',
    note: 'Rounded down · 200 non-targeting control guides',
    draws: [0.4967141530112327, -0.13826430117118466, 0.6476885381006925, 1.5230298564080254],
    published: [5396, 4889, 5518, 6218],
    blocks: [[166, 200]],
    result: '166 of 200 control counts match',
    scope: 'Other 34 differ by one · Inflam column does not',
  },
  // PMC13646291 41467_2026_77397_MOESM3_ESM.xlsx (sha256 8b413690…), sheet SFig10, column Q
  // (high state relative) rows 3–202, 200 cycles. Second differences Q(n) − 2Q(n+1) + Q(n+2) of the
  // readings correlate at 0.99998391 with those of RandomState(42).rand(200); seeds 0–2999 give
  // 0.31 at best. The 198 residuals against 0.02154 × the draws' second differences are at most
  // 0.00025 (141 under 0.0001). Raw readings differ. Column R (low state) does not match (r = 0.06).
  // The draws shown are the first four second differences: Δ²u = u₁ − 2u₂ + u₃, and so on.
  6602: {
    generator: 'NumPy · seed 42', source: 'SFig10 · cycles 1–200', column: 'Q', firstRow: 3,
    cells: ['Δ²Q3', 'Δ²Q4', 'Δ²Q5', 'Δ²Q6'],
    label: () => ['0.02154×', ''],
    apply: draw => 0.02154 * draw, format: value => value.toFixed(5), tolerance: 0.0003,
    headline: 'Second differences of 200 readings',
    note: 'Δ² of the readings vs Δ² of the draws × 0.02154',
    draws: [-0.7948945521610647, 0.08538490698414258, -0.3093043861402316, 0.4426157236483662],
    published: [-0.01724542532348916, 0.001855520446198744, -0.006658043954005488, 0.009386750492531903],
    blocks: [[198, 198]],
    result: '198 of 198 within 0.0003 · r = 0.999984',
    scope: 'Raw readings differ · next-best seed r = 0.31',
  },
  // PMC13598129 41467_2026_77200_MOESM7_ESM.xlsx (sha256 ea416cab…), sheet Figure 1, Fig. 1g, column K
  // (not4bc) rows 29–68. round(3.53231306 + 2.35501993 × RandomState(2).rand(40), 3) equals 34 of the 40
  // entries in place; rows 44, 45, 47, 61, 65 and 68 differ by 0.05 to 0.79. Refitting on the 34 matches
  // gives 3.532313 and 2.355020. No other genotype column (Col-0, not4a/b/c/ab/ac) matches a seed in
  // 0–299 (|r| ≤ 0.47); not4bc is 0.96 for seed 2. K29:K32 all match.
  6601: {
    generator: 'NumPy · seed 2', source: 'Fig. 1g · not4bc', column: 'K', firstRow: 29,
    offset: 3.53231306, scale: 2.35501993, decimals: 3,
    draws: [0.43599490214200376, 0.025926231827891333, 0.5496624778787091, 0.4353223926182769],
    published: [4.559, 3.593, 4.827, 4.558],
    blocks: [[34, 40]],
    result: '34 of 40 values match · six differ',
    scope: 'Other genotype columns show no such match',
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

// Fit a note to the 324-unit card width.
const fitted = (text: string, size: number) => Math.min(size, 316 / (0.56 * text.length))

export function Replay({ example, progress }: { example: Example; progress: number }) {
  const { generator, source, column, cells, firstRow, draws, published, result, scope } = example
  const clock = (progress - 0.04) / 0.135
  const current = Math.floor(clock)
  const draw = draws[current]
  const rule = 'apply' in example ? example : undefined
  const affine = 'apply' in example ? undefined : example
  const format = rule ? rule.format : (value: number) => value.toFixed(affine!.decimals)
  const calculate = (i: number) => format(rule ? rule.apply(draws[i], i) : affine!.offset + affine!.scale * draws[i])
  const drawText = draw === undefined ? 'draw' : String(draw).length > 7 ? String(draw).slice(0, 7) + '…' : String(draw)
  const [before, after] = rule ? rule.label(Math.max(0, Math.min(current, 3)))
    : [(affine!.offset ? affine!.offset + ' + ' : '') + affine!.scale + '×', '']
  // Keep the recipe clear of the result, which is right-aligned at x = 318.
  const widest = Math.max(...draws.map((_, i) => calculate(i).length))
  const fit = Math.round(294 / 0.6 / (before.length + 8 + after.length + 2 + widest) * 2) / 2
  const size = Math.min(before.length > 19 ? 12 : 14, fit)
  return (
    <g>
      <text x="18" y="24" fontWeight="700">{generator}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <g fontFamily={mono} fontSize={size < 14 ? size : undefined}>
        <text x="18" y="49">
          {before}<tspan fill={orange}>{drawText}</tspan>{after}
        </text>
        <text x="318" y="49" textAnchor="end" fill={orange} fontWeight="600">
          {draw === undefined ? '→ round' : '→ ' + calculate(current)}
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
        const calculated = calculate(i)
        const shown = format(value)
        const exact = shown === calculated
        const close = rule?.tolerance !== undefined &&
          Math.abs(value - rule.apply(draws[i], i)) <= rule.tolerance + 1e-12
        const matches = exact || close
        return (
          <g key={i} fontFamily={mono}>
            <text x="18" y={y} fill={muted}>{cells ? cells[i] : column + (firstRow + i)}</text>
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
                {exact ? '=' : close ? '≈' : '≠'}
              </text>
            </g>
          </g>
        )
      })}
      <Coverage blocks={example.blocks} progress={progress} />
      {progress <= 0.57 && (rule?.headline
        ? <text x="18" y="207" fontSize={fitted(rule.headline, 14)} fontWeight="600">{rule.headline}</text>
        : <text x="18" y="207" fontWeight="600">Four consecutive readings</text>)}
      {progress >= 0.89 && <text x="18" y="207" fontWeight="700" fill={teal}>{result}</text>}
      {(() => {
        const text = progress >= 0.57 ? scope : rule ? rule.note : 'Scale each draw and round to the precision shown'
        return <text x="18" y="227" fontSize={rule ? fitted(text, 13) : 13} fill={muted}>{text}</text>
      })()}
    </g>
  )
}

export type StreamExample = Example & Affine

// Reusable card for any affine stream example, including ones loaded from the database.
export function StreamScene({ example, progress }: { example: Example; progress: number }) {
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${example.generator}. ${example.result}. ${example.scope}.`}
      fontFamily='"DM Sans", sans-serif' fontSize="14" fill="#21172a">
      <Replay example={example} progress={progress} />
    </svg>
  )
}

export function Streams({ id, progress }: { id: number; progress: number }) {
  const example = examples[id]
  if (!example) return null
  return <StreamScene example={example} progress={progress} />
}
