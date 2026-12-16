// PMC6675628, Table 5. The four CIBERSORT input sheets are identical
// within each pair. First three non-zero values from rows 4 and 7.
const pairs = [
  { a: 'G4-2', b: 'G4-3', genes: 18400, clusters: 10, values: ['0.007293489', '0.001775367', '0.005157686'] },
  { a: 'C-PA-1', b: 'C-PA-2', genes: 32738, clusters: 12, values: ['0.043229094', '0.048918916', '0.039893039'] },
]

export function Tumors({ progress }: { progress: number }) {
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Four tumor samples form two identical pairs. G4-2 and G4-3 share 184,000 measurements. C-PA-1 and C-PA-2 share 392,856."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill="#21172a">
      {pairs.map(({ a, b, genes, clusters, values }, i) => {
        const t = Math.max(0, Math.min(1, (progress - i * 0.42 - 0.03) / 0.43))
        const n = Math.floor(t * genes) * clusters
        return (
          <g key={a} transform={`translate(0 ${i * 99})`} textAnchor="middle">
            {[a, b].map((label, j) => (
              <g key={label} transform={`translate(${j ? 268 : 92} 0)`}>
                <text y="23" fontWeight="650">{label}</text>
                {values.map((v, k) => (
                  <text key={v} y={42 + k * 17} fontFamily="IBM Plex Mono, monospace"
                    fill={j && t > k * 0.15 ? '#007267' : undefined}>{v}</text>
                ))}
              </g>
            ))}
            {values.map((v, k) => t > k * 0.15 && <text key={v} x="180" y={42 + k * 17} fill="#007267">=</text>)}
            <rect x="19" y="83" width="322" height="4" fill="#e6e0d7" />
            <rect x="19" y="83" width={322 * t} height="4" fill="#007267" />
            <text x="180" y="100" fontSize="12" fill="#645b69">{n.toLocaleString('en-US')} matching entries</text>
          </g>
        )
      })}
      <text x="180" y="225" textAnchor="middle" fontWeight="650" fill="#007267">Four tumors · two distinct sets of values</text>
    </svg>
  )
}
