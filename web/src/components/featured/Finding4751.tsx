// Finding #4751 · PMID30305731 · Nature Fig. 1 · DOI 10.1038/s41586-018-0594-0
// 41586_2018_594_MOESM5_ESM.xlsx · Sheet1 A3:A10, H3:I10 = J3:K10
// (16/16 numeric literals, 2010 and 2050). I11 and K11 are separate totals.
// SHA-256 ddb36d5fcc6835221ad6c27a654dc1318c9e1f8a5c201bff7b34e4a5c72b19c9
// Oxford Research Archive · report_env_0508_upload.xlsx · report_env!A2:I1048290
// SHA-256 482bdbf32eb670725409bba9e9d7d77844dc20890d136ff813f127d77fcbb4c9
// SSP2, full_w, BMK, phos, World. Divide BAU 2050 column I by REF 2010
// total I115996. Total I122157, then in Fig. 1 order I122752, I122297,
// I122437, I122910, I123063, I122594, other crops (remainder), I123221.
const baseline = 17848.768721003573
const total = 27451.70715503869
const staples = 8962.4278398790957
const legumes = 378.65134087807178
const nuts = 107.38848444159372
const produce = 4544.869190630191
const oils = 1857.9038537393226
const sugar = 1137.8793836913367
const animal = 6814.8375191398327
const other = total - staples - legumes - nuts - produce - oils - sugar - animal

const ink = '#21172a'
const muted = '#716772'
const orange = '#cb3916'
const teal = '#007267'
const mono = 'IBM Plex Mono, monospace'
const percent = (value: number) => value.toFixed(2) + '%'
const statedPhosphorus = 153.80
const scale = 250 / statedPhosphorus

const groups = [
  { label: 'Staples', plotted: 54.99, amount: staples, fill: ink },
  { label: 'Legumes', plotted: 0.17, amount: legumes, fill: '#a39ba6' },
  { label: 'Nuts and seeds', plotted: 0.61, amount: nuts, fill: '#e0d9da' },
  { label: 'Fruit and vegetables', plotted: 25.30, amount: produce, fill: '#8c818f' },
  { label: 'Vegetable oils', plotted: 7.55, amount: oils, fill: '#c9bfc8' },
  { label: 'Sugar', plotted: 6.40, amount: sugar, fill: '#67596e' },
  { label: 'Other crops', plotted: 22.77, amount: other, fill: '#afa6b1' },
  { label: 'Animal products', plotted: 33.66, amount: animal, fill: '#755483' },
].map(group => ({ ...group, archive: 100 * group.amount / baseline }))
const plottedSum = groups.reduce((sum, group) => sum + group.plotted, 0)
const archiveSum = 100 * total / baseline

function Stack({ y, blend = 0 }: { y: number; blend?: number }) {
  let x = 20
  return groups.map(({ label, plotted, archive, fill }) => {
    const width = scale * (plotted + (archive - plotted) * blend)
    const left = x
    x += width
    return <rect key={label} x={left} y={y} width={width} height="16" fill={fill} />
  })
}

function phase(progress: number, start: number, end: number) {
  const t = Math.max(0, Math.min(1, (progress - start) / (end - start)))
  return t * t * (3 - 2 * t)
}

export function Finding4751({ progress }: { id?: number; progress: number }) {
  const slide = phase(progress, 0.22, 0.43)
  const blend = phase(progress, 0.43, 0.69)
  const reveal = phase(progress, 0.69, 0.78)

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Figure 1 gives nitrogen and phosphorus identical shares for all eight food groups in 2010 and 2050. Both 2050 bars sum to 151.45% of 2010 use. The stated totals are 151.35% for nitrogen and 153.80% for phosphorus. Oxford’s archived phosphorus data give 50.21% for staples and 38.18% for animal products, with a total of 153.80%."
      fontFamily="DM Sans, sans-serif" fontSize="14" fill={ink}>
      <text x="20" y="23" fontWeight="700">Fig. 1 · All 8 food groups match in both years</text>
      <g fontSize="13" fill={muted}>
        <text x="20" y="42">2050 fertilizer use as % of 2010</text>
        <text x="340" y="42" textAnchor="end">Bar sum</text>
      </g>
      <g fontWeight="600">
        <text x="20" y="63">Nitrogen</text>
        <text x="20" y="104">Phosphorus</text>
        <g textAnchor="end" fontSize="13">
          <text x="270" y="63" fill={muted}>Stated <tspan fontFamily={mono}>151.35%</tspan></text>
          <text x="270" y="104" fill={orange}>Stated <tspan fontFamily={mono}>{percent(statedPhosphorus)}</tspan></text>
        </g>
        <Stack y={69} />
        <Stack y={110} />
        <g textAnchor="end" fontFamily={mono}>
          <text x="340" y="82">{percent(plottedSum)}</text>
          <text x="340" y="123">{percent(plottedSum)}</text>
        </g>
        <path d="M270 108v20" stroke={orange} strokeWidth="2" />
        <path d={`M270 128v${39 * slide}`} stroke={orange} strokeDasharray="3 3" />
        <g opacity={slide}>
          <Stack y={110 + 41 * slide} blend={blend} />
        </g>
        <text x="20" y="145" opacity={phase(progress, 0.4, 0.48)}>Phosphorus · Oxford archive</text>
        <g opacity={reveal} fill={teal}>
          <path d="M270 149v20" stroke={teal} strokeWidth="2" />
          <text x="340" y="164" textAnchor="end" fontFamily={mono}>{percent(archiveSum)}</text>
        </g>
      </g>
      <g fill={muted} fontSize="13">
        <text x="20" y="185">Phosphorus</text>
        <text x="229" y="185" textAnchor="end">Fig. 1</text>
        <text x="340" y="185" textAnchor="end" opacity={slide}>Oxford</text>
      </g>
      {[groups[0], groups[7]].map(({ label, plotted, archive, fill }, i) => (
        <g key={label} transform={`translate(0 ${205 + i * 20})`} fontWeight="600">
          <rect x="20" y="-10" width="10" height="10" fill={fill} />
          <text x="37">{label}</text>
          <g textAnchor="end" fontFamily={mono}>
            <text x="229">{percent(plotted)}</text>
            <g opacity={phase(progress, 0.44 + 0.12 * i, 0.56 + 0.12 * i)}>
              <path d="M246 -5h24l-5 -4m5 4-5 4" stroke={orange} strokeWidth="1.5" fill="none" />
              <text x="340" fill={teal}>{percent(archive)}</text>
            </g>
          </g>
        </g>
      ))}
    </svg>
  )
}
