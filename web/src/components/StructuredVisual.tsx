export interface VisualStat {
  label: string
  value: string
  note?: string
  tone?: 'crimson' | 'teal' | 'amber' | 'neutral'
}

export interface VisualCell {
  text: string
  tone?: 'crimson' | 'teal' | 'amber' | 'muted' | 'strong'
  mono?: boolean
}

export interface VisualTable {
  headers: string[]
  align?: ('left' | 'right' | 'center')[]
  rows: (string | VisualCell)[][]
}

export interface MidpointGraphic {
  kind: 'midpoint_demo'
  label: string
  unit: string
  x1: number
  x2: number
  midpoint: number
  semTwo: number
  semThree: number
  dropPct: string
}

export interface RankShiftGraphic {
  kind: 'rank_shift'
  leftTitle: string
  rightTitle: string
  entries: {
    team: string
    leftRank: number
    leftScore: string
    rightRank: number
    rightScore: string
    highlight?: boolean
  }[]
}

export interface BarCompareGraphic {
  kind: 'bar_compare'
  label: string
  items: {
    name: string
    value: number
    display: string
    tone: 'crimson' | 'teal' | 'amber'
    note?: string
  }[]
}

export interface StructuredVisualData {
  kicker?: string
  title: string
  subtitle?: string
  stats?: VisualStat[]
  graphic?: MidpointGraphic | RankShiftGraphic | BarCompareGraphic
  table?: VisualTable
  caption?: string
}

function MidpointDiagram({ g }: { g: MidpointGraphic }) {
  const min = g.x1 - (g.x2 - g.x1) * 0.42
  const max = g.x2 + (g.x2 - g.x1) * 0.42
  const toX = (v: number) => 70 + ((v - min) / (max - min)) * 560
  const mX = toX(g.midpoint)
  const x1 = toX(g.x1)
  const x2 = toX(g.x2)
  const sem2Left = toX(g.midpoint - g.semTwo)
  const sem2Right = toX(g.midpoint + g.semTwo)
  const sem3Left = toX(g.midpoint - g.semThree)
  const sem3Right = toX(g.midpoint + g.semThree)

  return (
    <div className="sv-graphic">
      <div className="sv-graphic-label">{g.label}</div>
      <svg viewBox="0 0 700 185" role="img" aria-label={g.label} className="sv-svg">
        {/* Axis */}
        <line x1="60" y1="54" x2="640" y2="54" stroke="#d9dad6" strokeWidth="1.5" />
        {/* Real readings S and T */}
        <circle cx={x1} cy="54" r="6" fill="#111827" />
        <text x={x1} y="34" textAnchor="middle" className="sv-svg-mono" fill="#111827">
          {g.x1.toLocaleString('en-US')}
        </text>
        <text x={x1} y="75" textAnchor="middle" className="sv-svg-sub" fill="#58616d">
          Col S (rep 1)
        </text>

        <circle cx={x2} cy="54" r="6" fill="#111827" />
        <text x={x2} y="34" textAnchor="middle" className="sv-svg-mono" fill="#111827">
          {g.x2.toLocaleString('en-US')}
        </text>
        <text x={x2} y="75" textAnchor="middle" className="sv-svg-sub" fill="#58616d">
          Col T (rep 2)
        </text>

        {/* Exact midpoint U */}
        <line x1={mX} y1="42" x2={mX} y2="162" stroke="#ab203a" strokeDasharray="3 3" strokeOpacity="0.45" />
        <circle cx={mX} cy="54" r="7" fill="#ab203a" />
        <text x={mX} y="20" textAnchor="middle" className="sv-svg-mono" fill="#ab203a" fontWeight="600">
          {g.midpoint.toLocaleString('en-US')} = (S + T) / 2
        </text>
        <text x={mX} y="75" textAnchor="middle" className="sv-svg-sub" fill="#ab203a">
          Col U (exact midpoint)
        </text>

        {/* 2-replicate SEM */}
        <text x="60" y="110" className="sv-svg-sub" fill="#404b57">
          2-input SEM (S, T)
        </text>
        <line x1={sem2Left} y1="118" x2={sem2Right} y2="118" stroke="#076e66" strokeWidth="3" />
        <line x1={sem2Left} y1="111" x2={sem2Left} y2="125" stroke="#076e66" strokeWidth="2" />
        <line x1={sem2Right} y1="111" x2={sem2Right} y2="125" stroke="#076e66" strokeWidth="2" />
        <circle cx={mX} cy="118" r="4" fill="#076e66" />
        <text x={sem2Right + 10} y="122" className="sv-svg-mono" fill="#076e66">
          ±{g.semTwo.toLocaleString('en-US')}
        </text>

        {/* 3-replicate SEM */}
        <text x="60" y="148" className="sv-svg-sub" fill="#404b57">
          3-input SEM (S, T, U)
        </text>
        <line x1={sem3Left} y1="156" x2={sem3Right} y2="156" stroke="#ab203a" strokeWidth="3" />
        <line x1={sem3Left} y1="149" x2={sem3Left} y2="163" stroke="#ab203a" strokeWidth="2" />
        <line x1={sem3Right} y1="149" x2={sem3Right} y2="163" stroke="#ab203a" strokeWidth="2" />
        <circle cx={mX} cy="156" r="4" fill="#ab203a" />
        <text x={sem3Right + 10} y="160" className="sv-svg-mono" fill="#ab203a" fontWeight="600">
          ±{g.semThree.toLocaleString('en-US')} ({g.dropPct})
        </text>
      </svg>
    </div>
  )
}

