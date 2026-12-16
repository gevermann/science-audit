// Finding #4702 · PMC10696095 · Supplementary Fig. 1g
// 41467_2023_43705_MOESM6_ESM.xlsx · “Suppl Fig 1” · rows 5–41
// SHA-256 9501c2f6f3ca3cd3e8f38afc324c1e9eabbd31371d78834df747a327d3dbbffc
// G, L, Q and V equal the means of C:F, H:K, M:P and R:U respectively.
// AA matches W:Y rounded to AA's stored precision, excluding Z.
// B:G · Distance from center (µm), WT-1 through WT-5.
const readings = [
  [1.35, 504.952, 514.952, 511.952, 512.952, 511.202],
  [2.7, 584.893, 544.893, 541.893, 572.893, 561.143],
  [4.05, 535.292, 539.292, 536.292, 533.292, 536.042],
  [5.4, 632.708, 602.708, 589.708, 636.708, 615.458],
  [6.75, 637.956, 647.956, 644.956, 635.956, 641.706],
  [8.1, 812.597, 802.597, 709.597, 800.597, 781.347],
  [9.45, 710.0439, 700.0439, 667.0439, 708.0439, 696.2939],
  [10.8, 716.7336, 706.7336, 703.7336, 714.7336, 710.4836],
  [12.15, 717.9382, 707.9382, 704.9382, 717.9382, 712.1882],
  [13.5, 720.9821, 751.9821, 788.9821, 719.9821, 745.4821],
  [14.85, 722.5941, 720.5941, 717.5941, 730.5941, 722.8441],
  [16.2, 807.2367, 817.2367, 714.2367, 805.2367, 785.9867],
  [17.55, 735.875, 737.875, 734.875, 753.875, 740.625],
  [18.9, 840.5404, 845.5404, 742.5404, 838.5404, 816.7904],
  [20.25, 933.0938, 936.0938, 903.0938, 921.0938, 923.3438],
  [21.6, 725.3269, 745.3269, 772.3269, 723.3269, 741.5769],
  [22.95, 945.1821, 925.1821, 922.1821, 946.1821, 934.6821],
  [24.3, 851.823, 871.823, 898.823, 849.823, 868.073],
  [25.65, 941.233, 951.233, 948.233, 959.233, 949.983],
  [27, 1049.79, 1009.79, 1056.79, 1147.79, 1066.04],
  [28.35, 1047.555, 1041.555, 1038.555, 1085.555, 1053.305],
  [29.7, 1236.736, 1256.736, 1243.736, 1284.736, 1255.486],
  [31.05, 1155.944, 1255.944, 1252.944, 1193.944, 1214.694],
  [32.4, 1026.702, 1086.702, 1093.702, 1084.702, 1072.952],
  [33.75, 1048.715, 1098.715, 1095.715, 1090.715, 1083.465],
  [35.1, 1282.329, 1202.329, 1099.329, 1280.329, 1216.079],
  [36.45, 1403.76, 1303.76, 1300.76, 1301.76, 1327.51],
  [37.8, 1325.995, 1305.995, 1392.995, 1333.995, 1339.745],
  [39.15, 1447.047, 1497.047, 1494.047, 1455.047, 1473.297],
  [40.5, 1751.718, 1651.718, 1648.718, 1709.718, 1690.468],
  [41.85, 1829.489, 1809.489, 1846.489, 1837.489, 1830.739],
  [43.2, 1947.983, 1897.983, 1894.983, 1945.983, 1921.733],
  [44.55, 1973.707, 1903.707, 1910.707, 1991.707, 1944.957],
  [45.9, 1989.156, 1999.156, 1896.156, 1987.156, 1967.906],
  [47.25, 2038.756, 2108.756, 2005.756, 2136.756, 2072.506],
  [48.6, 1905.57, 2005.57, 2052.57, 1993.57, 1989.32],
  [49.95, 2031.998, 2131.998, 2128.998, 2059.998, 2088.248],
]

const teal = '#007267'
const orange = '#cb3916'
const muted = '#716772'
const mono = 'IBM Plex Mono, monospace'
const inputs = ['#67596e', '#a39ba6', '#8c818f', '#504657']
const x = (distance: number) => 20 + 320 * (distance - 1.35) / (49.95 - 1.35)
const y = (intensity: number) => 165 - (intensity - 450) * 0.04
const samples = readings.map(([distance, a, b, c, d, fifth]) => {
  const sum = a + b + c + d
  return { distance, values: [a, b, c, d], sum, mean: sum / 4, fifth }
})
const example = samples[19] // B24:G24, 27 µm
const traces = inputs.map((_, i) => samples.map(({ distance, values }) =>
  `${x(distance)},${y(values[i])}`).join(' '))
