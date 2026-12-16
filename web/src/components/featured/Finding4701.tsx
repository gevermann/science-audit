// Finding #4701 · PMC6941981 · 41467_2019_13691_MOESM3_ESM.xlsx · sheet “Fig. 1”
// Fig. 1c H₂-TPR: Cu1Fe1Mg4-MMO Z53:AA117 and Cu4Fe1Mg4-MMO AD134:AE198.
// [Cu1 °C, Cu4 °C, shared signal] in sheet order. AA − 26 = AE for all
// 65 pairs at five decimals. The temperature gaps vary from 53.87 to 62.49 °C.
const readings = [
  [249.64850, 312.13718, 1.06326], [250.68163, 312.97537, 1.22536], [251.61861, 313.84802, 1.38646],
  [252.56136, 314.73212, 1.56851], [253.47974, 315.58319, 1.77304], [254.51648, 316.45059, 1.97389],
  [255.47098, 317.32916, 2.19159], [256.39063, 318.20685, 2.42762], [257.39600, 319.06174, 2.67431],
  [258.37912, 320.00684, 2.94164], [259.32413, 320.87833, 3.23264], [260.31955, 321.76770, 3.55173],
  [261.24142, 322.63345, 3.86509], [262.15140, 323.48016, 4.20173], [263.22556, 324.33459, 4.55933],
  [264.10474, 325.26025, 4.92357], [265.08606, 326.17307, 5.26991], [266.03378, 327.09811, 5.60701],
  [266.97354, 327.90576, 5.93065], [267.90436, 328.81201, 6.21749], [268.93283, 329.64487, 6.49802],
  [269.86905, 330.44464, 6.79278], [270.85181, 331.35336, 7.09593], [271.80939, 332.23090, 7.39111],
  [272.81619, 333.12903, 7.68436], [273.70972, 333.97751, 7.94098], [274.70496, 334.83060, 8.17610],
  [275.74680, 335.68661, 8.37313], [276.69293, 336.41351, 8.53435], [277.66016, 337.29068, 8.67514],
  [278.65610, 338.17062, 8.79607], [279.55338, 339.03214, 8.89623], [280.49438, 339.85312, 8.97473],
  [281.58279, 340.70554, 9.03852], [282.52390, 341.45020, 9.10299], [283.53723, 342.30646, 9.16181],
  [284.54315, 343.11807, 9.21217], [285.45251, 343.94791, 9.25231], [286.50217, 344.80084, 9.28239],
  [287.45184, 345.61688, 9.30803], [288.43774, 346.45020, 9.32735], [289.45825, 347.32394, 9.33482],
  [290.41727, 348.17551, 9.32414], [291.41354, 348.98477, 9.30344], [292.31689, 349.79007, 9.28769],
  [293.37900, 350.62418, 9.26727], [294.34061, 351.42459, 9.23634], [295.31851, 352.26627, 9.19677],
  [296.29553, 353.04184, 9.14301], [297.32220, 353.92795, 9.07102], [298.32376, 354.70108, 8.98031],
  [299.33768, 355.47714, 8.87577], [300.35669, 356.35254, 8.76086], [301.35028, 357.10608, 8.63661],
  [302.33499, 357.89340, 8.50072], [303.24304, 358.73788, 8.35045], [304.23257, 359.57147, 8.18845],
  [305.20490, 360.31772, 8.01059], [306.19904, 361.16406, 7.83545], [307.16943, 361.97229, 7.65527],
  [308.10623, 362.70636, 7.46889], [309.12698, 363.54630, 7.26687], [310.04337, 364.30460, 7.04152],
  [311.06018, 365.04239, 6.77912], [312.03992, 365.90796, 6.49020],
]

const teal = '#007267'
const orange = '#cb3916'
const muted = '#716772'
const mono = 'IBM Plex Mono, monospace'
const x = (temperature: number) => 20 + (temperature - 245) * 2.6
const y = (signal: number) => 158 - signal * 9.5
const [cu1, cu4, maximum] = readings.reduce((a, b) => a[2] > b[2] ? a : b)
const samples = readings.map(([a, b, signal]) => ({ left: x(a), right: x(b), height: y(signal) }))
// Only the maxima are 57.87 °C apart. Move each point to its partner's
// temperature without changing the signal or interpolating new readings.
function profile(alignment: number) {
  return samples.map(({ left, right, height }) =>
    `${left + (right - left) * (1 - alignment)},${height}`).join(' ')
}
const reference = profile(1)
const original = profile(0)

