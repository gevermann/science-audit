import type { AxisNotes } from './components/ImpactBadge'
import type { StructuredVisualData } from './components/StructuredVisual'
import type { ImageCompareData } from './components/ImageComparator'
import type { RichRef } from './components/impactEvidence'

interface ExperimentStep {
  step: string
  title: string
  detail: string
}

interface EvidenceMapItem {
  name: string
  detail?: string
  status: 'unaffected' | 'independent' | 'affected' | 'compromised'
  label: string
}

export interface ReaderBrief {
  study_type?: string
  paper_overview?: string
  experiment_context?: string
  experiment_steps?: ExperimentStep[]
  what_we_found_title?: string
  what_we_found?: string
  image_compare?: ImageCompareData
  visual?: StructuredVisualData
  hide_static_proof?: boolean
  scope_verdict?: string
  scope_badge?: string
  scope_tone?: 'crimson' | 'amber' | 'teal' | 'neutral'
  scope_explanation?: string
  evidence_map?: EvidenceMapItem[]
  innocent_explanation?: string
  why_it_still_matters?: string
  changes_main_conclusion?: string
  rest_of_paper?: string
  what_would_resolve?: string
  correction_status?: 'separate_issue' | 'addresses_this_finding' | 'partial'
  correction_summary?: string
  correction_url?: string
  glossary?: Record<string, string>
  influence_notes?: AxisNotes
  key_references?: RichRef[]
}

export function getReaderBrief(evidence: unknown): ReaderBrief | null {
  if (!evidence || typeof evidence !== 'object' || Array.isArray(evidence)) return null
  const rb = (evidence as Record<string, unknown>).reader_brief
  if (!rb || typeof rb !== 'object' || Array.isArray(rb)) return null
  return rb as ReaderBrief
}
