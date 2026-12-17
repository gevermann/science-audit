import type { curveChecks, recordings, scaled } from './SeriesData'

// Homepage Top-10 explainers, wired in through `seriesCatalog` and the
// `scaled`, `curveChecks` and `recordings` lookups in Series.tsx. Each source
// workbook was downloaded from the publisher (static-content.springer.com)
// and compared against the SHA-256 in its finding's verification script.
// Raw values are copied from the workbook cells and stored once.

export const frontpageACatalog: Record<number, string> = {
  9212: 'DOI_10.1038_s41560-021-00971-x',
  4870: 'PMID34616058',
  9130: 'PMID36352221',
  9138: 'DOI_10.1038_s41560-022-00988-w',
}

// Zero-based reading index and source value for each vertex.
const vertices = (values: number[]) => values.map((v, i) => `${i},${v}`).join(' ')

// #9212 · DOI_10.1038_s41560-021-00971-x · 41560_2021_971_MOESM16_ESM.xlsx
// (sha256 0fe0e507…2770) and 41560_2021_971_MOESM2_ESM.xlsx (79d55298…4515).
// Both workbooks hold only typed constants, no formulas. Plot current density
// (A/cm²) in reading order, OCV region last, 16 readings per curve.
// · Loading: MOESM16 'a_HiSPEC 9100' F4:F19 (0.3 mg/cm²) vs A4:A19 (0.1 mg/cm²).
//   Mean ratio 1.400013, spread 0.011%. The voltages G/B average 1.02414 and
//   the HFR columns I/D (14 readings) average 0.90911.
//   Largest |F − 1.4 × A| = 8e−6 A/cm².
// · Flow: MOESM2 'Suppl_Fig 4' F3:F18 (1000 sccm) vs A3:A18 (500 sccm).
//   Mean ratio 1.089992, spread 0.016%. Voltages G/B average 1.01532 and HFR
//   I/D (14 readings) 0.94568. Largest |F − 1.09 × A| = 6.5e−6 A/cm².
// Across the eight derived curve sets the constant ratios all hold at 16 rows
// (14 for HFR) with spreads from 2.5e−5 to 4.7e−3.
const loading01 = [
  2.049, 1.91357, 1.73261, 1.54697, 1.34973, 1.14334, 0.92754, 0.72437,
  0.53847, 0.37076, 0.23024, 0.12231, 0.05383, 0.01935, 0.000592361, 0.000594939,
]
const loading03 = [
  2.8686, 2.679, 2.42565, 2.16576, 1.88963, 1.60068, 1.29855, 1.01412,
  0.75386, 0.51906, 0.32234, 0.17124, 0.07537, 0.02709, 0.000829306, 0.000832915,
]
const flow500 = [
  3.0517, 2.85, 2.58048, 2.304, 2.01024, 1.70285, 1.38144, 1.07885,
  0.80198, 0.55219, 0.34291, 0.18217, 0.08018, 0.02882, 0.00088224, 0.00088608,
]
const flow1000 = [
  3.32635, 3.1065, 2.81272, 2.51136, 2.19116, 1.8561, 1.50577, 1.17594,
  0.87416, 0.60189, 0.37377, 0.19856, 0.0874, 0.03141, 0.000961642, 0.000965827,
]

const fuelCell: NonNullable<typeof scaled[number]> = {
  title: 'Polarization curves · Current density',
  a: 'Higher curve', b: 'Baseline', scaledLabel: 'Baseline × factor',
  operation: 'Multiply each baseline current by one factor',
  result: 'All 16 readings match in both pairs',
  tolerance: 'Voltage and resistance also scale by constants',
  scales: i => [1, i === 0 ? 1.4 : 1.09],
  plots: [
    { label: '0.3/0.1 mg/cm² · ×1.40', last: 15, low: 0, high: 3, lines: [
      vertices(loading03),
      vertices(loading01),
    ] },
    { label: '1000/500 sccm · ×1.09', last: 15, low: 0, high: 3.5, lines: [
      vertices(flow1000),
      vertices(flow500),
    ] },
  ],
}

