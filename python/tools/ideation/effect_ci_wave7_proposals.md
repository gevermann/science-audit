# Wave 7 clinical detector proposals

These are source-review screens. Each uses the equation or endpoint rule declared in the study. Compare closed intervals derived from the last displayed digit and retain the original units, record IDs and source locations. Require an empty intersection before escalation. Yield is unmeasured.

## Aortic valve area conflicts with Doppler stroke volume

**Domain** Cardiology

**Inputs** Same examination and beat selection | Circular LVOT diameter in cm | LVOT and aortic velocity-time integrals in cm | Continuity-derived area in cm²

**Test** For a study using the circular outflow tract model, compute π × diameter² × LVOT integral / (4 × aortic integral). Use the smallest numerator and largest denominator for the lower bound and reverse for the upper bound. Prioritize a mismatch that crosses the study's valve-severity threshold. Echocardiography spreadsheets often contain all three component measurements.

**Validation** Diameter 2.00, integrals 20.0 and 80.0 allow 0.79 cm² and exclude 1.40 cm². Exclude planimetry, area indexed to body surface, noncircular imaging models, different visits and products of cohort means.

## Target-lesion progression before the protocol threshold

**Domain** Oncology

**Inputs** Patient and scan dates | Complete serial target lesion sums in mm | Recorded nadir and explicit target-only progression basis | Protocol thresholds

**Test** For a protocol requiring both a 20% increase from nadir and 5 mm absolute growth, reconstruct the minimum sum over baseline and all prior evaluable scans. Even the highest current sum must reach both 1.2 times the lowest possible nadir and that nadir plus 5 mm. Flag an impossible target-only progression date that enters the progression-free survival analysis. Serial lesion listings support a single pass per patient.

**Validation** With a 20.0 mm nadir, 24.2 mm fails the absolute test and 25.5 mm passes both. Exclude new lesions, non-target progression, investigator overrides, incomplete imaging histories and immune response rules.

## Calculated bicarbonate conflicts with a paired blood gas

**Domain** Critical care

**Inputs** Sample ID and timestamp | Arterial pH and carbon dioxide pressure | Actual calculated bicarbonate | Analyzer equation and temperature convention

**Test** When the analyzer declares B = α × PCO₂ × 10^(pH − pK), evaluate its monotonic endpoints using the declared constants and pressure units. Compare with calculated bicarbonate from that sample. Prioritize disagreements that change the study's acid-base classification. Blood gas exports allow direct joins without patient linkage across sites.

**Validation** With α = 0.030, pK = 6.10, pH 7.400 and PCO₂ 40.0 mmHg, accept 23.9 mmol/L and reject 15.0. Exclude standard bicarbonate, measured total CO₂, separately averaged values and temperature or unit ambiguity.

## Embryo transfer dates contradict reported gestational age

**Domain** Perinatal epidemiology

**Inputs** Pregnancy ID | Transfer date and embryo age in days | Delivery date | Study dating rule and gestational age precision

**Test** For a study assigning gestational day 14 at fertilization, add elapsed calendar days from transfer to birth, developmental age at transfer and 14 days. Convert completed weeks into seven-day intervals. Prioritize contradictions that move a delivery across the study's preterm endpoint. Linked fertility and delivery registers supply the dates directly.

**Validation** A day-five embryo delivered 240 days after transfer gives 259 days or 37 completed weeks. Reject 35 weeks. Exclude spontaneous conceptions, redating, donor-cycle date ambiguity, inconsistent date shifts and unlinked transfers. Frozen storage days do not count as developmental age.
