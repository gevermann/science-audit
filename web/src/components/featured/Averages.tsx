import { useId } from 'react'
import { sensor, survival } from './SourceRows'

export const averagesCatalog: Record<number, string> = {
  3454: 'PMC8169200',
  3853: 'PMC6368552',
  3297: 'PMC6728375',
  3267: 'PMC8131593',
  3462: 'PMC11286534',
  1347: 'PMC7611962',
  3363: 'PMC10382535',
  3854: 'PMC6754459',
  3762: 'PMC11186790',
  4130: 'PMC9588060',
  3274: 'PMC6940392',
  3916: 'PMC6277446',
  3807: 'PMC6702226',
  3808: 'PMC7052193',
  3763: 'PMC6707268',
  4616: 'PMC11069524',
  4645: 'PMC12075613',
  9008: 'DOI_10.1038_s41560-020-0666-x',
  9194: 'PMID29743679',
  8875: 'PMC7979729',
  8517: 'PMC11785918',
  8521: 'PMC11926090',
}

// Each example is from the finding's original source workbook. The entire
// panel's result is stated separately from the selected row's comparison.
type Partition = {
  label: string
  total: number
  segments: { label: string; count: number; color: string }[]
  // Optional ordered per-slot segment index; defaults to contiguous segments.
  slots?: number[]
}

type Midpoint = {
  title: string
  source: string
  inputs: [string, string]
  cells: [string, string, string]
  value: string
  errorBar?: string
  note?: string
  groups: [label: string, matches: number, total: number][]
  partition?: Partition
  layout?: 'grid'
  // Third value is √(a × b): halfway between the inputs on a log scale.
  formula?: 'geometric'
  result: string
}

const orange = '#cb3916'
const teal = '#007267'
const mintTag = '#9be8d8'
const coralTag = '#ff6b42'
const goldTag = '#f4b942'
const muted = '#645b69'
const mono = 'IBM Plex Mono, monospace'
const rule = '#d4cdbc'