// #4870 · PMID34616058 · 41586_2021_3870_MOESM2_ESM.xlsx 'Fig. 2g' (sha256
// 96292f82…ef7d) and 41586_2021_3870_MOESM3_ESM.xlsx 'Fig. 3f' (49436a65…f976).
// T-2.8 is 2g H3:H144 and C-2.5 is 3f E3:E144, both 142 typed constants.
// 3f = factor × 2g within 0.00001 in runs of constant factor. Show two peaks of
// this pair: rows 28–43 at 1.50 (16 readings) and rows 91–105 at 0.86 (15).
// Across all four T/C pairs (2g E/B, H/E, K/H, N/K) 503 of 568 values sit in
// runs of 7–18 rows at one non-unit factor and 65 are equal.
const peak1 = [
  1.03696, 8.19505, 19.20083, 31.85925, 46.38747, 56.19836, 64.18411, 66.07342,
  63.65534, 56.80348, 46.02665, 34.97293, 25.62478, 16.4792, 6.9776, 0.58798,
]
const peak1Control = [
  1.55545, 12.29257, 28.80124, 47.78887, 69.5812, 84.29754, 96.27616, 99.11013,
  95.48301, 85.20522, 69.03997, 52.4594, 38.43717, 24.7188, 10.46641, 0.88196,
]
const peak2 = [
  1.02032, 5.38287, 16.5719, 32.79609, 50.44345, 67.3656, 80.1375, 85.69025,
  79.49636, 66.87737, 49.76912, 31.3397, 16.42488, 5.7241, 1.27725,
]
const peak2Control = [
  0.87748, 4.62927, 14.25183, 28.20463, 43.38137, 57.93442, 68.91825, 73.69362,
  68.36687, 57.51454, 42.80144, 26.95214, 14.12539, 4.92273, 1.09843,
]

const platinum: NonNullable<typeof scaled[number]> = {
  title: 'Figs. 2g and 3f · Platinum intensity',
  a: 'Fig. 3f · C-2.5', b: 'Fig. 2g · T-2.8', scaledLabel: 'T-2.8 × factor',
  operation: 'Multiply each peak by its own factor',
  result: 'Both peaks match at every reading',
  tolerance: 'Within 0.00001 · 503 of 568 values, four pairs',
  scales: i => [1, i === 0 ? 1.5 : 0.86],
  plots: [
    { label: 'Rows 28–43 · ×1.50', last: 15, low: 0, high: 100, lines: [
      vertices(peak1Control),
      vertices(peak1),
    ] },
    { label: 'Rows 91–105 · ×0.86', last: 14, low: 0, high: 100, lines: [
      vertices(peak2Control),
      vertices(peak2),
    ] },
  ],
}

// #9130 · PMID36352221 · 41586_2022_5346_MOESM8_ESM.xlsx 'Figure 4g' (sha256
// a7df855e…0227), Efficiency (%) in column B, time (h) in column A. No formulas.
// Each later run equals an earlier run at all digits, in order:
//   rows 85–119 (175.6–270.8 h) = rows 2–36 (0.4–38.4 h), 35 readings
//   rows 120–124 (273.6–284.8 h) = rows 72–76 (139.2–150.4 h), 5 readings
//   rows 125–133 (287.6–310.0 h) = rows 59–67 (102.8–125.2 h), 9 readings
// That covers all 49 readings from 175.6 h. The last reading, 13.20813 %, is
// 96.75 % of the first, 13.65168 %. Store each shared run once.
const firstRun = [
  13.65168, 13.63052, 13.50028, 13.42984, 13.3665, 13.73618, 13.65878,
  13.44745, 13.3912, 13.37714, 13.35953, 13.33838, 13.32432, 13.31025,
  13.31366, 13.30315, 13.29264, 13.28554, 13.29264, 13.28554, 13.27858,
  13.27858, 13.27148, 13.25742, 13.25032, 13.24336, 13.24691, 13.23271,
  13.23271, 13.2293, 13.23626, 13.28909, 13.32787, 13.34889, 13.37005,
]
const secondRun = [
  13.69386, 13.35599, 13.24691, 13.19762, 13.19407,
]
const thirdRun = [
  13.23626, 13.23271, 13.2151, 13.20813, 13.20459, 13.20459, 13.19052,
  13.20813, 13.20813,
]

// Each pair uses a single y scale throughout the comparison.
function pairedLines(title: string, result: string, labels: [string, string][], rows: number[][]): NonNullable<typeof recordings[number]> {
  const plots = rows.map((row, i) => {
    const low = Math.min(...row)
    const span = Math.max(...row) - low
    return {
      labels: labels[i],
      points: row.map((n, k) => [130 * k / (row.length - 1), 1 - (n - low) / span]),
    }
  })
  return { title, result, plots, marks: 'lines' }
}

