import assert from 'node:assert/strict'
import test from 'node:test'
import { evidenceLinks } from '../src/components/impactEvidence.ts'

test('normalizes and deduplicates identifiers, nested studies and article URLs', () => {
  const evidence = {
    nct_ids: ['NCT01234567'],
    studies: [{ url: 'https://clinicaltrials.gov/study/NCT01234567' }],
    citing_guidelines: [{ pmid: 30122345 }],
    clinical_trials: ['30122345', '30555444'],
    wikipedia: ['https://en.wikipedia.org/wiki/Example_page'],
  }
  assert.deepEqual(evidenceLinks(evidence), [
    ['https://clinicaltrials.gov/study/NCT01234567', 'Trial NCT01234567'],
    ['https://pubmed.ncbi.nlm.nih.gov/30122345/', 'PubMed 30122345'],
    ['https://pubmed.ncbi.nlm.nih.gov/30555444/', 'PubMed 30555444'],
    ['https://en.wikipedia.org/wiki/Example_page', 'Wikipedia · Example page'],
  ])
})

test('ignores counts, source identifiers, unverified records and invalid URLs', () => {
  const evidence = {
    citing_trials: 3,
    citing_guidelines: 2,
    source_pmid: '30122345',
    studies: [{ verified: false, nct_id: 'NCT01234567' }],
    links: ['javascript:alert(1)', 'https://en.wikipedia.org.evil/wiki/X', 'https://en.wikipedia.org/wiki/%zz'],
  }
  assert.deepEqual(evidenceLinks(evidence), [])
  assert.deepEqual(evidenceLinks(null), [])
})