const midpoints: Record<number, Midpoint> = {
  // DOI_10.1038_s41560-020-0666-x, 41560_2020_666_MOESM4_ESM.xlsx, sheet
  // Acetone (Supplementary Fig. 19), Cu/C-6 AA6:AC13, example AA11:AC11.
  // Ordered by potential (-0.5 V to -1.2 V, rows 6 to 13):
  // R6 +1.2, R7 mid-1.0, R8 +1.2, R9 +1.4, R10 -1.8, R11 mid, R12 +1.0, R13 +0.9.
  9008: {
    title: 'Acetone FE · Cu/C-6', source: 'Supp. Fig. 19 · −1.0 V',
    inputs: ['5.83137', '9.78377'], cells: ['AA11', 'AB11', 'AC11'], value: '7.80757',
    note: 'Trial 3 = mean of trials 1 and 2',
    groups: [],
    partition: {
      label: 'All 8 Cu/C-6 potentials (−0.5 to −1.2 V)',
      total: 8,
      segments: [
        { label: '0.1-step offset', count: 6, color: mintTag },
        { label: 'Midpoint', count: 1, color: coralTag },
        { label: 'Mid − 1.0', count: 1, color: goldTag },
      ],
      slots: [0, 2, 0, 0, 0, 1, 0, 0],
    },
    result: '8 of 8 Cu/C-6 potentials are algebraically linked',
  },
  // PMID29743679, 41586_2018_110_MOESM13_ESM.xlsx. ED Figure 5i2 F7:H14
  // (Tie2-cre;Notch1fl/fl, example Anf F7:H7): H = √(F × G) within 2.3e-15
  // for 7 of 8 genes, while the arithmetic mean of F7 and G7 is 1.123039.
  // ED Figure 5i G13 (Hey2, Nrg1tm/tm) is the arithmetic mean of F13 and H13.
  9194: {
    title: 'Anf · embryo pools', source: 'ED Fig. 5i2 · rounded',
    inputs: ['1.225219', '1.020859'], cells: ['F7', 'G7', 'H7'], value: '1.118381',
    formula: 'geometric',
    note: 'Log-scale halfway · arithmetic mean 1.123039',
    groups: [['ED 5i2 · √(a×b)', 7, 8], ['ED 5i · (a+b)/2', 1, 8]],
    result: 'Pool 3 = √(pool 1 × pool 2) in 7 of 8',
  },
  // PMC7979729, 41467_2021_21758_MOESM6_ESM.xlsx, sheet Figure 3,
  // C31:C33 (CPP14) and the other eight cell lines D:K. |(r1 + r3) / 2 - r2|
  // is at most 5e-10, and |r1 - r2| and |r2 - r3| round to the SD in row 35.
  8875: {
    title: 'CPP14 · FTO mRNA', source: 'Fig. 3b',
    inputs: ['0.959264119', '0.447512535'], cells: ['C31', 'C33', 'C32'], value: '0.703388327',
    note: 'Midpoint to 5×10⁻¹⁰ · gap = printed SD 0.2559',
    groups: [['Midpoint', 9, 9], ['Gap = SD', 9, 9]],
    result: 'All 9 lines are exact mean ± SD triples',
  },
  // PMC11785918, jci-135-174910-s078.xlsx, Fig1F E2:G2 (LGG Tnfα). G = √(E × F)
  // within 7.2e-7 in all 28 Fig1F blocks and 40 more in Sfig1E (14 of 28),
  // Sfig3B (14 of 21), Fig5E (6 of 12), Fig4B (4 of 6) and Fig2H (2 of 4).
  8517: {
    title: 'Tnfα · LGG', source: 'Fig. 1F · 6 decimals',
    inputs: ['1.409079', '1.289004'], cells: ['E2', 'F2', 'G2'], value: '1.347705',
    formula: 'geometric',
    note: 'Log-scale halfway · arithmetic mean 1.349042',
    groups: [['Fig. 1F', 28, 28], ['Supp. 1E · 3B', 28, 49], ['Fig. 2H, 4B, 5E', 12, 22]],
    result: '68 blocks in six sheets: x₃ = √(x₁ × x₂)',
  },
  // PMC6707268, 41467_2019_11830_MOESM12_ESM.xlsx, Supplementary Fig.20b-j
  // E3:G154 (example E115:G115) and Fig.7 E3:G74. Apply the 0.01 Ct cap
  // before rounding to steps. Rows 48 and 152 on the supplement exceed it.
  // Other Ct triplets: Fig.5a D3:F72, Fig.5e D3:F48, Fig.6e C3:E10,
  // Supplementary Fig.5b-l C4:E89, 12b-k C3:E80, 15 D3:F72, 19b C3:E13
  // and Supplementary 20a C3:E24.
  3763: {
    title: 'Rice Ct · rounded', source: 'Supp. Fig. 20b–j',
    inputs: ['30.742623', '30.854767'], cells: ['E115', 'F115', 'G115'], value: '30.798695',
    note: 'Mean ± 0.00001 Ct steps · limit 0.01 · tolerance 10⁻¹¹',
    groups: [['Fig. 7', 28, 64], ['Fig. S20b–j', 90, 136], ['Other qPCR', 0, 292]],
    result: 'ChIP · 118 of 200 (43 means, 75 shifted)',
  },
  // PMC11069524, 41467_2024_47283_MOESM12_ESM.zip, datafile fig6.xlsx,
  // Fig 6a 10 layer A1:M16 (example G1:I1) and N1:P16. The 96 horizontal
  // and 91 vertical matches overlap at 42 positions.
  4616: {
    title: '10 mm sensor map', source: 'Fig. 6a',
    inputs: ['0.55066', '0.55318'], cells: ['G1', 'I1', 'H1'], value: '0.55192',
    note: 'Neighbour averages match within 0.000005',
    groups: [['A–M · means', 145, 208], ['N–P · random', 48, 48]],
    result: '193 of 256 · means or added 0.2 × RAND()',
  },
  // PMC12075613, 41467_2025_59571_MOESM6_ESM.xlsx, Figure 5 C94:E105.
  // E94:E103 use AVERAGE, while the two RPL18 rows E104:E105 are constants.
  4645: {
    title: 'PsbP · UnRNA', source: 'Fig. 5f · rounded',
    inputs: ['0.11991', '0.12587'], cells: ['C98', 'D98', 'E98'], value: '0.12289',
    note: 'Rep 3 = AVERAGE(C98:D98)',
    groups: [['UnRNA', 5, 6], ['InRNA', 5, 6]],
    result: '10 of 12 are means · RPL18 is the exception',
  },
  // PMC6368552, Figure 2 C1520:F1525 and five adjacent blocks.
  3853: {
    title: 'Catalyst runs', source: 'Fig. 2c · row 1523',
    inputs: ['53.2', '57.0'], cells: ['Run 2', 'Run 1', 'Run 3'], value: '55.1', errorBar: '1.9',
    // Figures 2c, 3 and S10: 34/36, 31/32 and 104/108.
    groups: [['Fig. 2c', 34, 36], ['Fig. 3', 31, 32], ['Fig. S10', 104, 108]],
    result: '169 of 176 sets at ± one error bar',
  },
  // PMC8131593, Sup Fig 5 L5:O7, Q5:T7, L12:O14, Q12:T14.
  3267: {
    title: 'TNF-α · ng/mL', source: 'Supp. Fig. 5a',
    inputs: ['0.10412', '0.16230'], cells: ['L5', 'L6', 'L7'], value: '0.13321',
    groups: [],
    partition: {
      label: 'All 16 replicate sets',
      total: 16,
      segments: [
        { label: 'Exact midpoint', count: 9, color: mintTag },
        { label: 'Within 0.00001', count: 7, color: goldTag },
      ],
    },
    result: '16 of 16 groups match within 0.00001',
  },
  // PMC11286534, Fig S10a S3:U502.
  3462: {
    title: 'Panc 04.03', source: 'Ext. Fig. 10a',
    inputs: ['193,120', '203,560'], cells: ['S4', 'T4', 'U4'], value: '198,340',
    layout: 'grid',
    groups: [['Panc 04.03', 100, 100], ['SU.86.86', 100, 100], ['PK-45H', 100, 100], ['Panc 02.03', 100, 100], ['SUIT-2', 100, 100]],
    result: 'exact midpoints',
  },
  // PMC10382535, figure 4c G6:I11 and O6:Q11. Uncoated group.
  3363: {
    title: 'Uncoated · 10 μm', source: 'Fig. 4c',
    inputs: ['1,114,350', '1,533,825'], cells: ['O6', 'P6', 'Q6'], value: '1,324,087.5',
    groups: [['Uncoated', 6, 6], ['Mitochondrial', 6, 6], ['Other groups', 0, 12]],
    result: '12 exact midpoints in two of four groups',
  },
  // PMC11186790, fig2i C:E, G:I and K:M, rows 2–8.
  3762: {
    title: 'Heart · rounded', source: 'Fig. 2i',
    inputs: ['0.974844', '1.009704'], cells: ['C2', 'D2', 'E2'], value: '0.992274',
    groups: [['Fig. 2i', 19, 21], ['Fig. S6a · aged', 16, 16], ['Fig. S7b · p21', 8, 8], ['Fig. S7c · p21', 5, 16]],
    result: 'Midpoints recur across four panels',
  },
  // PMC6940392, Figure 6 F:H, J:L and N:P, rows 17–19.
  3274: {
    title: 'Butyrate · Iγ1', source: 'Fig. 6d',
    inputs: ['1.4541', '2.1715'], cells: ['G17', 'H17', 'F17'], value: '1.8128',
    groups: [['Butyrate', 3, 3], ['Propionate', 3, 3], ['Both', 3, 3]],
    result: 'All nine first readings equal the mean',
  },
  // PMC6702226, Fig5d I4:K9.
  3807: {
    title: 'IL-2 · pg/mL', source: 'Fig. 5d · lymph node',
    inputs: ['1,720', '1,800'], cells: ['I6', 'J6', 'K6'], value: '1,760',
    // All of Fig. 5d, across six treatment groups, three signals and two tissues.
    groups: [['Lymph node', 18, 18], ['Spleen', 17, 18]],
    result: '35 of 36 sets within 1 part per million',
  },
}

