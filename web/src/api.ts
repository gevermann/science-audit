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
  notice_details?: unknown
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
  top_real_world_impact_papers: (Impact &
    Pick<
      Paper,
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
export interface Methods {
  'stats.overview': [Record<string, never>, Overview]
  'filters.options': [
    Record<string, never>,
    Record<'journals' | 'fields' | 'venue_tiers' | 'issue_types', Facet[]>,
  ]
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
  | { data: T; error?: never; isFetching?: boolean }
  | { data?: never; error: string; isFetching?: boolean }
  | { data?: never; error?: never; isFetching?: boolean }

const CACHE_TTL_MS = 5 * 60 * 1000
const MAX_CACHE_ENTRIES = 250

interface CacheEntry {
  data: unknown
  expires: number
}

const cache = new Map<string, CacheEntry>()
const inflight = new Map<string, Promise<unknown>>()

function isDefaultFilters(f: Filters): boolean {
  return (
    f.page === 1 &&
    !f.q &&
    f.sort === 'impact' &&
    !f.include_author_diagnostics &&
    f.exclude_legacy_cell_lines &&
    !f.only_novel &&
    !f.only_with_visuals &&
    !f.only_outcome_changing &&
    !f.impact_grades?.length &&
    !f.severities?.length &&
    !f.min_citations &&
    !f.venue_tiers?.length &&
    !f.fields?.length &&
    !f.journals?.length &&
    !f.issue_types?.length
  )
}

function cacheKey<K extends keyof Methods>(method: K, request: Methods[K][0]): string {
  if (method === 'stats.overview') return 'stats.overview'
  if (method === 'filters.options') return 'filters.options'
  if (method === 'findings.get') return `findings.get:${(request as { id: number }).id}`
  if (method === 'papers.get') return `papers.get:${(request as { pmcid: string }).pmcid}`
  if (method === 'findings.list' && isDefaultFilters(request as Filters)) {
    return 'findings.list:default'
  }
  if (method === 'analytics.concentration') {
    const r = request as { severities?: string[]; exclude_legacy_cell_lines: boolean }
    if (!r.severities?.length && r.exclude_legacy_cell_lines) {
      return 'analytics.concentration:default'
    }
  }
  return method + ':' + JSON.stringify(request)
}

function readCache<T>(key: string): T | undefined {
  const entry = cache.get(key)
  if (!entry) return undefined
  if (entry.expires < Date.now()) {
    cache.delete(key)
    return undefined
  }
  return entry.data as T
}

function writeCache(key: string, data: unknown) {
  if (cache.size >= MAX_CACHE_ENTRIES) {
    const oldest = cache.keys().next().value
    if (oldest) cache.delete(oldest)
  }
  cache.set(key, { data, expires: Date.now() + CACHE_TTL_MS })
}

// Hydrate synchronously from server-injected initial data for zero-waterfall first paint.
function hydrateInitialData() {
  if (typeof document === 'undefined') return
  const el = document.getElementById('__INITIAL_DATA__')
  if (!el?.textContent) return
  try {
    const parsed = JSON.parse(el.textContent) as Record<string, unknown>
    for (const [key, value] of Object.entries(parsed)) {
      if (value != null) writeCache(key, value)
    }
  } catch {
    // Ignore malformed hydration script; normal RPC fetch will recover.
  }
}
hydrateInitialData()

async function fetchRpc<K extends keyof Methods>(
  method: K,
  request: Methods[K][0],
): Promise<Methods[K][1]> {
  const key = cacheKey(method, request)
  const cached = readCache<Methods[K][1]>(key)
  if (cached !== undefined) return cached

  const pending = inflight.get(key)
  if (pending) return pending as Promise<Methods[K][1]>

  const body = JSON.stringify(request)
  const promise = fetch('/rpc/' + method, {
    method: 'POST',
    body,
    headers: { 'Content-Type': 'application/json' },
  })
    .then(async (response) => {
      if (!response.ok) {
        throw new Error(
          response.status === 404
            ? 'We couldn’t find this record.'
            : 'Couldn’t load the audit data. Please try again.',
        )
      }
      const data = (await response.json()) as Methods[K][1]
      writeCache(key, data)
      return data
    })
    .finally(() => {
      inflight.delete(key)
    })

  inflight.set(key, promise)
  return promise
}

export function prefetchRpc<K extends keyof Methods>(method: K, request: Methods[K][0]) {
  void fetchRpc(method, request).catch(() => {})
}

// Route chunk prefetcher hooks registered by main.tsx
const routeChunkPrefetchers = new Map<string, () => void>()
export function registerRouteChunk(prefix: string, loader: () => void) {
  routeChunkPrefetchers.set(prefix, loader)
}

export function prefetchRoute(to: string) {
  if (!to || to.startsWith('http://') || to.startsWith('https://')) return
  const clean = to.split('#')[0]
  const path = clean.split('?')[0]
  const findingMatch = /^\/finding\/(\d+)$/.exec(path)
  if (findingMatch) {
    prefetchRpc('findings.get', { id: Number(findingMatch[1]) })
    return
  }
  const paperMatch = /^\/paper\/([^/]+)$/.exec(path)
  if (paperMatch) {
    prefetchRpc('papers.get', { pmcid: decodeURIComponent(paperMatch[1]) })
    return
  }
  if (path === '/explore') {
    routeChunkPrefetchers.get('/explore')?.()
    prefetchRpc('analytics.concentration', { exclude_legacy_cell_lines: true })
    return
  }
  if (path === '/methodology') {
    routeChunkPrefetchers.get('/methodology')?.()
    return
  }
  if (path === '/') {
    prefetchRpc('stats.overview', {})
    prefetchRpc('filters.options', {})
  }
}

export function useRpc<K extends keyof Methods>(
  method: K,
  request: Methods[K][0],
  options?: { keepPreviousData?: boolean },
): Result<Methods[K][1]> {
  const key = cacheKey(method, request)
  const initialCached = readCache<Methods[K][1]>(key)
  const [state, setState] = useState<{ key: string; result: Result<Methods[K][1]> } | undefined>(
    () => (initialCached !== undefined ? { key, result: { data: initialCached } } : undefined),
  )

  useEffect(() => {
    const hit = readCache<Methods[K][1]>(key)
    if (hit !== undefined) {
      setState((prev) =>
        prev?.key === key && prev.result.data === hit ? prev : { key, result: { data: hit } },
      )
      return
    }
    let cancelled = false
    fetchRpc(method, request)
      .then((data) => {
        if (!cancelled) setState({ key, result: { data } })
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setState({
            key,
            result: { error: e instanceof Error ? e.message : 'Couldn’t load data.' },
          })
        }
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])

  if (initialCached !== undefined) return { data: initialCached, isFetching: false }
  if (state?.key === key) return state.result
  if (options?.keepPreviousData && state?.result.data !== undefined) {
    return { data: state.result.data, isFetching: true }
  }
  return { isFetching: true }
}