export const frontpageARecordings: typeof recordings = {
  9130: pairedLines('Fig. 4g · Efficiency over 310 h', 'All 49 late readings repeat earlier ones', [
    ['0.4–38.4 h', '175.6–270.8 h'], ['139.2–150.4 h', '273.6–284.8 h'], ['102.8–125.2 h', '287.6–310.0 h'],
  ], [firstRun, secondRun, thirdRun]),
}

// #9138 · DOI_10.1038_s41560-022-00988-w · 41560_2022_988_MOESM6_ESM.xlsx
// 'Current-Voltage' (sha256 66c5e6e2…7453), no formulas. Rows 2–36 (35 readings):
// A/B = PNNL-FeNC initial current and voltage, E/F = FeNC_TaTiOx/KB initial.
// A = 0.91 × E and B = F + 0.006 V at 35 of 35 rows (A/E 0.9099999999999998 to
// 0.9100000000000001, B − F within 1.1e−16 of 0.006). Both curves reverse at
// rows 17 and 33. The post-ADT control (column C) is a constant multiple of A
// within each of eight row blocks (not plotted here).
// Plot voltage against current. Current runs to 1,800 and voltage 0.44–0.93 V
// over 320 × 82 units, so 6 mV is one unit. Points are rounded to 0.01.
const controlCurrent = [
  9.16825, 9.17826, 12.2304, 14.42532, 18.01345, 22.40693, 26.84136,
  32.31046, 38.77783, 46.45459, 54.96582, 64.4826, 74.68461, 86.67204,
  99.3902, 98.8897, 129.5931, 166.075, 207.8895, 257.3571, 314.2139,
  375.2203, 443.7524, 513.8497, 579.2514, 651.2415, 729.365, 805.3318,
  876.8214, 953.68, 1027.754, 1024.114, 1219.582, 1411.683, 1636.635,
]
const controlVoltage = [
  0.92656, 0.92623, 0.91704, 0.90741, 0.89764, 0.88785, 0.87887,
  0.8692, 0.85949, 0.84968, 0.84007, 0.83092, 0.82242, 0.81294,
  0.8042, 0.80414, 0.78639, 0.76904, 0.75303, 0.73614, 0.7194,
  0.70442, 0.68853, 0.67195, 0.65708, 0.64198, 0.62617, 0.60949,
  0.59455, 0.57879, 0.56399, 0.5641, 0.52663, 0.48978, 0.4561,
]
const headlineCurrent = [
  10.075, 10.086, 13.44, 15.852, 19.795, 24.623, 29.496,
  35.506, 42.613, 51.049, 60.402, 70.86, 82.071, 95.244,
  109.22, 108.67, 142.41, 182.5, 228.45, 282.81, 345.29,
  412.33, 487.64, 564.67, 636.54, 715.65, 801.5, 884.98,
  963.54, 1048.0, 1129.4, 1125.4, 1340.2, 1551.3, 1798.5,
]
const headlineVoltage = [
  0.92056, 0.92023, 0.91104, 0.90141, 0.89164, 0.88185, 0.87287,
  0.8632, 0.85349, 0.84368, 0.83407, 0.82492, 0.81642, 0.80694,
  0.7982, 0.79814, 0.78039, 0.76304, 0.74703, 0.73014, 0.7134,
  0.69842, 0.68253, 0.66595, 0.65108, 0.63598, 0.62017, 0.60349,
  0.58855, 0.57279, 0.55799, 0.5581, 0.52063, 0.48378, 0.4501,
]

const polarization = (current: number[], voltage: number[]) =>
  current.map((c, i) => `${(320 * c / 1800).toFixed(2)},${(82 * (voltage[i] - 0.44) / 0.49).toFixed(2)}`).join(' ')

export const frontpageACurveChecks: typeof curveChecks = {
  9138: {
    title: 'Fig. 5 · Initial polarization curves',
    labels: ['PNNL-FeNC', 'FeNC + Ta–TiOx/KB'],
    plots: [{
      caption: 'Voltage against current · 35 readings',
      scaleX: 1 / 0.91, rise: -82 * 0.006 / 0.49,
      lines: [
        polarization(controlCurrent, controlVoltage),
        polarization(headlineCurrent, headlineVoltage),
      ],
    }],
    operation: 'Current ÷ 0.91 · voltage − 0.006 V',
    example: '9.168 → 10.075 · 0.92656 → 0.92056',
    result: 'All 35 readings match',
    detail: 'Both reversals, at readings 16 and 32, repeat',
  },
}

export const frontpageAScaled: typeof scaled = { 9212: fuelCell, 4870: platinum }