function ease(p: number, start: number, duration: number) {
  const t = Math.min(1, Math.max(0, (p - start) / duration))
  return t * t * (3 - 2 * t)
}

// Aggregate tallies are grouped by outcome, not by spreadsheet position.
function Tally({ total, filled, columns, width, height }: {
  total: number; filled: number; columns: number; width: number; height: number
}) {
  const dx = width / columns
  const dy = height / Math.ceil(total / columns)
  const gap = Math.min(4, dx * 0.22)
  const cells = Array.from({ length: total }, (_, i) =>
    `M${(i % columns) * dx} ${Math.floor(i / columns) * dy}h${dx - gap}v${dy - gap}h-${dx - gap}Z`)
  return (
    <>
      <path fill="#e3dfd6" d={cells.join('')} />
      <path fill={teal} d={cells.slice(0, filled).join('')} />
    </>
  )
}

function Groups({ groups, layout, scan, count }: {
  groups: Midpoint['groups']; layout?: 'grid'; scan: number; count: number
}) {
  return (
    <>
      {groups.map(([label, matches, n], i) => {
        if (layout === 'grid') return (
          <g key={label} transform={`translate(${23 + i * 65} 122)`}>
            <Tally total={n} filled={Math.max(0, count - i * n)} columns={10} width={54} height={54} />
            <text x="26" y="69" fontSize="11.5" fill={muted}>{label}</text>
          </g>
        )
        const checked = Math.min(1, Math.max(0, scan * groups.length - i))
        const filled = Math.min(matches, Math.floor(checked * n))
        // Allow space for three-digit counts and wrap tallies at two units per cell.
        const width = Math.min(n >= 100 ? 140 : 148, n * 16)
        const columns = Math.ceil(n / Math.ceil(2 * n / width))
        return (
          <g key={label} transform={`translate(18 ${115 + (i + 0.5) * 83 / groups.length})`}>
            <text textAnchor="start" y="5" fontSize="13" fill={muted}>{label}</text>
            <g transform="translate(104 -6)">
              <Tally total={n} filled={filled} columns={columns} width={width} height={15} />
            </g>
            <text x="324" y="5" fontFamily={mono} fontSize="13" textAnchor="end" fill={filled ? teal : muted}>
              {checked > 0 ? filled : '–'} / {n}
            </text>
          </g>
        )
      })}
    </>
  )
}

