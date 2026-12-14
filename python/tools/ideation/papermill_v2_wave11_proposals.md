# Four deterministic checks for biomedical source data

Each check uses the paper's own definition, preserves units and rounding intervals, and abstains on ambiguous linkage. Retain the exact definition, source hash, sheet and cells, allowed range, reported value and exclusion decisions. A discrepancy calls for review of coding and reporting. Yield and precision remain unmeasured. Prioritize checks that could change a primary endpoint or the eligible analysis set.

## Matched treatment cohort exceeds feasible caliper assignments

Inputs — Complete eligible treated and comparator IDs, scores, exact-match strata, caliper units and matching ratio from an observational comparative-effectiveness study.

Rule — For each stratum, connect subjects whenever any allowed score pair is within the declared inclusive caliper. For a fixed k controls per treated subject without replacement, use a flow network with treated capacity k and control capacity one. The flow divided by k and rounded down bounds the number of complete matched sets from above. Flag only reported counts above that bound. Retain a minimum cut as a witness. Skip incompletely released pools, unresolvable standardized calipers, replacement, variable ratios and additional unpublished controls.

Replay — Two treated subjects each require two controls. Four controls exist but only three fall inside either caliper. Two complete sets are impossible. Move the fourth control onto an eligible boundary to test a feasible assignment. Compare the bound with exhaustive assignments on small generated pools.

## Nodal risk strata contradict resection pathology counts

Inputs — Linked resection ID, positive and examined regional node counts, declared nodal ratio threshold, risk classification and analysis denominator in surgical oncology.

Rule — Restrict to one definitive specimen and the exact node definition used for stratification. For threshold a/b compare b times positive nodes with a times examined nodes using the reported strict or inclusive inequality. Bound group totals with unresolved rows assigned either way. Flag a risk count outside those bounds. Exclude sentinel-only subsets, tumor deposits counted separately, zero examined nodes, pooled staged procedures and unlinked revisions.

Replay — For a strict threshold above one fifth, 3 of 15 is below the entry criterion and 4 of 15 qualifies. Perturb the boundary operator, then add a missing case to verify conservative abstention. Reconcile any changed stratum against the survival-analysis population.

## Lung-protective ventilation endpoint conflicts with height-normalized volumes

Inputs — Patient ID, recorded height and formula category, study-specific predicted body weight equation, linked breath or interval volumes, declared time window, weighting and adherence threshold.

Rule — Propagate height and volume rounding through the stated equation and divide interval volume by the resulting positive predicted weight. For each covered interval classify threshold compliance as certain, possible or impossible. Sum eligible time with unresolved intervals assigned both ways. Flag adherence outside the attainable fraction. Abstain on unclear delivered versus set volumes, undocumented mode changes, unknown units or incomplete window boundaries.

Replay — Use a fixture with predicted weight 50 kg, an inclusive 6 mL/kg ceiling and equal intervals of 300 and 350 mL. Exactly half qualify with exact values. Widen the height interval to cross the first boundary, then change interval durations to check weighting.

## Culture clearance precedes the required negative specimen sequence

Inputs — Episode ID, target organism, specimen collection times, final culture calls, required spacing and follow-up horizon, clearance definition and endpoint table in an antimicrobial trial.

Rule — In a complete episode ledger, collapse bottles from one collection. Enumerate eligible negative collections under the declared spacing, intervening-positive and confirmation rules. Calculate the earliest permitted endpoint using the specified first-negative or confirmation date convention. For rounded timestamps allow every consistent ordering. Flag an earlier reported date or a responder count above the number of possibly qualifying episodes. Skip unresolved contaminants, mixed infections, pending calls and missing outside cultures.

Replay — Under a two-negative rule at least 24 hours apart, two bottles collected together cannot satisfy clearance. Add a second negative exactly 24 hours later, then insert an intervening positive. Verify both date conventions and abstention when the last culture is pending.
