# Wave 12 biomedical source checks, ideas 97–100

Use the study's versioned endpoint definitions. Each check runs on released tables after extraction, preserves identifiers locally, and records source hashes, cells, formula, uncertainty bounds and exclusion reasons. Report discrepancies for source review only. Yield, precision and runtime are unmeasured. Prioritize studies where resolving a discrepancy could change eligibility or a primary result.

## Sleep apnea severity conflicts with scored events per sleep hour

Inputs — Night identifier, final scored respiratory event list with event types and sleep flags, total sleep time, protocol event rules, published apnea–hypopnea index and severity category.

Rule — Count unique eligible scored apneas and hypopneas during sleep. Divide by the same night's positive sleep duration in hours, propagating time rounding and ambiguous events into an interval. Flag disjoint reported index intervals or a severity category impossible throughout that interval. Skip home recording-time denominators, mixed scoring versions, split nights without segment keys and incomplete exports. One grouped pass can check every enrolled night and treatment stratum.

Replay — For 60 eligible events over exactly four hours, an inclusive study threshold of 15 qualifies and a reported 12 does not fit. Change the denominator to five hours, duplicate an event ID and add a wake event to check denominator and deduplication handling.

## Burn severity enrollment exceeds the documented body map

Inputs — Pretreatment burn chart with nonoverlapping region IDs, depth, fractional coverage, protocol age-band weights and reported total body surface area threshold.

Rule — For each mutually exclusive body region multiply the eligible depth fraction by its chart weight. Sum interval bounds across the whole chart, allowing unknown regions their full weight and never double counting overlapping depths. Flag eligibility only when even the largest permitted total misses the stated minimum. Skip unlinked revisions, ambiguous age bands, nonpartitioned maps and undocumented weight schemes. Chart totals provide a compact audit of severity-based recruitment.

Replay — Two eligible regions weighted 18% and 9% are half and fully involved respectively. Their total is 18% with all others known clear, below a study minimum of 20%. Mark a separate 5% region unknown and require abstention.

## Perioperative opioid endpoint conflicts with route-specific administration totals

Inputs — Patient and operation keys, timestamped administrations, delivered quantities, routes, protocol conversion table, endpoint window and reported cumulative equivalent dose.

Rule — For each patient sum only delivered doses in the declared interval using that study's own drug and route factors. Preserve rounding bounds, include uncertain boundary doses in the upper bound and exclude orders, waste and unfulfilled requests. Flag a disjoint cumulative endpoint. Abstain on incomplete pump logs, overlapping bolus records, absent factors or nonlinear conversions. A grouped ledger can test an opioid-sparing endpoint without inferring clinical equivalence from external tables.

Replay — With artificial factors 2 and 3, delivered quantities 4 and 5 imply 23 units. A refused request for 5 adds nothing. Move the second dose outside the window to obtain 8. Remove its route and require abstention when inside the window.

## Trauma transfusion threshold conflicts with the rolling administration window

Inputs — Complete per-patient transfusion episode log, unique component IDs, administered fractions, timestamps, observation span and the study's rolling red-cell threshold definition.

Rule — Sort eligible administration events and scan with two pointers for the maximum units in any allowed duration. Use the declared boundary convention. For imprecise timestamps count every possibly intersecting event for a conservative upper bound and certainly contained events for a lower bound. Flag only a reported threshold outcome outside those bounds. Exclude undocumented partial units, duplicate component identifiers with conflicting records, fixed-window definitions and incomplete follow-up. Preserve the maximizing window and contributing IDs to review severity adjustment.

Replay — A study requires three units in any half-open 60 minutes. Single units at minutes 0, 30 and 60 give a maximum of two. Moving 60 to 59 raises it to three. Compare against exhaustive windows on small ledgers and abstain when rounding allows either result.
