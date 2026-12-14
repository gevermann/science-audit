# Four biomedical consistency checks for source review

Checked against the 68 initial idea names and four concurrent additions. These tests require a defined analysis population and units. Their yield and false-positive rates have not been measured. Reviewers should reproduce each discrepancy from the published source and check amendments before retention.

## Anticoagulation time in therapeutic range conflicts with the INR series

**Domain** Stroke prevention and bleeding safety

**Inputs** Dated INR observations, patient-specific target limits, published time in range, interpolation rule, observation window, maximum gap and treatment holds.

**Test** For explicit daily linear interpolation, express each eligible day's value as a convex combination of the neighboring measurements. Interpolate the lower and upper display bounds separately. Count days wholly inside the target for a minimum and days intersecting it for a maximum. Compare the resulting fraction with the reported percentage. A single pass over dated readings checks an endpoint used to interpret comparator quality.

**Validation** Exact endpoint readings 1 and 4 on days 0 and 3 imply values 2 and 3 on the two interior days. If all four days count and limits are inclusive at 2 and 3, accept 50% and reject 100%. Skip unknown endpoint conventions, bridging, target changes, missing dates and visit-based summaries.

## Donor HLA mismatch burden exceeds the typed antigen differences

**Domain** Transplant rejection and graft survival

**Inputs** Matched donor and recipient identifiers, antigen-level A, B and DR typings, the declared donor-to-recipient mismatch convention and the published mismatch count or risk stratum.

**Test** At each locus count distinct donor antigens absent in the recipient and sum over declared loci. For ambiguous typing enumerate the finite permitted assignments and retain the attainable totals. Flag only a count or stratum outside that set. Six antigen calls per side can verify a major transplant risk covariate.

**Validation** Donor A1/A1 and recipient A2/A3 with identical B and DR contribute one mismatch under the distinct-antigen rule. Accept one and reject two. Exclude allele-level or eplet scores, untyped loci, uncertain resolution, split-antigen mappings and alternate homozygosity conventions.

## Epilepsy responder count conflicts with exposure-normalized seizure diaries

**Domain** Antiseizure treatment trials

**Inputs** Participant-linked baseline and treatment seizure counts, observed days in each window, event class, analysis membership, responder threshold and diary completeness rules.

**Test** For a prespecified reduction of at least 50% and positive baseline count, compare twice the treatment count times baseline days with baseline count times treatment days. Count patients satisfying the inequality. Bound the total by adding every unresolved eligible patient to the upper limit only. Test the published responder count against the resulting interval. Integer products handle unequal recording periods without rounded monthly rates.

**Validation** Eight events in 28 baseline days and six in 56 treatment days imply a 62.5% reduction and one responder. A comparison of raw counts alone would miss it. Skip unmatched seizure classes, pooled titration windows, undocumented imputation and model-based response probabilities.

## Pulmonary shunt ratio conflicts with catheterization oxygen contents

**Domain** Congenital heart disease and shunt interventions

**Inputs** Simultaneous systemic arterial, mixed venous, pulmonary venous and pulmonary arterial oxygen contents in common units, the reported pulmonary-to-systemic flow ratio and an explicit Fick calculation.

**Test** Bound systemic arterial minus mixed venous content and pulmonary venous minus pulmonary arterial content over their display intervals. Divide the former by the latter when both are strictly positive throughout. Compare the resulting interval with the printed flow ratio. Four measurements suffice to test a reported hemodynamic endpoint.

**Validation** Contents 20, 14, 20 and 17 treated as exact give 6 divided by 3, or 2. Accept 2 and reject 1. Skip saturations substituted for contents, estimated pulmonary venous values, inconsistent oxygen settings, unpaired sampling, changing support and alternate flow methods.
