# Four clinical consistency checks for source review

These proposals use study-defined identities. Each check should preserve source identifiers, exact printed tokens, units, caption, footnotes and the Methods definition. Expand printed measurements by half a unit of their last displayed digit before testing. A disjoint interval warrants review of the original report and any corrections. It says nothing about cause or intent. Yield and runtime remain unmeasured.

## Live-born infant total conflicts with delivery multiplicity

**Domain** Reproductive medicine and neonatal safety

**Inputs** Linkage between treatment arm and delivery cohort | Number of deliveries by exact number of live-born infants | Published total live-born infants before neonatal exclusions

**Rule** In a complete delivery register, let L_k count deliveries with exactly k live-born infants. The neonatal denominator at birth must equal the sum of k times L_k. Where only a subset of births has a known multiplicity, use its weighted sum solely as a lower bound. Check the same trial arm and cutoff. A denominator error can change the reported incidence of neonatal morbidity after assisted reproduction.

**Validation** With 80 singleton live births and 10 deliveries each yielding two live-born twins, accept 100 neonates and reject 90. Require live-born multiplicity, excluding counts of fetuses, clinical pregnancies, stillbirths, infants surviving to discharge, open-ended strata and multiple reports of the same delivery.

## Vaccine fold rise conflicts with matched geometric titers

**Domain** Vaccine immunogenicity

**Inputs** Same paired participants before and after vaccination | Assay, strain, visit, censoring and weights | Baseline and follow-up geometric mean titers and geometric mean individual fold rise

**Rule** On the identical positive paired sample with identical weights and substitutions, the geometric mean of individual post/pre ratios equals the ratio of post and pre geometric means. Divide opposite endpoints of their display intervals. Compare with the reported fold rise on the same scale. This can affect interpretation of a booster response.

**Validation** Accept a fold rise of 4.00 from titers of 40.0 and 160.0. Reject 6.00. Exclude adjusted means, arithmetic fold changes, seroresponse proportions, different missing-data sets and unequal handling of values below quantification.

## Antibiotic susceptibility percentile conflicts with isolate counts

**Domain** Clinical microbiology and antimicrobial resistance surveillance

**Inputs** Organism, drug, specimen stratum and laboratory method | Exact isolate counts by minimum inhibitory concentration bin | Published MIC90 and explicit nearest-rank definition

**Rule** For an exhaustive distribution of n isolates where the study defines MIC90 as the lowest tested concentration inhibiting at least 90% of isolates, locate observation ceil(0.9n) in ascending concentration order. The compatible concentration interval is the bin containing that rank. Flag only disjoint reported MIC90 values, preserving censoring at assay extremes. The result can change comparative susceptibility claims for resistant infections.

**Validation** For 100 isolates distributed as 80 at 1, 9 at 2 and 11 at 4 mg/L, accept 4 and reject 2 mg/L. Moving one isolate from 4 to 2 makes 2 correct. Exclude interpolated quantiles, mixed methods, unmatched deduplication, nonexhaustive bins and uncertain units.

## Ventilator oxygenation index conflicts with synchronized measurements

**Domain** Pediatric critical care

**Inputs** Patient, measurement time and ventilation mode | Mean airway pressure, arterial oxygen tension and inspired oxygen fraction | Reported oxygenation index and study equation

**Rule** For a study defining OI = 100 × mean airway pressure × FiO₂ / PaO₂, require the simultaneous ventilator settings and arterial blood gas from one individual. Normalize oxygen fraction from percent if needed and use the equation's pressure units. Bound the positive numerator and denominator in opposite directions. Compare the feasible index with its reported interval and any study-defined escalation stratum.

**Validation** For 15.0 cm H₂O, FiO₂ 0.60 and PaO₂ 60.0 mmHg, accept 15.0 and reject 25.0. Exclude pulse oximetry substitutions, mean arterial pressure, independently selected daily extremes, averaged indices and uncertain timestamps.
