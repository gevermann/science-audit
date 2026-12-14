import { useEffect, useState } from 'react'

export interface Proof {
  url: string
  caption: string
}
export type ImpactGrade = 'S' | 'A' | 'B' | 'C' | 'D'
export interface Impact {
  impact_grade: ImpactGrade | null
  impact_score: number | null
  impact_clinical: number | null
  impact_industry: number | null
  impact_academic: number | null
  impact_public: number | null
  impact_summary: string | null
}
interface Publication extends Impact {
  impact_evidence: unknown
  impact_graded_at: string | null
  journal_canonical: string
  field_canonical: string
  venue_tier: string
  citations: number
  year: number | null
  is_on_pubpeer: boolean | null
  pubpeer_comment_count: number | null
  is_novel_discovery: boolean
  is_retracted: boolean
  pubpeer_url: string | null
}
export interface Paper extends Publication {
  pmcid: string
  title: string
  doi: string | null
  authors: (string | { name?: string; given?: string; family?: string })[]
  has_correction: boolean
  has_expression_of_concern: boolean
}
export interface Item extends Publication {
  id: number
  paper_id: string
  effective_severity: string
  effective_verdict: string
  conclusion_impact: string
  issue_type: string
  title: string
  summary: string
  lay_title: string | null
  lay_summary: string | null
  lay_what_happened: string | null
  lay_why_it_matters: string | null
  visual_proofs: Proof[]
}
interface Finding extends Item {
  evidence_json: unknown
  verification_script: string | null
  verification_output: string | null
  verification_sha256: string | null
}
interface Review {
  id: number
  reviewer_model: string
  verdict: string
  final_severity: string
  rationale: string
  counter_checks_json: unknown
}
export interface Overview {
  total_papers: number
  total_findings: number
  confirmed_critical: number
  confirmed_high: number
  confirmed_medium_low: number
  grade_s_a_papers: number
  novel_high_crit_papers: number
  flagship_high_crit_papers: number
  flagship_or_high_cite_papers: number
  outcome_changing_critical: number
  with_visual_proof_count: number
  pubpeer_checked_papers: number
  already_on_pubpeer_papers: number
  retracted_papers: number
  featured_findings: Item[]
}
interface Counts {
  papers: number
  critical_count: number
  high_count: number
  total_citations: number
}
export interface Analytics {
  by_impact_grade: (Counts & {
    grade: ImpactGrade | 'Ungraded'
    avg_clinical: number | null
    avg_industry: number | null
    avg_academic: number | null
    avg_public: number | null
  })[]
  top_real_world_impact_papers: (Impact & Pick<Paper,
    'pmcid' | 'title' | 'journal_canonical' | 'year' | 'citations' | 'is_novel_discovery'
  > & {
    critical_count: number
    high_count: number
  })[]
  by_field: (Counts & { field: string; novel_papers: number; diagnostic_count: number })[]
  by_journal: (Counts & { journal: string; venue_tier: string })[]
  by_issue_type: { issue_type: string; findings: number; papers: number; with_visuals: number }[]
  by_conclusion_impact: { conclusion_impact: string; findings: number; papers: number }[]
  by_citation_bucket: { bucket: string; papers: number; findings: number }[]
  by_venue_tier: { venue_tier: string; papers: number; findings: number; total_citations: number }[]
  by_year: { year: number; papers: number; critical_count: number; high_count: number }[]
  novelty_summary: {
    checked_papers: number
    novel_papers: number
    on_pubpeer_papers: number
    retracted_papers: number
    unchecked_papers: number
  }
}
export interface Filters {
  page: number
  q: string
  sort: 'impact' | 'real_world_impact' | 'citations' | 'newest'
  impact_grades?: ImpactGrade[]
  include_author_diagnostics: boolean
  exclude_legacy_cell_lines: boolean
  only_novel: boolean
  only_with_visuals: boolean
  only_outcome_changing: boolean
  severities?: string[]
  min_citations?: number
  venue_tiers?: string[]
  fields?: string[]
  journals?: string[]
  issue_types?: string[]
}
export type Facet = { value: string; count: number }
interface Methods {
  'stats.overview': [{}, Overview]
  'filters.options': [{}, Record<'journals' | 'fields' | 'venue_tiers' | 'issue_types', Facet[]>]
  'findings.list': [
    Filters,
    { items: Item[]; total: number; page: number; page_size: number; total_pages: number },
  ]
  'findings.get': [
    { id: number },
    { finding: Finding; paper: Paper; reviews: Review[]; sibling_findings: Item[] },
  ]
  'papers.get': [
    { pmcid: string },
    {
      paper: Paper
      headline_findings: Item[]
      author_diagnostics: Item[]
      inconsequential_findings: Item[]
    },
  ]
  'analytics.concentration': [{ severities?: string[]; exclude_legacy_cell_lines: boolean }, Analytics]
}
export type Result<T> =
  { data: T; error?: never } | { data?: never; error: string } | { data?: never; error?: never }

export function useRpc<K extends keyof Methods>(
  method: K,
  request: Methods[K][0],
): Result<Methods[K][1]> {
  const body = JSON.stringify(request)
  const key = method + body
  const [result, set] = useState<{ key: string; result: Result<Methods[K][1]> }>()
  useEffect(() => {
    const abort = new AbortController()
    async function fetchData() {
      try {
        const response = await fetch('/rpc/' + method, {
          method: 'POST',
          body,
          signal: abort.signal,
          headers: { 'Content-Type': 'application/json' },
        })
        if (!response.ok)
          throw new Error(
            response.status === 404
              ? 'We couldn’t find this record.'
              : 'Couldn’t load the audit data. Please try again.',
          )
        const data = await response.json()
        if (!abort.signal.aborted) set({ key, result: { data } })
      } catch (e) {
        if (!abort.signal.aborted)
          set({ key, result: { error: e instanceof Error ? e.message : 'Couldn’t load data.' } })
      }
    }
    void fetchData()
    return () => abort.abort()
  }, [key, method, body])
  return result?.key === key ? result.result : {}
}
