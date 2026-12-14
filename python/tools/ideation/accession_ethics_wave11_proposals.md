# Wave 11 biomedical consistency checks

Each proposal checks a published endpoint against the authors’ own definitions. Require an unambiguous subject, specimen or time key and enough precision to exclude every compatible reconstruction. Preserve source cells, formulas, rounding bounds and exclusions for independent review. Yield and runtime remain unmeasured.

## Tumor mutational burden exceeds the callable territory calculation

Reconcile a reported immunotherapy eligibility stratum with the exact qualifying somatic mutation count and callable megabases from the same biopsy, panel build and filter version. This affects eligibility and subgroup analyses.

Compute the interval of counts per callable megabase over all allowed denominator rounding, then apply the paper’s threshold and tie rule. Require a complete post-filter variant list or a final count, positive capture territory and an explicit unadjusted quotient. Abstain for proprietary calibration, different specimens, subclones counted by weight, uncertain coverage or pooled serial samples.

Plant 12 qualifying variants over 2.00 callable megabases in a stratum requiring at least 10 per megabase. Keep an exact boundary case and an adjusted assay as controls. Export the specimen key, filtered count, footprint, resulting interval and reported stratum.

## Cerebral perfusion pressure contradicts synchronized invasive monitoring

Test neurocritical care endpoints defined as arterial mean pressure minus intracranial pressure at the same anatomical zero. A discrepancy can change reported duration below a trial’s perfusion target.

Join timestamped channel pairs with documented transducer references, sampling intervals, exclusions and clock corrections. Subtract pressure intervals, apply the protocol’s valid-time weights and bound time below threshold with unknown intervals counted both ways. Exclude mixed height references, alternative venous-pressure formulas, asynchronous summaries and undocumented gaps.

Plant a complete ten-minute trace at 82 and 18 mmHg reported as ten minutes below 60. Retain a threshold-straddling trace and a missing channel as controls. Export channel identifiers, reference level, valid minutes and the impossible duration.

## Kidney function eligibility contradicts the specified filtration equation

Audit exclusion thresholds in renal safety and drug trials using patient-level baseline creatinine, units, age, sex variable and the exact equation version printed in the protocol. Endpoint eligibility can change the safety population.

Evaluate the stated piecewise equation over input rounding intervals, including breakpoints. Compare only like indexed units or use the documented body surface area for conversion. Require a fixed enrollment draw and exclude measured clearance, alternative filtration markers, retesting rules, waivers and acute unstable values.

Plant a subject whose maximum reconstructed value is 42 when enrollment requires at least 60 in the same units. Keep an indexed-to-absolute conversion and a valid repeat draw as controls. Export equation version, draw, unit conversions, interval and eligibility row.

## Melanoma primary tumor category conflicts with final histopathology

Check cutaneous melanoma trial staging against the specimen-level invasive thickness and ulceration fields used by the study’s named staging edition. Incorrect strata can alter reported adjuvant treatment comparisons.

Encode the authors’ edition-specific primary tumor lookup and rounding convention as a versioned table. Enumerate all categories compatible with thickness precision and definitive ulceration status. Compare with the pathological primary category alone. Require a final complete specimen and exclude transected biopsies, clinical staging, noncutaneous tumors, multiple primaries, ambiguous ulceration and post-treatment specimens.

Plant an unequivocally thick lesion assigned the study table’s thinnest category. Keep a value straddling a cutoff and an incomplete biopsy as controls. Export the pathology accession, thickness bounds, ulceration, edition, allowed categories and reported code.
