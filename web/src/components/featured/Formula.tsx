// Finding 1043, Source Data 1. The first step reconstructs Extended 9!A19
// from Figure 6. Other columns also require the audit's row-shifted step.
const terms = [
  { cell: 'K17', value: '1,731.31', x: 72 },
  { cell: 'B17', value: '1,141.80', x: 180 },
  { cell: 'A17', value: '50.37', x: 288 },
]

function ease(progress: number, start: number, duration: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / duration))
  return t * t * (3 - 2 * t)
}

export function Formula({ progress }: { progress: number }) {
  const solve = ease(progress, 0.55, 0.16)
  const match = ease(progress, 0.75, 0.11)
  return (
    <svg
      viewBox="0 0 360 240"
      width="100%"
      display="block"
      role="img"
      aria-label="Aged mouse data. The sum of 1,731.31 and 1,141.80 minus 50.37, divided by two, gives 1,411.37. This matches cell A19 in the adult mouse experiment."
      fill="#21172a"
      fontFamily="DM Sans, sans-serif"
      fontSize="13"
      textAnchor="middle"
    >
      <text x="18" y="25" textAnchor="start" fontSize="14" fontWeight="650">Aged mice</text>
      <text x="342" y="25" textAnchor="end" fill="#716878">Figure 6</text>

      <path d="M18 35H342V56H18Z" fill="#eee9df" />
      <path d="M18 35H342V82H18Z M18 56H342 M126 35V82 M234 35V82" fill="none" stroke="#d4cdbc" />
      {terms.map(({ cell, value, x }, i) => {
        const travel = ease(progress, 0.06 + i * 0.115, 0.24)
        const arrow = `M${x} 87v19m-4-4 4 4 4-4`
        return (
          <g key={cell}>
            <rect x={x - 53.5} y="56.5" width="107" height="25" fill="#ffd6b7" opacity={ease(travel, 0, 0.35) * (1 - solve)} />
            <text x={x} y="50" fontFamily="IBM Plex Mono, monospace" fontSize="12">{cell}</text>
            <path d={arrow} stroke="#bcb1a3" fill="none" />
            <path d={arrow} stroke="#e74a23" strokeWidth="1.6" pathLength="1"
              strokeDasharray="1" strokeDashoffset={1 - travel} fill="none" />
            <g fontFamily="IBM Plex Mono, monospace" fontWeight="500" fontSize="15">
              <text x={x} y="74">{value}</text>
              <text x={x} y="126" fill="#645b69" opacity={1 - ease(travel, 0.2, 0.35)}>{cell}</text>
              <text x={x} y={74 + 52 * travel} fill="#cb3916" stroke="#fffcf4" strokeWidth="4"
                paintOrder="stroke" opacity={ease(travel, 0.34, 0.18)}>{value}</text>
            </g>
          </g>
        )
      })}
      <g fontFamily="IBM Plex Mono, monospace" fontWeight="500" fontSize="15">
        <text x="126" y="126">+</text>
        <text x="234" y="126">−</text>
        <path d="M31 135H329" stroke="#21172a" strokeWidth="1.3" />
        <text x="180" y="154">2</text>
      </g>

      <path d="M18 171H342" stroke="#d4cdbc" />
      <text x="92" y="191" fill="#645b69">Calculated</text>
      <text x="267" y="191" fill="#645b69">Adult mice · Ext. 9, A19</text>
      <g fontFamily="IBM Plex Mono, monospace" fontSize="21" fontWeight="600">
        <text x="92" y="218" opacity={1 - ease(solve, 0, 0.3)} fill="#7a716f">?</text>
        <text x="92" y={210 + 8 * solve} opacity={ease(solve, 0.3, 0.7)}>1,411.37</text>
        <text x="267" y="218">1,411.37</text>
      </g>
      <g opacity={match} fill="#007267">
        <circle cx="180" cy="209" r={14 * match} />
        <path d="M174 206H186M174 212H186" stroke="#fffcf4" strokeWidth="2" strokeLinecap="round" />
        <path d="M41 225H143M216 225H318" stroke="#007267" strokeWidth="2"
          pathLength="1" strokeDasharray="0.5" strokeDashoffset={0.5 * (1 - match)} />
      </g>
    </svg>
  )
}
