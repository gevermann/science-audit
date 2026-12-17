import assert from 'node:assert/strict'
import test from 'node:test'
import { getReaderBrief } from '../src/readerBrief.ts'

test('normalizes visual.{columns,rows} and what_happened/why_it_matters fallbacks', () => {
  const brief = getReaderBrief({
    reader_brief: {
      what_happened: 'All 12,005 values match RandomState(42).',
      why_it_matters: 'Invalidates Figure 5a.',
      visual: {
        type: 'table',
        title: 'Figure 5a vs RandomState(42)',
        columns: ['Cycle', 'Published', 'Predicted'],
        rows: [
          ['1', '99.97', '99.97'],
          ['2', '99.93', '99.93'],
        ],
      },
    },
  })
  assert.ok(brief)
  assert.equal(brief.what_we_found, 'All 12,005 values match RandomState(42).')
  assert.equal(brief.scope_explanation, 'Invalidates Figure 5a.')
  assert.deepEqual(brief.visual, {
    kicker: undefined,
    title: 'Figure 5a vs RandomState(42)',
    subtitle: undefined,
    stats: undefined,
    table: {
      headers: ['Cycle', 'Published', 'Predicted'],
      rows: [
        ['1', '99.97', '99.97'],
        ['2', '99.93', '99.93'],
      ],
    },
    caption: undefined,
  })
})

test('normalizes top-level table_headers and table_rows into visual.table', () => {
  const brief = getReaderBrief({
    reader_brief: {
      visual_type: 'comparison_table',
      table_headers: ['Curve', 'Ratio'],
      table_rows: [['HiSPEC', '1.4000']],
    },
  })
  assert.ok(brief?.visual?.table)
  assert.equal(brief.visual.title, 'Key evidence')
  assert.deepEqual(brief.visual.table, {
    headers: ['Curve', 'Ratio'],
    rows: [['HiSPEC', '1.4000']],
  })
})

test('preserves canonical visual.table unchanged', () => {
  const canonical = {
    title: 'Matches',
    table: { headers: ['A', 'B'], rows: [['1', '2']] },
  }
  const brief = getReaderBrief({ reader_brief: { visual: canonical } })
  assert.deepEqual(brief?.visual, canonical)
})
