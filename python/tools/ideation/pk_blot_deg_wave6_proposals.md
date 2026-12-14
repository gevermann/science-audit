# Wave 6 biomedical consistency checks

Each screen produces a source-linked arithmetic question. Run in linear time over eligible records. Preserve displayed precision, original units, identifiers, exclusions, and every operand. Report the distance between disjoint intervals. Treat unmatched observations as missing. Prioritize discrepancies that change a paper’s prespecified classification. Yield and false-positive rates remain unmeasured.

## Ventricular ejection fraction conflicts with paired chamber volumes

**Domain** Cardio-oncology imaging

**Inputs** Same patient, visit, ventricle, beat, imaging sequence, segmentation, end-diastolic and end-systolic volumes and reported volumetric ejection fraction.

**Test** For positive EDV and nonnegative ESV in common units, bound EF by 100 × (1 − ESV / EDV) using both extreme ratios. Accept consistently indexed volumes. Compare the reconstructed fraction to the published percentage. A discrepancy could change the count of cancer therapy recipients meeting a ventricular dysfunction endpoint.

**Review** Match image identifiers and view the source contours’ volume export. Exclude visual estimates, different beats, alternative modalities, mixed indexing and group averages. EDV 120 mL and ESV 48 mL yield 60%. Accept 60 and reject 40 with whole-unit rounding.

## Radiation equivalent dose conflicts with the delivered fraction schedule

**Domain** Radiation oncology

**Inputs** Per-patient treatment site, completed fractions, dose per fraction in Gy, explicitly selected tissue α/β in Gy, model and reported EQD2.

**Test** For a declared linear-quadratic calculation with complete repair, sum n × d × (d + α/β) / (2 + α/β) over phases at the same reference point. For each phase, take the hull over both endpoints of d and α/β. The derivative in α/β changes sign at d = 2. Report disagreements that change the stated dose escalation comparison. This check uses fractionation, independent of dose-volume histograms.

**Review** Exclude repopulation, incomplete repair, spatially different boosts, relative biological effectiveness adjustments and mixed prescription versus delivered dose. With exact α/β = 10 Gy, ten 3 Gy fractions yield 32.5 Gy EQD2. Reject 45 Gy.

## Platelet transfusion response conflicts with the infused platelet count

**Domain** Hematology and transfusion medicine

**Inputs** Transfusion ID, matched pre- and post-transfusion platelet counts, sampling window, recipient body surface area, actual infused platelet count and corrected count increment (CCI).

**Test** Under the paper’s conventional CCI definition, multiply the platelet increment per microliter by area in square meters and divide by the number of infused units of 10¹¹ platelets. Convert counts in 10⁹/L by multiplying by 1,000. Use all corners for signed increments and positive denominators. Discrepancies can alter refractory-response classifications.

**Review** Require measured product content and matching windows. Exclude estimated bag yields, intervening transfusions, pooled summaries and percentage platelet recovery. A rise from 10 to 25 × 10⁹/L at 1.8 m² after 3 × 10¹¹ platelets gives 9,000. Accept 9,000 and reject 900.

## Acid–base endpoint conflicts with same-draw electrolyte measurements

**Domain** Critical care and toxicology

**Inputs** Specimen and time, sodium, chloride, bicarbonate, optionally potassium and albumin, the declared anion-gap equation and reported endpoint.

**Test** Evaluate Na − Cl − bicarbonate in mmol/L using the lower sodium and upper subtrahends for the lower bound and the reverse for the upper. Include potassium or albumin correction only under the specified convention. Apply the study’s endpoint rule to each feasible interval. A reversal can change reported time to metabolic recovery.

**Review** Require one chemistry panel, consistent units and matched correction convention. Exclude different draws, mixed blood gas and chemistry results, corrected sodium without its inputs and unspecified corrections. At Na 140, Cl 104 and bicarbonate 20 the uncorrected potassium-free gap is 16. Accept 16 and reject 7 with whole-unit rounding.
