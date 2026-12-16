export const offsetsCatalog: Record<number, string> = {
  4643: 'PMC6981167',
  4711: 'PMC10696095',
  4721: 'PMC7271128',
  4724: 'PMC10896730',
  4729: 'PMC11166998',
  4730: 'PMC11445535',
  4732: 'PMC12408370',
  4733: 'PMC13052164',
  4741: 'PMC12056112',
  4744: 'PMC13128974',
  4745: 'PMC12402260',
  4746: 'PMC12218581',
}

type OffsetExample = {
  title: string
  source: string
  colA: string
  colB: string
  shiftUnit?: string
  rows: [a: string, b: string, delta: string, sharedTail: string][]
  matched: number
  total: number
  result: string
  scope: string
}

const examples: Record<number, OffsetExample> = {
  // #4643 PMC6981167, 41467_2019_14186_MOESM3_ESM.xlsx, “Fig S4d”.
  // Gapdh M19:M27 vs M43:M51. The first three shifts miss +1 by < 1e-13.
  // M22:M25 vs M46:M49 shown to six decimals, from the six exact pairs.
  4643: {
    title: 'Gapdh qPCR · cycles', source: 'Suppl. Fig. 4d',
    colA: 'Experiment 1', colB: 'Experiment 3', shiftUnit: 'cycles',
    rows: [
      ['17.761623', '18.761623', '+1', '.761623'],
      ['17.610294', '18.610294', '+1', '.610294'],
      ['17.708874', '18.708874', '+1', '.708874'],
      ['17.811606', '18.811606', '+1', '.811606'],
    ],
    matched: 6, total: 9,
    result: 'pairs differ by exactly 1 cycle',
    scope: 'All 9 shifts round to +1 at the 6 decimals shown.',
  },
  // #4711 PMC10696095, 41467_2023_43705_MOESM6_ESM.xlsx, “Suppl Fig 6 ”.
  // Shoot tip B5:C12 (h) and CLV3 domain E5:F12 (i). Every within-row
  // difference is a multiple of 10 µm². E5:F7 and E12:F12 shown.
  4711: {
    title: 'CLV3 area · µm²', source: 'Suppl. Fig. 6h–i',
    colA: 'Wild type', colB: 'CLV3::NOA1', shiftUnit: 'µm²',
    rows: [
      ['437.664', '437.664', '0', '.664'],
      ['508.792', '458.792', '−50', '.792'],
      ['545.408', '445.408', '−100', '.408'],
      ['461.736', '341.736', '−120', '.736'],
    ],
    matched: 8, total: 8,
    result: 'rows share decimal endings',
    scope: 'Both shoot tip areas share those digits in all 8 rows.',
  },
  // #4721 PMC7271128, 41467_2020_16629_MOESM4_ESM.xlsx, “Figure 2c” and
  // “Figure 3g” B6:B13 (B6:B9 shown). Mouse vs rat, rows 6:10 in both:
  // “Figure 7c” vs “Suppl Figure 7b” B:D, “Figure 7d” and “Figure 7e”
  // vs “Suppl Figure 7c” and “Suppl Figure 7d” B:E, respectively.
  4721: {
    title: 'Binding · fmol/mg', source: 'Figs. 2c and 3g',
    colA: 'α4β2', colB: 'α4β2 + NACHO', shiftUnit: 'fmol/mg',
    rows: [
      ['49.6535', '149.6535', '+100', '.6535'],
      ['43.5848', '243.5848', '+200', '.5848'],
      ['37.584', '187.584', '+150', '.584'],
      ['31.9296', '151.9296', '+120', '.9296'],
    ],
    matched: 8, total: 8,
    result: 'pairs share decimal endings',
    scope: '11 mouse–rat series pairs also share all 5 endings.',
  },
  // #4724 PMC10896730, 42255_2023_956_MOESM9_ESM.xlsx, “Source data - Ext. Data Fig. 2”.
  // C45:D48 shown, B45:E53 checked. C, D and E agree after the decimal
  // in every row at source precision. B (control) never shares that tail.
  4724: {
    title: 'MitoSOX · % of control', source: 'Ext. Data Fig. 2j',
    colA: 'ETFDH-ko', colB: 'ETF-ko',
    rows: [
      ['201.941748', '204.941748', '+3', '.941748'],
      ['197.572816', '220.572816', '+23', '.572816'],
      ['203.398058', '206.398058', '+3', '.398058'],
      ['244.53125', '247.53125', '+3', '.53125'],
    ],
    matched: 9, total: 9,
    result: 'rows share decimal endings',
    scope: 'Triple-ko matches in all 9 rows, control in none.',
  },
  // #4729 PMC11166998, 41467_2024_49315_MOESM4_ESM.xlsx.
  // “Figure1” K28:K37 vs M28:M37 (rows 32–35 shown, both non-diabetic).
  // “Figure3” B26:B35 vs E26:E35 (control vs diabetic knockout).
  // 4 Msx2 and 6 TUNEL pairs match in full. All other shifts are exact.
  4729: {
    title: 'Msx2 · % of area', source: 'Fig. 1i · Non-diabetic mice',
    colA: 'NF flox/flox', colB: 'NF SM-KO',
    rows: [
      ['7.3555', '5.3555', '−2', '.3555'],
      ['11.4535', '11.4535', '0', '.4535'],
      ['13.454', '4.454', '−9', '.454'],
      ['15.3434', '13.3434', '−2', '.3434'],
    ],
    matched: 10, total: 10,
    result: 'pairs share decimal endings',
    scope: 'All 10 TUNEL pairs in Fig. 3f also share endings.',
  },
  // #4730 PMC11445535, 41467_2024_52888_MOESM11_ESM.xlsx, “Fig. 2”.
  // GSC21 E50:G61 vs E64:G75, 3 replicates at 12 matching times in A.
  // F57:F60 vs F71:F74 shown, including one of the 12 identical pairs.
  4730: {
    title: 'GSC21 ECAR · mpH/min', source: 'Fig. 2d',
    colA: 'siHEXB #1', colB: 'Gal-P 50 µM', shiftUnit: 'mpH/min',
    rows: [
      ['85.429028', '110.429028', '+25', '.429028'],
      ['92.390025', '98.390025', '+6', '.390025'],
      ['20.095543', '20.095543', '0', '.095543'],
      ['24.344182', '28.344182', '+4', '.344182'],
    ],
    matched: 36, total: 36,
    result: 'pairs share decimal endings',
    scope: '12 pairs match in full across the 3 replicates.',
  },
  // #4732 PMC12408370, 41564_2025_2096_MOESM7_ESM.xlsx, “Figure 3C”.
  // S23:S32 vs S87:S96 (rows 23, 25, 30, 32 shown to six decimals).
  // Shifts round to +10, +10, +8, +8, +7, +5, +5, +4, +5, +6.
  // K23:K32 vs K87:K96 match exactly except for K23 vs K87.
  4732: {
    title: 'qPCR Ct · cycles', source: 'Fig. 3c · Replicate 3',
    colA: 'Peroxide', colB: 'pH 4.5', shiftUnit: 'cycles',
    rows: [
      ['24.685040', '34.685040', '+10', '.685040'],
      ['21.955528', '29.955528', '+8', '.955528'],
      ['20.070026', '24.070026', '+4', '.070026'],
      ['25.449018', '31.449018', '+6', '.449018'],
    ],
    matched: 10, total: 10,
    result: 'shifts are whole cycles ±4.6 × 10⁻¹⁴',
    scope: 'In replicate 2, the last 9 of 10 pairs match exactly.',
  },
  // #4733 PMC13052164, 42255_2026_1491_MOESM4_ESM.xlsx, “Extended Data Fig 1”.
  // A: C3:C14 vs C18:C29 (high-fat diet) and E3:E7 vs E18:E22 (chow).
  // C5, C8, E5, E7 and their week 18 counterparts shown to six decimals.
  // Maximum distance to an integer is 2.2e-15. Controls B3:B14 vs B18:B29,
  // D3:D7 vs D18:D22 and F3:G7 vs F18:G22 are identical.
  // L: BAT G1398:I1415 and O1398:Q1415 vs iWAT F1419:H1436 and L1419:N1436.
  4733: {
    title: 'AAV-Irisin · ng/mL', source: 'Ext. Data Fig. 1A',
    colA: 'Week 8', colB: 'Week 18', shiftUnit: 'ng/mL',
    rows: [
      ['10.641030', '10.641030', '0', '.641030'],
      ['21.256410', '11.256410', '−10', '.256410'],
      ['3.769231', '23.769231', '+20', '.769231'],
      ['3.000000', '33.000000', '+30', '.000000'],
    ],
    matched: 17, total: 17,
    result: 'pairs share all 6 decimal places',
    scope: '27/27 controls, 94/108 BAT–iWAT pairs identical.',
  },
  // #4741 PMC12056112, 41467_2025_59522_MOESM8_ESM.xlsx, “Fig 5f”.
  // H66:H85 vs H87:H106, rows 66, 75, 79, 85 and their counterparts shown.
  // H100 − H79 is 3e−15 below +5 in the XML. All other shifts are exact.
  4741: {
    title: 'Tomato stem growth · %', source: 'Fig. 5f · 25 °C',
    colA: '10 µM NAA', colB: '100 µM NAA', shiftUnit: 'percentage points',
    rows: [
      ['35.22', '37.22', '+2', '.22'],
      ['35.67', '41.67', '+6', '.67'],
      ['36.70', '41.70', '+5', '.70'],
      ['36.89', '41.89', '+5', '.89'],
    ],
    matched: 20, total: 20,
    result: 'pairs share both decimal digits',
    scope: 'NIL-TSP4XHS072 · Shifts of 1–6 percentage points.',
  },
  // #4744 PMC13128974, 41467_2026_70596_MOESM7_ESM.xlsx, “Sheet1”.
  // R113A I2:I17 vs R2:R17 (rows 2, 3, 11, 17 shown). CA4 wild type
  // F2:F26 vs SLAC1 alone M6:M30 crosses conditions and starts 4 rows later.
  // Other shifts are partial: +40 in 22/25 E2:E26 values found in N2:N28,
  // −50 in 11/13 H2:H14 vs Q2:Q14. G2:G14 vs P2:P14 and J2:J11 vs S2:S11
  // have 11 and 8 identical pairs respectively. Suppl. Fig. 8 chloride M232:M241 vs
  // P232:P241 shares all 10 endings at four decimals, 4 pairs identical.
  4744: {
    title: 'R113A lifetime · ps', source: 'Fig. 3b · CO₂',
    colA: '0 µbar', colB: '400 µbar', shiftUnit: 'ps',
    rows: [
      ['2884.3579', '2604.3579', '−280', '.3579'],
      ['2888.3855', '2608.3855', '−280', '.3855'],
      ['2911.9238', '2631.9238', '−280', '.9238'],
      ['2977.8547', '2697.8547', '−280', '.8547'],
    ],
    matched: 16, total: 16,
    result: 'lifetimes fall by exactly 280 ps',
    scope: 'Wild-type CA4 to SLAC1 alone · 25/25 drop 50 ps.',
  },
  // #4745 PMC12402260, 41467_2025_63256_MOESM7_ESM.xlsx, “Figure 5J”.
  // Bortezomib E:F rows 4–10, 15–21, 26–32 and 37–43, excluding the
  // four 100% baselines. E26:F29 shown. g4 D15:F21 vs g11 D26:F32.
  // All shifts are within 8e−15 of whole points in the workbook XML.
  4745: {
    title: 'Bortezomib · viability %', source: 'Fig. 5j · g11 shown',
    colA: 'Replicate 2', colB: 'Replicate 3', shiftUnit: 'percentage points',
    rows: [
      ['88.93933', '86.93933', '−2', '.93933'],
      ['61.70037', '50.70037', '−11', '.70037'],
      ['33.14073', '45.14073', '+12', '.14073'],
      ['25.44366', '32.44366', '+7', '.44366'],
    ],
    matched: 28, total: 28,
    result: 'pairs share all 5 decimal places',
    scope: '4 groups × 7 doses · g4 and g11 share 21/21 endings.',
  },
  // #4746 PMC12218581, 41467_2025_60921_MOESM3_ESM.xlsx, “Figure5”.
  // RML2016.10A vs B: D4:D23 vs D28:D47 (N=10), K4:K23 vs K28:K47
  // (N=20). D9 vs D33 is the only miss (22.67 vs 20.31). K13:K23 vs
  // K37:K47 shift by −16 at two decimals. Rows 13, 14, 15, 23 shown.
  // All 80 vertices in Fig. 5a,b,e,f fit within 0.013 PDF point on page 5.
  4746: {
    title: 'TcssAMR80 accuracy · %', source: 'Fig. 5 · N=20 shown',
    colA: 'RML2016.10A', colB: 'RML2016.10B', shiftUnit: 'percentage points',
    rows: [
      ['53.84', '37.84', '−16', '.84'],
      ['54.58', '38.58', '−16', '.58'],
      ['56.97', '40.97', '−16', '.97'],
      ['60.17', '44.17', '−16', '.17'],
    ],
    matched: 39, total: 40,
    result: 'pairs share both decimal digits',
    scope: 'N=10 misses at −10 dB. Last 11 at N=20 drop by 16.',
  },
}

