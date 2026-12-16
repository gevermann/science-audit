import type { ImageCompareData } from '../ImageComparator'

// The two sources are the same unannotated crops shown on the detail page.
// Only fade between views that have already been aligned for comparison.
const pairs: Record<number, [string, string, string, boolean]> = {
  3777: ['2c · Liproxstatin-1', '3d · Clophosome', 'Follow the branching gaps in the tissue', true],
  3778: ['3f · Vehicle', '4f · Aging control', 'The bright cells along the top line up', true],
  3779: ['1b · With TLR7', '6c · Without TLR7', 'The same pattern of nuclei and vessels', false],
  4051: ['5a · ITA', '7a · EPA', 'The EPA panel enlarges part of the ITA view', false],
  3323: ['4b · Three months', '5b · Five weeks', 'Same branches, different scale bars', true],
  3342: ['2K · M2-EXO', '5E · miR-cn EXO', 'Follow the diagonal row of bright cells', true],
  3382: ['2c · 20 ms', '3a · 5 ms', 'Compare the dots beside the central vessel', true],
  2191: ['Control', 'Treatment', 'Follow the dark spots along the right edge', true],
  3272: ['2k · Week 15', '4g · Week 9', 'Blue nuclei align after rotating and scaling', false],
  3226: ['2d · Recovery', '3g · Control', 'Aligned crops reveal the same red clusters', true],
  1147: ['Block miR-210-3p', 'Raise miR-141-3p', 'Compare the clusters around the pale center', true],
  2944: ['Pancreatic cells', 'Breast cells', 'The same specks appear in both wells', true],
  3355: ['1f · Three months', '4c · Six months', 'Compare the forked pink band on the left', false],
}

function ease(p: number, a: number, b: number) {
  const t = Math.max(0, Math.min(1, (p - a) / (b - a)))
  return t * t * (3 - 2 * t)
}

export function PairedCrops({ id, progress, pair, onError }: {
  id: number
  progress: number
  pair: ImageCompareData
  onError: () => void
}) {
  const [a, b, cue, aligned] = pairs[id]
  const join = ease(progress, 0.1, 0.3) - ease(progress, 0.75, 0.94)
  const reveal = ease(progress, 0.38, 0.66)
  const emphasis = join * (1 - 2 * reveal)
  const split = aligned ? 0 : 52 * emphasis

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={pair.panel_a_label + ' and ' + pair.panel_b_label + '. ' + cue}
      fontFamily="DM Sans, sans-serif" fill="#21172a" fontSize="14" fontWeight="600">
      {[a, b].map((label, i) => {
        const overlay = aligned ? join : 0
        const width = 160 + 164 * overlay + (i ? -split : split)
        const x = 14 + (i ? 172 * (1 - overlay) + split : 0) + 4 * overlay
        const focus = i ? -emphasis : emphasis
        return (
          <g key={label}>
            <text x={i ? 266 : 94} y="25" textAnchor="middle" fill={focus > 0.45 ? '#b13216' : '#21172a'}>{label}</text>
            <image href={i ? pair.panel_b_url : pair.panel_a_url}
              x={x} y="37" width={width} height="155" preserveAspectRatio="xMidYMid meet"
              opacity={aligned && i ? 1 - join * (1 - reveal) : 1}
              onError={onError} />
          </g>
        )
      })}
      <path d="M14 201H346" stroke="#d8d3c9" />
      <text x="180" y="224" textAnchor="middle" fontSize="13.5">{cue}</text>
    </svg>
  )
}