function PartitionBar({ partition, scan }: { partition: Partition; scan: number }) {
  const { label, total, segments, slots } = partition
  const ordered: number[] = slots
    ? slots
    : [
        ...segments.flatMap((seg, segIdx) => Array.from({ length: seg.count }, () => segIdx)),
        ...Array.from({ length: Math.max(0, total - segments.reduce((s, x) => s + x.count, 0)) }, () => -1),
      ]
  const matchedTotal = ordered.filter(seg => seg >= 0).length
  const checkedCount = Math.floor(scan * total)
  const matchedSoFar = ordered.slice(0, checkedCount).filter(seg => seg >= 0).length
  const barWidth = 324
  const gap = total <= 10 ? 4 : 2.5
  const cellWidth = (barWidth - gap * (total - 1)) / total
  const tagSize = total <= 10 ? 7.5 : 5.5
  const tagInset = total <= 10 ? 2.5 : 2
  const legendOffsets = segments.reduce<number[]>((acc, _, i) => {
    if (i === 0) return [0]
    const prev = segments[i - 1]
    const prevWidth = 26 + (`${prev.label} (${prev.count})`).length * 6.2
    return [...acc, acc[i - 1] + prevWidth]
  }, [])
  return (
    <g textAnchor="start">
      <text x="18" y="134" fontSize="12.5" fill={muted}>{label}</text>
      <text x="342" y="134" textAnchor="end" fontFamily={mono} fontSize="13.5" fontWeight="650"
        fill={matchedSoFar ? teal : muted}>
        {scan > 0 ? matchedSoFar : '–'} / {total}
      </text>
      <g transform="translate(18 143)">
        {ordered.map((segIdx, i) => {
          const x = i * (cellWidth + gap)
          const active = i < checkedCount && segIdx >= 0
          return (
            <g key={i}>
              <rect x={x} y="0" width={cellWidth} height="22" rx="2.5" fill={active ? teal : '#e3dfd6'} />
              {active && (
                <rect
                  x={x + cellWidth - tagSize - tagInset}
                  y={tagInset}
                  width={tagSize}
                  height={tagSize}
                  rx="1.2"
                  fill={segments[segIdx].color}
                  stroke="#fffcf4"
                  strokeWidth="0.9"
                />
              )}
            </g>
          )
        })}
      </g>
      <g transform="translate(18 184)" fontSize="11.5" fill={muted}>
        {segments.map((seg, i) => (
          <g key={seg.label} transform={`translate(${legendOffsets[i]} 0)`} opacity={matchedSoFar === matchedTotal || scan > 0 ? 1 : 0.7}>
            <rect y="-9.5" width="11" height="11" rx="2" fill={teal} />
            <rect x="5.5" y="-8.5" width="4.5" height="4.5" rx="0.8" fill={seg.color} stroke="#fffcf4" strokeWidth="0.7" />
            <text x="15" y="0">{seg.label} ({seg.count})</text>
          </g>
        ))}
      </g>
    </g>
  )
}

