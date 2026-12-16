// Finding #4628 · PMC12904247 · Fig. 8A · hep-83-466-s009.xlsx
// SHA-256 debf29a046a9ec368e0e3df7c56b45a46b98f300e9112e73da9217001f43c26f
// Join S4D B:F by sample ID to S4G B2:B91, preserving S4G order.
// np.random.seed(42) followed by np.random.normal(0, 1, 90).
// Fit the first 60 rows without an intercept, round weights to hundredths.
// Max absolute difference across all 90 is 1.973e-9 before display rounding.
const markers = ['SFN', 'MYOF', 'HOGA1', 'PECR', 'POSTN']
const weights = [0.24, 0.24, -0.24, -0.24, 0.33]
const drawWeight = 0.06
const examples = [
  {
    id: 'A1', draw: 0.4967141530112327, published: 0.116280985,
    values: [0.1545862420600185, 0.17684301952434558, 0.05121283721822062, 0.11013745534369217, 0.13836116],
    start: 0.18,
  },
  {
    id: 'A11', draw: -0.13826430117118466, published: 0.077405944,
    values: [0.16909081491148148, 0.10991689361379527, 0.02433299083522298, 0.12371636154559829, 0.16445999],
    start: 0.31,
  },
  {
    id: 'J9', draw: 0.5132674331133561, published: 0.083298449,
    values: [0.16406081112230134, 0.08525113362059242, 0.0994295155562225, 0.12529337469783347, 0.14121524],
    start: 0.55,
  },
].map(({ id, values, draw, published, start }) => ({
  id, published, start,
  sum: values.reduce((total, value, i) => total + value * weights[i], 0),
  noise: drawWeight * draw,
}))

const teal = '#007267'
const orange = '#cb3916'
const muted = '#716772'
const mono = 'IBM Plex Mono, monospace'
const ticks = Array.from({ length: 90 }, (_, i) => `M${21 + i * 3.45 + (i >= 60 ? 11 : 0)} 177v10`)

function phase(progress: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

export function Finding4628({ progress }: { id?: number; progress: number }) {
  const count = Math.floor(60 * phase(progress, 0.33, 0.55) + 30 * phase(progress, 0.55, 0.7))

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Figure 8A. Multiply SFN and MYOF by 0.24, HOGA1 and PECR by −0.24, and POSTN by 0.33. Add 0.06 times the next standard normal draw from NumPy RandomState(42). Weights fitted on the first 60 tumors reproduce all 90 published PD-L1 readings, including the last 30, within 0.000000002. Examples show six decimal places."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      <text x="20" y="18" fontWeight="700">Fig. 8A · PD-L1 staining in 90 tumors</text>
      {markers.map((marker, i) => (
        <g key={marker} transform={`translate(${44 + i * 68} 0)`} textAnchor="middle">
          <text y="39" fontSize="13" fontWeight="600" fill={muted}>{marker}</text>
          <text y="60" fontFamily={mono} opacity={phase(progress, i * 0.025, i * 0.025 + 0.09)}>
            {weights[i] < 0 ? '−' : '+'}{Math.abs(weights[i]).toFixed(2)}
          </text>
        </g>
      ))}
      <g fill={orange} opacity={phase(progress, 0.1, 0.2)}>
        <text x="20" y="79" fontFamily={mono} fontWeight="600">np.random.seed(42)</text>
        <path d="M181 74h20l-5 -4m5 4-5 4" stroke={orange} fill="none" strokeWidth="1.5" />
        <text x="340" y="79" textAnchor="end" fontWeight="600">90 normal draws</text>
      </g>
      <path d="M20 88H340" stroke="#d8d3c9" />
      <g fontSize="13" fontWeight="600" fill={muted} textAnchor="middle">
        <text x="20" y="105" textAnchor="start">ID</text>
        <text x="80" y="105">5 markers</text>
        <text x="155" y="105" fill={orange}>Draw × {drawWeight}</text>
        <text x="235" y="105">Total</text>
        <text x="312" y="105" fill={teal}>PD-L1</text>
      </g>
      {examples.map(({ id, sum, noise, published, start }, i) => (
        <g key={id} transform={`translate(0 ${124 + 21 * i})`} fontFamily={mono} fontSize="12" textAnchor="middle">
          <text x="20" textAnchor="start" fill={muted}>{id}</text>
          <text x="80" opacity={phase(progress, start, start + 0.05)}>{sum.toFixed(6)}</text>
          <g fill={orange} opacity={phase(progress, start + 0.03, start + 0.09)}>
            <text x="118">{noise < 0 ? '−' : '+'}</text>
            <text x="157">{Math.abs(noise).toFixed(6)}</text>
          </g>
          <g opacity={phase(progress, start + 0.07, start + 0.12)}>
            <text x="196">=</text>
            <text x="235">{(sum + noise).toFixed(6)}</text>
          </g>
          <g fill={teal} fontWeight="600">
            <text x="274" opacity={phase(progress, start + 0.11, start + 0.15)}>≈</text>
            <text x="312">{published.toFixed(6)}</text>
          </g>
        </g>
      ))}
      <g strokeWidth="2.2">
        <path d={ticks.join('')} stroke="#d8d3c9" />
        <path d={ticks.slice(0, count).join('')} stroke={teal} />
      </g>
      <g fontSize="13" fill={muted} textAnchor="middle">
        <text x="123" y="203">First 60 · fit weights</text>
        <text x="289" y="203">Last 30 · test</text>
      </g>
      <text x="180" y="227" textAnchor="middle" fontWeight="700" fill={teal}
        opacity={phase(progress, 0.69, 0.78)}>90 / 90 match within 0.000000002</text>
    </svg>
  )
}