function RankShiftDiagram({ g }: { g: RankShiftGraphic }) {
  return (
    <div className="sv-graphic">
      <div className="sv-rank-grid">
        <div>
          <div className="sv-graphic-label">{g.leftTitle}</div>
          {g.entries
            .slice()
            .sort((a, b) => a.leftRank - b.leftRank)
            .map((e) => (
              <div className={'sv-rank-row ' + (e.highlight ? 'accent' : '')} key={'l-' + e.team}>
                <span className="sv-rank-num">#{e.leftRank}</span>
                <span className="sv-rank-team">{e.team}</span>
                <span className="sv-rank-val">{e.leftScore}</span>
              </div>
            ))}
        </div>
        <div className="sv-rank-arrow" aria-hidden="true">
          →
        </div>
        <div>
          <div className="sv-graphic-label">{g.rightTitle}</div>
          {g.entries
            .slice()
            .sort((a, b) => a.rightRank - b.rightRank)
            .map((e) => (
              <div className={'sv-rank-row ' + (e.highlight ? 'accent' : '')} key={'r-' + e.team}>
                <span className="sv-rank-num">#{e.rightRank}</span>
                <span className="sv-rank-team">{e.team}</span>
                <span className="sv-rank-val">{e.rightScore}</span>
              </div>
            ))}
        </div>
      </div>
    </div>
  )
}

function BarCompareDiagram({ g }: { g: BarCompareGraphic }) {
  const max = Math.max(...g.items.map((i) => i.value), 1)
  return (
    <div className="sv-graphic">
      <div className="sv-graphic-label">{g.label}</div>
      <div className="sv-bars">
        {g.items.map((item) => (
          <div key={item.name} className="sv-bar-row">
            <div className="sv-bar-head">
              <span>{item.name}</span>
              <strong className={'sv-tone-' + item.tone}>{item.display}</strong>
            </div>
            <div className="sv-bar-track">
              <i
                className={'sv-fill-' + item.tone}
                style={{ width: Math.max(4, (item.value / max) * 100) + '%' }}
              />
            </div>
            {item.note && <div className="sv-bar-note">{item.note}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}

export function StructuredVisual({
  data,
  embedded = false,
}: {
  data: StructuredVisualData
  embedded?: boolean
}) {
  return (
    <div className={embedded ? 'sv-embedded' : 'sv-card'}>
      {data.kicker && <div className="sv-subkicker">{data.kicker}</div>}
      {data.title && <h4 className="sv-title">{data.title}</h4>}
      {data.subtitle && <p className="sv-sub">{data.subtitle}</p>}

      {data.stats && data.stats.length > 0 && (
        <div className="sv-stats">
          {data.stats.map((s) => (
            <div key={s.label} className={'sv-stat ' + (s.tone ? 'sv-stat-' + s.tone : '')}>
              <div className="sv-stat-val">{s.value}</div>
              <div className="sv-stat-label">{s.label}</div>
              {s.note && <div className="sv-stat-note">{s.note}</div>}
            </div>
          ))}
        </div>
      )}

      {data.graphic?.kind === 'midpoint_demo' && <MidpointDiagram g={data.graphic} />}
      {data.graphic?.kind === 'rank_shift' && <RankShiftDiagram g={data.graphic} />}
      {data.graphic?.kind === 'bar_compare' && <BarCompareDiagram g={data.graphic} />}

      {data.table && (
        <div className="sv-table-wrap">
          <table className="sv-table">
            <thead>
              <tr>
                {data.table.headers.map((h, i) => (
                  <th key={i} style={{ textAlign: data.table?.align?.[i] || 'left' }}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.table.rows.map((row, ri) => (
                <tr key={ri}>
                  {row.map((cell, ci) => {
                    const c: VisualCell = typeof cell === 'string' ? { text: cell } : cell
                    return (
                      <td
                        key={ci}
                        style={{ textAlign: data.table?.align?.[ci] || 'left' }}
                        className={[
                          c.mono ? 'sv-mono' : '',
                          c.tone ? 'sv-cell-' + c.tone : '',
                        ]
                          .filter(Boolean)
                          .join(' ')}
                      >
                        {c.text}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data.caption && <p className="sv-caption">{data.caption}</p>}
    </div>
  )
}