function MidpointScene({ item, progress }: { item: Midpoint; progress: number }) {
  const { title, source, cells, inputs, value, groups, partition, result } = item
  const travel = ease(progress, 0.06, 0.23)
  const reveal = ease(progress, 0.27, 0.1)
  const scan = ease(progress, 0.36, 0.54)
  const total = partition ? partition.total : groups.reduce((sum, [, , n]) => sum + n, 0)
  const count = Math.floor(scan * total)
  return (
    <g>
      <text x="18" y="24" fontWeight="650" fontSize="15">{title}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <path d="M18 34H342 M18 115H342 M18 198H342" stroke={rule} />
      <path d="M65 88H295 M180 82V94" stroke="#b8afa4" />
      <g textAnchor="middle">
        {inputs.map((input, i) => {
          const x = i ? 295 : 65
          const point = x + (180 - x) * travel
          return (
            <g key={input}>
              <text x={x} y="52" fill={muted}>{cells[i]}</text>
              <text x={x} y="73" fontFamily={mono} fontSize="15">{input}</text>
              <circle cx={x} cy="88" r="3.5" />
              <path d={`M${x} 88H${point}`} stroke={orange} strokeWidth="2" />
              <circle cx={point} cy="88" r="4" fill={orange} />
              {item.errorBar && <text x={i ? 238 : 122} y="106" fill={orange}>{i ? '+' : '−'}{item.errorBar}</text>}
            </g>
          )
        })}
        <text x="180" y="52" fill={teal} fontWeight="600">{item.formula === 'geometric' ? 'Geometric mean' : 'Halfway'} · {cells[2]}</text>
        <text x="180" y="73" fontSize="15" fontWeight="600" fill={teal} fontFamily={mono}>{reveal ? value : '?'}</text>
        <circle cx="180" cy="88" r={5 * reveal} fill={teal} />
        {item.note && <text x="180" y="108" fontSize="13" fill={muted}>{item.note}</text>}
        {partition
          ? <PartitionBar partition={partition} scan={scan} />
          : <Groups groups={groups} layout={item.layout} scan={scan} count={count} />}
      </g>
      <text x="18" y="224" fill={teal} fontSize="14" fontWeight="600">
        {item.layout === 'grid' ? (
          <><tspan fontFamily={mono} fontSize="16">{count} / {total}</tspan><tspan dx="9">{result}</tspan></>
        ) : scan === 1 ? result : 'How often does this repeat?'}
      </text>
    </g>
  )
}

// A row where some replicate cells equal the mean of the cells that remain.
type Imputed = {
  title: string
  source: string
  measured: [cell: string, value: number][]
  copies: [string, string]
  groups: Midpoint['groups']
  result: string
}

const imputed: Record<number, Imputed> = {
  // PMC11926090, 41467_2025_58090_MOESM6_ESM.xlsx, Fig. 3a row 5 (wheat −N−N).
  // D5 and F5 equal the mean of C5, E5, G5 and H5, as do 55 cells in 31 of the
  // 54 rows of Fig. 3a-c (18, 18, 13) and Fig. S6a-c (4, 1, 1).
  8521: {
    title: 'Wheat −N−N · nirK', source: 'Fig. 3a · row 5',
    measured: [['C5', 8181989.340723133], ['E5', 12810593.007195832], ['G5', 8421700.231959246], ['H5', 7046443.511554447]],
    copies: ['D5', 'F5'],
    groups: [['Fig. 3a · nirK', 9, 9], ['Fig. 3b · nirS', 9, 9], ['Fig. 3c · nosZ', 7, 9], ['Fig. S6a–c', 6, 27]],
    result: '55 cells equal their row mean · 31 of 54 rows',
  },
}

const grouped = (n: number) => n.toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ',')

