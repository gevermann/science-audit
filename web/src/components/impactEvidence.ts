export interface RichRef {
  href: string
  title: string
  meta?: string
  group: 'guidelines' | 'trials' | 'citing' | 'wikipedia'
}

const publicationList = /^(?:citing_)?(?:guidelines|consensus_statements|clinical_trials|trials)$/i
const trialRe =
  /^(?:https?:\/\/(?:www\.)?clinicaltrials\.gov\/(?:study|ct2\/show|api\/v2\/studies)\/)?(NCT\d{8})\/?(?:[?#].*)?$/i
const pubmedRe = /^(?:https?:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/|PMID:?\s*)([1-9]\d{0,8})\/?(?:[?#].*)?$/i
const pmcRe = /^(?:https?:\/\/(?:pmc\.ncbi\.nlm\.nih\.gov\/articles\/|pmc-oa-opendata\.s3\.amazonaws\.com\/))?(PMC\d+)(?:\.\d+)?/i
const wikipediaRe = /^https?:\/\/([a-z-]+\.wikipedia\.org)\/wiki\/([^\s?#]+)(?:[?#].*)?$/i

const SKIP_KEYS = new Set([
  'pmid',
  'doi',
  'pmcid',
  'urls',
  'control',
  'peer',
  'pubpeer',
  'updates',
  'correction',
  'cross',
  'crossref',
  'ep',
  'epmc',
  'pm',
  'cites',
  'guide',
  'guides',
  'pma',
  'drug',
  'device',
  '510k',
  'label',
  'ic',
  'icite',
  'ct',
])

function isObj(v: unknown): v is Record<string, unknown> {
  return Boolean(v) && typeof v === 'object' && !Array.isArray(v)
}

function cleanStr(v: unknown): string {
  return typeof v === 'string' ? v.trim() : typeof v === 'number' ? String(v) : ''
}

function groupForKey(key: string): RichRef['group'] {
  const k = key.toLowerCase()
  if (/guideline|consensus|pathway|recommendation|clinical/.test(k)) return 'guidelines'
  if (/trial|nct|ctgov|industry/.test(k)) return 'trials'
  if (/wiki|public/.test(k)) return 'wikipedia'
  return 'citing'
}

export function extractStructuredRefs(
  evidence: unknown,
  selfIds?: { pmid?: string; pmcid?: string },
): RichRef[] {
  const byHref = new Map<string, RichRef>()
  const selfPmid = (selfIds?.pmid || '').replace(/\D+/g, '')
  const selfPmcid = (selfIds?.pmcid || '').toUpperCase()

  // Also grab top-level pmid from evidence if present so we never list the paper as citing itself!
  let ownPmid = selfPmid
  if (isObj(evidence) && evidence.pmid && !ownPmid) {
    ownPmid = cleanStr(evidence.pmid).replace(/\D+/g, '')
  }

  const byTitle = new Map<string, string>()

  function add(ref: RichRef) {
    const cleanTitle = ref.title.replace(/\s+/g, ' ').trim()
    ref = { ...ref, title: cleanTitle }
    const existing = byHref.get(ref.href)
    if (existing) {
      // Prefer richer title/meta over bare ID label
      if (existing.title.startsWith('PubMed ') || existing.title.startsWith('Trial ') || existing.title.startsWith('PMC')) {
        if (!ref.title.startsWith('PubMed ') && !ref.title.startsWith('Trial ')) {
          byHref.set(ref.href, ref)
        }
      }
      return
    }
    const normTitle = cleanTitle.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim()
    if (normTitle.length > 24 && !normTitle.startsWith('pubmed ') && !normTitle.startsWith('clinicaltrials')) {
      const priorHref = byTitle.get(normTitle)
      if (priorHref) return
      byTitle.set(normTitle, ref.href)
    }
    byHref.set(ref.href, ref)
  }

  function visit(value: unknown, key = '', parentGroup?: RichRef['group']) {
    if (value == null) return
    if (Array.isArray(value)) {
      const nextGroup = publicationList.test(key) ? groupForKey(key) : parentGroup
      const field = publicationList.test(key) ? 'pmid' : key
      value.forEach((entry) => visit(entry, field, nextGroup))
      return
    }
    if (isObj(value)) {
      if ('verified' in value && value.verified === false) return

      // Rich ClinicalTrials.gov object: { nctId, briefTitle, sponsor, status, relationship }
      const nctId = cleanStr(value.nctId || value.nct || value.nct_id).toUpperCase()
      if (/^NCT\d{8}$/.test(nctId)) {
        const briefTitle = cleanStr(value.briefTitle || value.title)
        const sponsor = isObj(value.sponsor) ? cleanStr(value.sponsor.name) : cleanStr(value.sponsor)
        const status = cleanStr(value.status).replaceAll('_', ' ').toLowerCase()
        const meta = [nctId, sponsor, status].filter(Boolean).join(' · ')
        add({
          href: 'https://clinicaltrials.gov/study/' + nctId,
          title: briefTitle || 'Clinical trial ' + nctId,
          meta,
          group: 'trials',
        })
        return
      }

      // Rich publication object: { pmid / pmcid / url, title, journal/source, year }
      const objTitle = cleanStr(value.title)
      const objUrl = cleanStr(value.url)
      const objPmid = cleanStr(value.pmid).replace(/\D+/g, '')
      const objPmcid = cleanStr(value.pmcid).toUpperCase()
      if (objTitle && (objPmid || objPmcid || /^https?:\/\//.test(objUrl))) {
        if (objPmid && objPmid === ownPmid) return
        if (objPmcid && objPmcid === selfPmcid) return
        const href = objPmid
          ? 'https://pubmed.ncbi.nlm.nih.gov/' + objPmid + '/'
          : objPmcid
            ? 'https://pmc.ncbi.nlm.nih.gov/articles/' + objPmcid + '/'
            : objUrl
        const journal = cleanStr(value.journal || value.source)
        const year = cleanStr(value.year || value.pubdate).slice(0, 4)
        const grp = cleanStr(value.kind)
          ? groupForKey(cleanStr(value.kind))
          : parentGroup || groupForKey(key)
        add({
          href,
          title: objTitle,
          meta: [journal, year, objPmcid || (objPmid ? 'PMID ' + objPmid : '')].filter(Boolean).join(' · '),
          group: grp,
        })
        return
      }

      // PubMed details map: { "31582542": { title, source, pubdate } }
      if (key === 'details') {
        for (const [idKey, entry] of Object.entries(value)) {
          if (/^[1-9]\d{0,8}$/.test(idKey) && idKey !== ownPmid && isObj(entry)) {
            const t = cleanStr(entry.title)
            if (t) {
              const src = cleanStr(entry.source || entry.journal)
              const yr = cleanStr(entry.pubdate || entry.year).slice(0, 4)
              add({
                href: 'https://pubmed.ncbi.nlm.nih.gov/' + idKey + '/',
                title: t,
                meta: [src, yr].filter(Boolean).join(' · '),
                group: parentGroup || 'citing',
              })
            }
          }
        }
        return
      }

      for (const [field, child] of Object.entries(value)) {
        if (SKIP_KEYS.has(field.toLowerCase())) continue
        if (/^(source|references|unverified|excluded|candidates|query)(_|$)/i.test(field)) continue
        const nextGrp =
          /guideline|consensus|clinical|trial|wiki/i.test(field) ? groupForKey(field) : parentGroup
        visit(child, field, nextGrp)
      }
      return
    }

    if (typeof value !== 'string' && typeof value !== 'number') return
    const text = String(value).trim()
    const nct = text.match(trialRe)?.[1].toUpperCase()
    if (nct) {
      add({
        href: 'https://clinicaltrials.gov/study/' + nct,
        title: 'ClinicalTrials.gov ' + nct,
        meta: 'Registered study',
        group: 'trials',
      })
      return
    }

    const wiki = text.match(wikipediaRe)
    if (wiki) {
      try {
        const title = decodeURIComponent(wiki[2]).replaceAll('_', ' ')
        add({
          href: 'https://' + wiki[1] + '/wiki/' + wiki[2],
          title,
          meta: 'Wikipedia',
          group: 'wikipedia',
        })
      } catch {
        // skip
      }
      return
    }

    const bareId = /pmids?$/i.test(key) && /^[1-9]\d{0,8}$/.test(text)
    const pmid = bareId ? text : text.match(pubmedRe)?.[1]
    if (pmid && pmid !== ownPmid) {
      add({
        href: 'https://pubmed.ncbi.nlm.nih.gov/' + pmid + '/',
        title: 'PubMed ' + pmid,
        group: parentGroup || groupForKey(key),
      })
      return
    }

    const pmc = text.match(pmcRe)?.[1]?.toUpperCase()
    if (pmc && pmc !== selfPmcid && /^PMC\d+$/.test(pmc) && key !== 'pmcid') {
      add({
        href: 'https://pmc.ncbi.nlm.nih.gov/articles/' + pmc + '/',
        title: pmc,
        group: parentGroup || groupForKey(key),
      })
    }
  }

  visit(evidence)
  return Array.from(byHref.values())
}

// Backwards-compatible helper if anything still imports evidenceLinks
export function evidenceLinks(evidence: unknown): [string, string][] {
  return extractStructuredRefs(evidence).map((r) => [r.href, r.title])
}