function ease(p: number, start: number, duration: number) {
  const t = Math.max(0, Math.min(1, (p - start) / duration))
  return t * t * (3 - 2 * t)
}

const teal = '#007267'
const muted = '#716772'
const digitWidth = 16 * 0.6 // IBM Plex Mono

export function Offsets({ id, progress }: { id: number; progress: number }) {
  const example = examples[id]
  if (!example) return null
  const { title, source, colA, colB, rows, matched, total, result, scope } = example
  const tally = ease(progress, 0.62, 0.22)
  const caption = `${matched} of ${total} ${result}`
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${title}, ${source}. ${colA} to ${colB}: ${rows.map(r => r[2]).join(', ')} ${example.shiftUnit ?? 'points'}. ${caption}. ${scope}`}
      fontFamily="DM Sans, sans-serif" fill="#21172a" fontSize="14">
      <text x="20" y="25" fontWeight="700" fontSize="15">{title}</text>
      <text x="340" y="25" fill={muted} textAnchor="end">{source}</text>
      <path d="M20 36H340" stroke="#d4cdbc" />
      <g textAnchor="middle" fontWeight="600">
        <text x="76" y="56">{colA}</text>
        <text x="180" y="56" fill={muted}>Shift</text>
        <text x="284" y="56">{colB}</text>
      </g>
      <g fontFamily="IBM Plex Mono, monospace" fontSize="16">
        {rows.map(([a, b, delta, tail], i) => {
          const reveal = ease(progress, 0.15 + i * 0.11, 0.14)
          const y = 80 + 25 * i
          return (
            <g key={i}>
              {[a, b].map((value, j) => {
                const x = j ? 264 : 56
                const prefix = value.slice(0, -tail.length)
                const suffix = value.slice(-tail.length)
                return (
                  <g key={j}>
                    <rect x={x} y={y - 16} width={digitWidth * tail.length * reveal} height="21" rx="3" fill="#d9eee6" />
                    <text x={x - digitWidth * prefix.length} y={y}>
                      {prefix}<tspan fill={reveal > 0.5 ? teal : undefined}>{suffix}</tspan>
                    </text>
                  </g>
                )
              })}
              <text x={168 + 12 * reveal} y={y} textAnchor="middle" fill="#cb3916"
                fontWeight="600" opacity={reveal}>{delta}</text>
            </g>
          )
        })}
      </g>
      <rect x="20" y="173" width="320" height="7" rx="2" fill="#e3dfd6" />
      <rect x="20" y="173" width={320 * tally * matched / total} height="7" rx="2" fill={teal} />
      <g opacity={ease(progress, 0.74, 0.13)}>
        <text x="20" y="202" fontWeight="700" fontSize="15" fill={teal}>{caption}</text>
        <text x="20" y="223" fill={muted} fontSize="13">{scope}</text>
      </g>
    </svg>
  )
}