function phase(progress: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

export function Finding4701({ progress }: { id?: number; progress: number }) {
  const align = phase(progress, 0.2, 0.55)
  const count = Math.floor(phase(progress, 0.55, 0.83) * samples.length)
  const complete = count === samples.length
  const point = samples[count]
  const caption = progress < 0.55
    ? 'Align Cu4 to Cu1 in reading order'
    : complete
      ? `${count} / ${samples.length} signals match in reading order`
      : `Checking signal ${count + 1} of ${samples.length}`
  const moving = align === 1 ? reference : align === 0 ? original : profile(align)

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Figure 1c. Cu1 peaks at 289.46 °C and Cu4 at 347.32 °C. Their temperatures differ by varying amounts. In reading order, all 65 Cu1 peak signals minus 26 equal the corresponding Cu4 signals."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <g fontWeight="600">
        <path d="M20 20H39" stroke={teal} strokeWidth="3" />
        <text x="46" y="25">Cu1</text>
        <text x="80" y="25" fontFamily={mono}>{cu1.toFixed(2)} °C</text>
        <path d="M196 20H215" stroke={orange} strokeWidth="3" />
        <text x="222" y="25">Cu4</text>
        <text x="340" y="25" textAnchor="end" fontFamily={mono}>{cu4.toFixed(2)} °C</text>
      </g>
      <text x="20" y="52" fill={muted} fontSize="13">Fig. 1c · H₂-TPR</text>
      <text x={(x(cu1) + x(cu4)) / 2} y="48" textAnchor="middle" fontFamily={mono}
        fill={orange} fontWeight="600">ΔT {(cu4 - cu1).toFixed(2)} °C</text>
      <path d={`M${x(cu4)} 55H${x(cu1)}l5 -4m-5 4 5 4`} fill="none" stroke={orange} strokeWidth="1.5" />
      <path d={`M${x(cu1)} 60V158M${x(cu4)} 55V158`} stroke="#c8c1b5" strokeDasharray="3 3" />
      <path d="M20 158H340 M20 182H340" stroke="#d4cdbc" />
      <g fontFamily={mono} fill={muted} fontSize="12">
        {[250, 275, 300, 325, 350].map(t => (
          <g key={t}>
            <path d={`M${x(t)} 158v4`} stroke="#bcb5ab" />
            <text x={x(t)} y="175" textAnchor="middle">{t}</text>
          </g>
        ))}
        <text x="340" y="175" textAnchor="end">°C</text>
      </g>
      <g fill="none" strokeLinejoin="round" strokeLinecap="round">
        <polyline points={original} stroke={orange} strokeWidth="2" strokeDasharray="3 4" opacity={0.35 * align} />
        <polyline points={reference} stroke={teal} strokeWidth={3 + 3 * align} />
        <polyline points={moving} stroke={orange} strokeWidth={3 - 0.6 * align} />
      </g>
      <circle cx={x(cu1)} cy={y(maximum)} r={4 + 2 * align} fill={teal} />
      <circle cx={x(cu4) + (x(cu1) - x(cu4)) * align} cy={y(maximum)} r="4" fill={orange} />
      {progress >= 0.55 && !complete && (
        <circle cx={point.left} cy={point.height} r="4" fill="#21172a" stroke="#fffcf4" strokeWidth="1.5" />
      )}
      <text x="20" y="202" fontWeight="600">Peak signal</text>
      <text x="340" y="202" textAnchor="end" fontFamily={mono} fontSize="15" fontWeight="600">
        <tspan fill={teal}>{(maximum + 26).toFixed(5)}</tspan> − 26 = <tspan fill={orange}>{maximum.toFixed(5)}</tspan>
      </text>
      <text x="20" y="225" fontWeight="700" fontSize="15" fill={complete ? teal : '#21172a'}>
        {caption}
      </text>
    </svg>
  )
}