function ImputedScene({ item, progress }: { item: Imputed; progress: number }) {
  const { title, source, measured, copies, groups, result } = item
  const travel = ease(progress, 0.06, 0.23)
  const reveal = ease(progress, 0.27, 0.1)
  const scan = ease(progress, 0.36, 0.54)
  const values = measured.map(([, value]) => value)
  const mean = values.reduce((sum, value) => sum + value, 0) / values.length
  const low = Math.min(...values)
  const at = (value: number) => 40 + 280 * (value - low) / (Math.max(...values) - low)
  const center = at(mean)
  return (
    <g>
      <text x="18" y="24" fontWeight="650" fontSize="15">{title}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <path d="M18 34H342 M18 115H342 M18 198H342" stroke={rule} />
      <path d="M40 88H320" stroke="#b8afa4" />
      <g textAnchor="middle">
        <text x="180" y="52" fill={teal} fontWeight="600">Mean of {measured.map(([cell]) => cell).join(', ')}</text>
        <text x="180" y="73" fontSize="15" fontWeight="600" fill={teal} fontFamily={mono}>{reveal ? grouped(mean) : '?'}</text>
        {measured.map(([cell, value]) => {
          const x = at(value)
          const point = x + (center - x) * travel
          return (
            <g key={cell}>
              <circle cx={x} cy="88" r="3.5" />
              <path d={`M${x} 88H${point}`} stroke={orange} strokeWidth="2" />
              <circle cx={point} cy="88" r="4" fill={orange} />
            </g>
          )
        })}
        <circle cx={center} cy="88" r={5 * reveal} fill={teal} />
        <circle cx={center} cy="88" r={9 * reveal} fill="none" stroke={teal} strokeWidth="1.5" />
        <text x="180" y="108" fontSize="13" fill={muted}>{copies.join(' and ')} equal the mean of the other {measured.length}</text>
        <Groups groups={groups} scan={scan} count={0} />
      </g>
      <text x="18" y="224" fill={teal} fontSize="14" fontWeight="600">
        {scan === 1 ? result : 'How often does this repeat?'}
      </text>
    </g>
  )
}

function averagePlot([first, second, third]: number[][], height: number) {
  const mean = first.map((n, i) => (n + second[i]) / 2)
  const low = Math.min(...first, ...second, ...third)
  const span = Math.max(...first, ...second, ...third) - low
  return [first, second, mean, third].map(values =>
    values.map((n, i) => `${(320 * i / (values.length - 1)).toFixed(2)},${(height * (1 - (n - low) / span)).toFixed(2)}`).join(' '))
}

const signals = [
  { name: 'Red', paths: averagePlot(sensor, 43) },
  { name: 'Far-red', paths: averagePlot(sensor.slice(3), 43) },
]
const mosquito = [{ name: 'Mosquito survival', paths: averagePlot(survival, 106) }]

function AverageTraces({ id, progress }: { id: number; progress: number }) {
  const clip = useId()
  const dual = id === 3454
  const plots = dual ? signals : mosquito
  const total = dual ? sensor[0].length : survival[0].length
  const calculate = ease(progress, 0.05, 0.35)
  const scan = ease(progress, 0.4, 0.5)
  const count = Math.floor(total * scan)
  const tolerance = dual ? '0.00003 in both colors' : '0.000006 percentage points'
  const label = dual ? 'Red and far-red signals, Extended Data 5d' : 'Mosquito survival, Figure S4b'
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${label}. Reading 3 is within ${tolerance} of the average of 1 and 2 at all ${total} times.`}
      fill="#21172a" fontFamily="DM Sans, sans-serif" fontSize="14">
      <defs>
        <clipPath id={clip}><rect x="-2" width={324 * calculate} y="-3" height="113" /></clipPath>
        <clipPath id={clip + 'scan'}><rect x="-2" width={324 * scan} y="-3" height="113" /></clipPath>
      </defs>
      <path d="M18 20h19" stroke={orange} strokeWidth="3" />
      <text x="44" y="25">Mean of 1 and 2</text>
      <path d="M196 20h19" stroke={teal} strokeWidth="3" />
      <text x="222" y="25">Reading 3</text>
      {plots.map(({ name, paths }, i) => (
        <g key={name} transform={`translate(20 ${55 + i * 69})`}>
          <text y="-6" fontWeight="600">{name}</text>
          <text x="320" y="-6" textAnchor="end" fill={muted}>{i === 0 && (dual ? 'Ext. Fig. 5d' : 'Fig. S4b')}</text>
          {paths.map((points, j) => (
            <polyline key={j} points={points} fill="none" strokeLinejoin="round" strokeLinecap="round"
              stroke={j < 2 ? '#a69d9c' : j === 2 ? orange : teal} strokeWidth={[1, 1, 4, 2][j]}
              clipPath={j < 2 ? undefined : `url(#${clip}${j === 3 ? 'scan' : ''})`}
              opacity={j < 2 ? 1 - 0.58 * calculate : 1} />
          ))}
        </g>
      ))}
      <path d="M18 178H342" stroke={rule} />
      <text x="18" y="201" fontWeight="650" fill={teal}>{count} / {total} time points match</text>
      <text x="18" y="222" fill={muted}>Within {tolerance}</text>
    </svg>
  )
}

type Comparison = {
  title: string
  headers: [string, string, string]
  rows: [string, string, string][]
  result: string
}

