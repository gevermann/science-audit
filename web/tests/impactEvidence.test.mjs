import assert from 'node:assert/strict'
import test from 'node:test'
import { evidenceLinks, extractStructuredRefs } from '../src/components/impactEvidence.ts'

test('normalizes and deduplicates identifiers, nested studies and article URLs', () => {
  const evidence = {
    nct_ids: ['NCT01234567'],
    studies: [{ url: 'https://clinicaltrials.gov/study/NCT01234567' }],
    citing_guidelines: [{ pmid: 30122345 }],
    clinical_trials: ['30122345', '30555444'],
    wikipedia: ['https://en.wikipedia.org/wiki/Example_page'],
  }
  assert.deepEqual(evidenceLinks(evidence), [
    ['https://clinicaltrials.gov/study/NCT01234567', 'ClinicalTrials.gov NCT01234567'],
    ['https://pubmed.ncbi.nlm.nih.gov/30122345/', 'PubMed 30122345'],
    ['https://pubmed.ncbi.nlm.nih.gov/30555444/', 'PubMed 30555444'],
    ['https://en.wikipedia.org/wiki/Example_page', 'Example page'],
  ])
})

test('ignores counts, source identifiers, unverified records and invalid URLs', () => {
  const evidence = {
    citing_trials: 3,
    citing_guidelines: 2,
    source_pmid: '30122345',
    pmid: '38565920',
    studies: [{ verified: false, nct_id: 'NCT01234567' }],
    links: ['javascript:alert(1)', 'https://en.wikipedia.org.evil/wiki/X', 'https://en.wikipedia.org/wiki/%zz'],
  }
  assert.deepEqual(evidenceLinks(evidence), [])
  assert.deepEqual(evidenceLinks(null), [])
})

test('groups rich guidelines, trials, and wikipedia references and deduplicates twin guideline titles', () => {
  const evidence = {
    pmid: '19371832',
    clinical: {
      records: [
        {
          pmid: '30412709',
          title: '2018 ACC/AHA/HRS Guideline on the Evaluation and Management of Patients With Bradycardia.',
          journal: 'J Am Coll Cardiol',
          year: 2019,
        },
        {
          pmid: '30412710',
          title: '2018 ACC/AHA/HRS Guideline on the Evaluation and Management of Patients With Bradycardia.',
          journal: 'Circulation',
          year: 2019,
        },
      ],
    },
    clinicaltrials_gov: {
      studies: [
        { nct: 'NCT03071692', title: 'S100B Biomarker Validation', sponsor: 'University Hospital', status: 'COMPLETED' },
      ],
    },
    wikipedia: [
      'https://en.wikipedia.org/wiki/Electrocardiography',
      { url: 'https://en.wikipedia.org/?curid=40537197', title: 'Ferroptosis' },
    ],
  }
  const refs = extractStructuredRefs(evidence, { pmid: '19371832' })
  const guidelines = refs.filter((r) => r.group === 'guidelines')
  const trials = refs.filter((r) => r.group === 'trials')
  const wikipedia = refs.filter((r) => r.group === 'wikipedia')
  const citing = refs.filter((r) => r.group === 'citing')
  assert.equal(guidelines.length, 1)
  assert.equal(guidelines[0].href, 'https://pubmed.ncbi.nlm.nih.gov/30412709/')
  assert.equal(trials.length, 1)
  assert.equal(trials[0].title, 'S100B Biomarker Validation')
  assert.equal(wikipedia.length, 2)
  assert.equal(wikipedia[0].title, 'Electrocardiography')
  assert.equal(wikipedia[1].title, 'Ferroptosis')
  assert.equal(citing.length, 0)
})