const average = samples.map(({ distance, mean }) => `${x(distance)},${y(mean)}`).join(' ')

function phase(progress: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

export function Finding4702({ progress }: { id?: number; progress: number }) {
  const add = phase(progress, 0.04, 0.21)
  const divide = phase(progress, 0.21, 0.31)
  const draw = phase(progress, 0.28, 0.46)
  const compare = phase(progress, 0.39, 0.47)
  const count = Math.floor(samples.length * phase(progress, 0.46, 0.7))
  const caption = count === samples.length
    ? `${count} / ${samples.length} distances match`
    : `Checking point ${count + 1} of ${samples.length}`

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Supplementary Figure 1g. At 27 µm the first four wild-type plant intensities sum to 4264.16. Dividing by four gives 1066.04, the value for WT-5. At all 37 distances the fifth plant matches the mean of plants 1 to 4 for wild type, p16 mock, p16 with 1% ethanol and 35S mock. For 35S with 1% ethanol it matches the rounded mean of plants 1 to 3 at all 37 distances."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="21" fontWeight="700">Wild type · Intensity at {example.distance} µm</text>
      <text x="340" y="21" textAnchor="end" fill={muted} fontSize="13">Supp. Fig. 1g</text>
      {inputs.map((color, i) => (
        <g key={color}>
          <g transform={`translate(${51 + i * 86} 0)`}>
            <path d="M-26 37h12" stroke={color} strokeWidth="2" />
            <text x="-9" y="41" fill={muted} fontSize="13">WT-{i + 1}</text>
            <text y="60" textAnchor="middle" fontFamily={mono}>{example.values[i].toFixed(2)}</text>
            {i < 3 && <text x="43" y="60" textAnchor="middle" fill={orange} fontWeight="700"
              opacity={phase(progress, 0.02 + i * 0.05, 0.1 + i * 0.05)}>+</text>}
          </g>
          <polyline points={traces[i]} fill="none" stroke={color} strokeLinejoin="round"
            strokeWidth="1.2" opacity={0.85 - 0.48 * draw} />
        </g>
      ))}
      <path d="M20 68H340 M20 169H340 M20 192H340" stroke="#d8d3c9" />
      <path d={`M20 68h${320 * add}`} stroke={orange} />
      <g fontFamily={mono} fontWeight="600">
        <g fill={orange} opacity={add}>
          <path d="M20 81h16" stroke={orange} strokeWidth="3" />
          <text x="42" y="86">{example.sum.toFixed(2)} ÷ 4 = <tspan opacity={divide}>{example.mean.toFixed(2)}</tspan></text>
        </g>
        <g fill={teal} opacity={compare}>
          <circle cx="232" cy="81" r="3.5" />
          <text x="242" y="86">WT-5</text>
          <text x="340" y="86" textAnchor="end">{example.fifth.toFixed(2)}</text>
        </g>
      </g>
      <path d={`M${x(example.distance)} 95V169`} stroke="#b8afa4" strokeDasharray="3 3" />
      <polyline points={average} fill="none" stroke={orange} strokeWidth="3" strokeLinejoin="round"
        pathLength="1" strokeDasharray="1" strokeDashoffset={1 - draw} />
      {samples.slice(0, count).map(({ distance, fifth }) => (
        <circle key={distance} cx={x(distance)} cy={y(fifth)} r="2.8" fill={teal} stroke="#fffcf4" strokeWidth="0.8" />
      ))}
      <text x="20" y="113" fill={teal} fontWeight="700" opacity={compare}>{caption}</text>
      <g fontSize="12" fill={muted} fontFamily={mono}>
        <text x="20" y="184">1.35 µm</text>
        <text x={x(example.distance)} y="184" textAnchor="middle">{example.distance} µm</text>
        <text x="340" y="184" textAnchor="end">49.95 µm</text>
      </g>
      <g opacity={phase(progress, 0.68, 0.78)}>
        <text x="20" y="209" fontWeight="700">In 4 groups, plant 5 equals the mean of 1–4.</text>
        <text x="20" y="228" fontSize="13">35S + 1% ethanol matches the rounded mean of 1–3.</text>
      </g>
    </svg>
  )
}
