// Finding 3944. Source Data, sheet “Fig. 3”, W3:W102, compared in order
// with 100 consecutive draws from Python's random.Random(42).
const rows = [
  { cycle: 1, paper: '24.85097', generated: '24.85097', y: 95, start: 0.03 },
  { cycle: 2, paper: '23.74502', generated: '23.74502', y: 115, start: 0.16 },
  { cycle: 3, paper: '24.19505', generated: '24.19505', y: 135, start: 0.29 },
  { cycle: 99, paper: '25.44794', generated: '25.44794', y: 162, start: 0.68 },
  { cycle: 100, paper: '25.249', generated: '25.24940', y: 182, start: 0.81 },
]

// Sampled outputs for the fast stretch of the replay, cycles 4, 12, …, 92.
const samples = [
  '24.10178', '24.60964', '23.71170', '23.87409', '24.69367', '24.22090',
  '24.07711', '24.38302', '23.75778', '24.41214', '25.31608', '24.82940',
]

const orange = '#cb3916'
const teal = '#007267'
const muted = '#756b70'
const mono = '"IBM Plex Mono", monospace'
const clamp = (n: number) => Math.min(1, Math.max(0, n))
const ticks = Array.from({ length: 100 }, (_, i) => `M${21 + i * 3 + Math.floor(i / 10) * 2} 197v9`)
const allTicks = ticks.join('')

export function Seed({ progress }: { progress: number }) {
  const middle = clamp((progress - 0.42) / 0.26)
  const active = rows.find((row) => progress >= row.start && progress < row.start + 0.13)
  const streaming = progress >= 0.42 && progress < 0.68
  const output = streaming ? samples[Math.floor(middle * samples.length)] : active?.generated
  const count = rows.filter((row) => progress >= row.start + 0.095).length + Math.floor(middle * 95)
  const complete = count === 100

  return (
    <svg
      viewBox="0 0 360 240"
      width="100%"
      display="block"
      role="img"
      aria-label="Python seed 42 reproduces the first 99 values behind Figure 3e to five decimal places and the last to three."
      fontFamily={mono}
      fontSize={14}
      fill="#21172a"
    >
      <text x="20" y="24">
        rng = random.Random(<tspan fill={orange} fontWeight="600">42</tspan>)
      </text>
      <text x="20" y="44">rng.uniform(23.7, 25.5)</text>
      <path d="M226 39h17m-5-5 5 5-5 5" fill="none" stroke={orange} strokeWidth="1.5" />
      <text x="254" y="44" fill={orange} fontWeight="600">{output ?? (complete ? '100 draws' : '…')}</text>
      <path d="M20 56H340" stroke="#cfc9be" />
      <g fontFamily='"DM Sans", sans-serif' fontWeight="600" fontSize="13" fill={muted}>
        <text x="20" y="74">Cycle</text>
        <text x="91" y="74">Fig. 3e</text>
        <text x="211" y="74">Python</text>
      </g>
      <path d="M20 145H319" stroke="#cfc9be" strokeDasharray="2 4" />
      {rows.map(({ cycle, paper, generated, y, start }) => {
        const travel = clamp((progress - start - 0.024) / 0.07)
        const arrival = 1 - (1 - clamp((progress - start - 0.065) / 0.03)) ** 3
        const checked = clamp((progress - start - 0.095) / 0.024)
        const color = cycle === 100 ? orange : teal
        return (
          <g key={cycle}>
            <text x="57" y={y} textAnchor="end" fill={muted}>{cycle}</text>
            <text x="91" y={y}>{paper}</text>
            <text x="211" y={y} fill="#b9b2a8" opacity={1 - arrival}>—</text>
            {travel > 0 && travel < 1 && (
              <path
                d={`M327 39 Q339 39 339 52 V${y - 13} Q339 ${y - 5} 331 ${y - 5} H288`}
                fill="none" stroke={orange} strokeWidth="1.8" pathLength={1}
                strokeDasharray="0.2 1" strokeDashoffset={0.2 - travel * 1.2}
              />
            )}
            <g opacity={arrival} fill={color}>
              <text x={211 + 23 * (1 - arrival)} y={y} fontWeight="500">
                {generated.slice(0, paper.length)}
                <tspan fill={muted}>{generated.slice(paper.length)}</tspan>
              </text>
              {cycle === 100 ? (
                <text x="301" y={y} fontSize="19" opacity={checked}>≈</text>
              ) : (
                <path d={`M302 ${y - 5} l4 4 8 -9`} fill="none" stroke={color} strokeWidth="2"
                  pathLength={1} strokeDasharray="1" strokeDashoffset={1 - checked} />
              )}
            </g>
          </g>
        )
      })}
      <g strokeWidth="2">
        <path stroke="#dcd5ca" d={allTicks} />
        <path stroke={teal} d={ticks.slice(0, Math.min(count, 99)).join('')} />
        {complete && <path stroke={orange} d={ticks[99]} />}
      </g>
      <text x="20" y="226" fontFamily='"DM Sans", sans-serif' fontSize="14" fontWeight="600">
        {complete ? (
          <><tspan fill={teal}>99 match at five decimals</tspan><tspan fill={orange}> · 1 at three</tspan></>
        ) : count ? (
          `${count} / 100 cycles checked`
        ) : (
          'One random seed · 100 cycles'
        )}
      </text>
    </svg>
  )
}
