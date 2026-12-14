// Bare numbers can also be counts. Only treat them as PMIDs in identifier
// fields or in lists of citing publications.
const publicationList = /^(?:citing_)?(?:guidelines|consensus_statements|clinical_trials|trials)$/i
const trial = /^(?:https?:\/\/(?:www\.)?clinicaltrials\.gov\/(?:study|ct2\/show)\/)?(NCT\d{8})\/?(?:[?#].*)?$/i
const pubmed = /^(?:https?:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/|PMID:?\s*)([1-9]\d{0,8})\/?(?:[?#].*)?$/i
const wikipedia = /^https?:\/\/([a-z-]+\.wikipedia\.org)\/wiki\/([^\s?#]+)(?:[?#].*)?$/i

export function evidenceLinks(evidence: unknown) {
  const links = new Map<string, string>()
  function visit(value: unknown, key = '') {
    if (Array.isArray(value)) {
      const field = publicationList.test(key) ? 'pmid' : key
      value.forEach((entry) => visit(entry, field))
      return
    }
    if (value && typeof value === 'object') {
      if ('verified' in value && value.verified === false) return
      for (const [field, child] of Object.entries(value)) {
        if (/^(source|references|unverified|excluded|candidates|query)(_|$)/i.test(field)) continue
        visit(child, field)
      }
      return
    }
    if (typeof value !== 'string' && typeof value !== 'number') return
    const text = String(value).trim()
    const nct = text.match(trial)?.[1].toUpperCase()
    if (nct) {
      links.set('https://clinicaltrials.gov/study/' + nct, 'Trial ' + nct)
      return
    }
    const bareId = /pmids?$/i.test(key) && /^[1-9]\d{0,8}$/.test(text)
    const pmid = bareId ? text : text.match(pubmed)?.[1]
    if (pmid) {
      links.set('https://pubmed.ncbi.nlm.nih.gov/' + pmid + '/', 'PubMed ' + pmid)
      return
    }
    const wiki = text.match(wikipedia)
    if (wiki) {
      try {
        const title = decodeURIComponent(wiki[2]).replaceAll('_', ' ')
        links.set('https://' + wiki[1] + '/wiki/' + wiki[2], 'Wikipedia · ' + title)
      } catch {
        // Skip malformed percent encoding.
      }
    }
  }
  visit(evidence)
  return Array.from(links)
}