const comparisons: Record<number, Comparison> = {
  // PMC7611962, Remote Fig 2 Extended Data 4, F3:G13. Display rounded to 2 places.
  1347: {
    title: 'Fig. 2G · Cell counts, rounded',
    headers: ['CA1 (F)', 'Formula', 'ACC (G)'],
    rows: [
      ['67,325.85', 'F3 ÷ 3', '22,441.95'],
      ['57,664.36', 'F4 ÷ 3', '19,221.45'],
      ['59,150.98', 'F5 ÷ 3', '19,716.99'],
      ['89,319.48', 'F6 ÷ 3', '29,773.16'],
    ],
    result: 'All 9 ACC values equal the CA1 count ÷ 3',
  },
  // PMC6277446, Figure 4D C:AG, rows 32–41, selected days.
  3916: {
    title: 'Fig. 4d · Tumor volumes, columns C and AG',
    headers: ['Vehicle', 'Shift', 'Lovastatin'],
    rows: [
      ['300.124', '+5', '305.124'],
      ['500.124', '+5', '505.124'],
      ['1487.397', '−95', '1392.397'],
      ['1851.397', '−195', '1656.397'],
    ],
    result: 'Six shifts recur in 79 of 100 pairs',
  },
  // PMC9588060, Fig.5c C3/E3/F5 vs Fig.4e N17/E14 and Fig.1d G7.
  4130: {
    title: 'Fig. 5c · Collagen in control samples',
    headers: ['Control', 'Also in', 'Treatment'],
    rows: [
      ['13.221%', 'Fig. 4e', 'Ate-Grab'],
      ['8.647%', 'Fig. 4e', 'VEGF-Grab'],
      ['58.375%', 'Fig. 1d', 'Gemcitabine'],
    ],
    result: '62 distinct values in Fig. 5c recur elsewhere',
  },
}

function TableScene({ item, progress }: { item: Comparison; progress: number }) {
  const centers = [68, 166, 276]
  return (
    <>
      <text x="18" y="25" fontWeight="650">{item.title}</text>
      <rect x="18" y="40" width="324" height="28" fill="#eee9df" />
      <g textAnchor="middle">
        {item.headers.map((label, i) => <text key={label} x={centers[i]} y="59" fill={muted}>{label}</text>)}
        {item.rows.map(([first, action, last], i) => {
          const start = 0.04 + i * 0.68 / item.rows.length
          const travel = ease(progress, start, 0.15)
          const match = ease(progress, start + 0.12, 0.1)
          const y = 68 + (i + 0.5) * 128 / item.rows.length + 5
          return (
            <g key={first}>
              <rect x="18" width={324 * travel} y={y - 18} height="26" fill="#ffdbbd" opacity={1 - match} />
              <text x={centers[0]} y={y} fontFamily={mono}>{first}</text>
              <text x={centers[1]} y={y} fill={muted} opacity={1 - travel}>?</text>
              <text x={centers[1]} y={y} fill={orange} fontWeight="600" opacity={travel}>{action}</text>
              <text x={centers[2]} y={y} fontFamily={mono} fill={match ? teal : '#21172a'}>{last}</text>
              <path d={`M221 ${y + 6}h110`} stroke={teal} pathLength="1" strokeDasharray="1" strokeDashoffset={1 - match} />
            </g>
          )
        })}
      </g>
      <path d="M18 197H342" stroke={rule} />
      <text x="18" y="222" fill={teal} fontWeight="600" opacity={ease(progress, 0.78, 0.12)}>{item.result}</text>
    </>
  )
}

// PMC6728375, Fig. 6a, HYA 100 μM. PDF p. 9 vs Figure 6 B15:E15 and B15:I15.
const errors = [13.6649, 7.4961, 13.6898]
function ErrorBars({ progress }: { progress: number }) {
  const match = ease(progress, 0.69, 0.16)
  return (
    <>
      <text x="18" y="25" fontWeight="650">Fig. 6a · Standard error at 100 μM HYA</text>
      <path d="M18 38H342 M18 194H342" stroke={rule} />
      {[0, 1].map(i => (
        <path key={i} d={`M${196 + (i ? 1 : -1) * errors[0] * 5} 65v112`}
          stroke={teal} strokeDasharray="3 3" opacity={match} />
      ))}
      {['Published', '8 columns', '4 columns'].map((label, i) => {
        const draw = i === 0 ? 1 : ease(progress, i === 1 ? 0.1 : 0.4, 0.28)
        const span = errors[i] * 5 * draw
        const color = i === 1 ? orange : teal
        return (
          <g key={label} transform={`translate(0 ${65 + i * 49})`}>
            <text x="18" y="5">{label}</text>
            <path d="M119 0H273" stroke={rule} />
            <path d={`M${196 - span} -8v16m0 -8h${2 * span}m0 -8v16`} stroke={color} strokeWidth="2.5" />
            <circle cx="196" r="4.5" fill={color} />
            <text x="342" y="5" textAnchor="end" fill={color} fontFamily={mono} fontWeight="600" opacity={draw}>{errors[i].toFixed(2)}</text>
          </g>
        )
      })}
      <text x="18" y="221" fill={teal} fontWeight="600" opacity={match}>4 columns fit all 10 bars tested in 6a and 6b</text>
    </>
  )
}

