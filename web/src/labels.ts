const labels: Record<string, string> = {
  unexplained_image_duplication: 'Unexplained image duplication',
  cross_paper_image_reuse: 'Cross-paper image reuse',
  vector_or_data_duplication: 'Vector or data duplication',
  synthetic_or_prng_data: 'Synthetic or PRNG data',
  impossible_statistics: 'Impossible statistics',
  miscalculation_or_reporting: 'Miscalculation or reporting error',
  wrong_target_reagent: 'Wrong-target reagent',
  retracted_source_dependency: 'Retracted source',
  legacy_cell_line: 'Legacy cell line',
  changes_or_invalidates_outcome: 'Changes outcome',
  undermines_key_figure: 'Undermines a key figure',
  methodological_concern: 'Methodological concern',
  minor_reporting_error: 'Minor reporting error',
  unknown: 'Impact unknown',
  preprint_or_other: 'Preprint or other',
}
export function label(value: string) {
  return labels[value] || value.replaceAll('_', ' ').replace(/^./, (s) => s.toUpperCase())
}
