# Four checks for high-consequence biomedical endpoints

These are deterministic screening proposals. Each requires a study-defined rule, a source table and a traceable link to an endpoint or eligible cohort. Retain the source cells, units, rule quotation and smallest contradictory record set for review. Abstain on ambiguous identifiers. Yield and reviewer burden are unmeasured.

## Red-cell compatibility claims conflict with linked ABO typings

Inputs — Unit and recipient IDs, product class, issue and transfusion timestamps, final ABO typings and the study's explicit compatibility matrix.

Rule — For a cohort described as exclusively compatible, join transfused red-cell units to the contemporaneous recipient typing. Count only pairs outside the declared matrix for every valid typing. Compare the lower bound with the reported incompatible-exposure count. Exclude returns, overrides allowed by protocol, mixed-field results, transplantation transitions, non-red-cell products and unresolved typing changes.

Replay — Plant a prohibited pair in a zero-exposure hemolysis comparison. A returned unit, missing typing and a permitted nonidentical pair must each remain silent. A single relational join can audit a complete transfusion ledger.

## HER2 amplification ratio conflicts with paired nuclear signal counts

Inputs — Tumor block, region, recount ID, cell inclusion flags, paired HER2 and CEP17 signals per nucleus, final ratio precision and the protocol's ratio-based treatment stratum.

Rule — For the specified ratio of totals, sum signals over exactly the same included nuclei. Bound censored counts and compare the feasible quotient with the printed rounding interval and eligibility cutoff. Escalate only when no valid count assignment supports the reported stratum. Abstain for zero denominator, pooled blocks, alternate probes, unresolved recounts or eligibility based on other assays.

Replay — Swap one region's denominator across a treatment boundary. Correctly rounded ratios, authorized recounts and a declared mean of per-cell ratios must stay silent. Two integer sums per region suffice for fully observed rows.

## Oxygenator pressure-drop endpoint contradicts paired circuit pressures

Inputs — Circuit and device IDs, synchronized inlet and outlet readings, channel locations, calibrated pressure units, averaging window and the trial's sustained pressure-drop rule.

Rule — Reconstruct the interval for inlet minus outlet at each common sample after calibration and rounding. Apply the stated duration and gap policy to possible and certain exceedances. Flag an impossible exchange-trigger count only when the study explicitly attributes it to this criterion. Exclude sensor swaps, intervening pumps, downtime, uncertain clock offsets and exchanges for other reasons.

Replay — Introduce an exchange attributed to a sustained crossing in a complete below-threshold trace. Interruptions, uncertain clock alignment and authorized alternative indications must suppress the alert. A linear scan tests device safety tables without waveform modeling.

## Whole-sample donor chimerism falls outside the sorted fractions

Inputs — Aliquot ID, time, donor identity, mutually exclusive cell fractions, DNA contribution intervals, sort recovery, donor fractions and assay error bounds.

Rule — For a common DNA extract partitioned by lineage, bound the whole-sample donor proportion by the weighted sum of the lineage proportions. Include unrecovered DNA as an unknown donor fraction between zero and one. Minimize and maximize at allowed weight bounds with weights summing to one. Flag only a disjoint whole-sample interval that changes the protocol's graft-response classification. Abstain on unmatched aliquots, cell counts without DNA weights, unbounded contamination or unresolved donors.

Replay — Plant a whole-sample percentage above the attainable maximum in a complete partition. Restore feasibility through missing mass or uncertainty and require silence. Sorting contributions by donor fraction gives both extrema without fitting a biological model.