// PMC7052193, Figures 1b (Sal A) and 1c, rows 4–11. Each offset is
// the third entry minus the mean of the first two, in worksheet order.
const offsets = [0.568, 0.246, 0.788, 0.326, 0.149, 0.568, 0.952, 0.538]
function Offsets({ progress }: { progress: number }) {
  return (
    <>
      <text x="18" y="25" fontWeight="650">Reading 3 minus the mean of 1 and 2</text>
      <path d="M18 38H342 M18 195H342" stroke={rule} />
      <text x="18" y="61">Fig. 1b</text>
      <text x="18" y="79" fill={muted}>Sal A</text>
      <text x="18" y="147">Fig. 1c</text>
      <text x="18" y="165" fill={muted}>3 series</text>
      {offsets.map((offset, i) => {
        const x = 86 + i * 33
        const draw = ease(progress, 0.04 + i * 0.08, 0.16)
        const height = offset * 55
        return (
          <g key={i}>
            <rect x={x} y={106 - height} width="22" height={height} fill={orange} />
            {[0, 1, 2].map(k => (
              <rect key={k} x={x + 8 * k} y="130" width="6" height={height * draw} fill={teal} />
            ))}
            <text x={x + 11} y="122" textAnchor="middle" fontSize="12" fontFamily={mono}>{offset.toFixed(3).slice(1)}</text>
          </g>
        )
      })}
      <text x="18" y="221" fill={teal} fontWeight="600" opacity={ease(progress, 0.78, 0.12)}>The same 8 adjustments in the same order</text>
    </>
  )
}

export function Averages({ id, progress }: { id: number; progress: number }) {
  if (id === 3454 || id === 3854) return <AverageTraces id={id} progress={progress} />
  const midpoint = midpoints[id]
  const comparison = comparisons[id]
  const copied = imputed[id]
  const label = midpoint
    ? [
        midpoint.title, midpoint.source,
        `${midpoint.inputs.join(' and ')} ${midpoint.formula === 'geometric' ? 'have geometric mean' : 'average to'} ${midpoint.value}, matching ${midpoint.cells[2]}`,
        midpoint.note,
        ...(midpoint.partition
          ? [
              `${midpoint.partition.label}: ${midpoint.partition.segments.map(s => `${s.label} ${s.count}`).join(', ')} of ${midpoint.partition.total}`,
            ]
          : midpoint.groups.map(([name, matching, n]) => `${name} ${matching} of ${n}`)),
        midpoint.result,
      ].filter(Boolean).join('. ') + '.'
    : copied
      ? [
          copied.title, copied.source,
          `${copied.copies.join(' and ')} equal the mean of ${copied.measured.map(([cell]) => cell).join(', ')}, ${grouped(copied.measured.reduce((sum, [, value]) => sum + value, 0) / copied.measured.length)}`,
          ...copied.groups.map(([name, matching, n]) => `${name} ${matching} of ${n}`),
          copied.result,
        ].join('. ') + '.'
    : comparison
      ? `${comparison.title}. ${comparison.result}.`
      : id === 3297
        ? 'The published standard error of 13.66 is close to 13.69 using four columns. Eight columns give 7.50.'
        : 'All three Figure 1c series repeat the eight adjustments to the third reading in Figure 1b.'
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img" aria-label={label}
      fill="#21172a" fontFamily="DM Sans, sans-serif" fontSize="14">
      {midpoint && <MidpointScene item={midpoint} progress={progress} />}
      {copied && <ImputedScene item={copied} progress={progress} />}
      {comparison && <TableScene item={comparison} progress={progress} />}
      {id === 3297 && <ErrorBars progress={progress} />}
      {id === 3808 && <Offsets progress={progress} />}
    </svg>
  )
}
