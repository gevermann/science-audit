# Wave 8 biomedical consistency screens

Use each study's stated definition. Match specimen, visit, analysis set and units before testing. Expand published numbers by half the final displayed unit and propagate closed intervals. Keep source coordinates, equations, bounds and exclusion reasons. An empty intersection prompts source review. All yield and compute costs are unmeasured.

## Tumor biomarker H-score outside the staining distribution

**Domain** Oncology pathology

**Inputs** Specimen ID | Marker | Tumor compartment | Percentages at intensities 0 through 3 | Reported H-score | Eligibility cutoff

**Rule** For a protocol defining H as the sum of intensity times percentage, start each bin at its lower bound. Allocate the remainder to 100% in ascending intensity order for the minimum, descending for the maximum, respecting each upper bound. Report a mismatch only if the published H interval misses the feasible range. Prioritize errors changing a targeted-therapy stratum. Four bins per specimen allow direct screening of pathology tables.

**Control** With 10%, 20%, 30%, 40% the point estimate is 200. A score of 265 fails even allowing whole-percent rounding. Abstain for Allred scoring, separate stromal regions, different cores, spatial weights or undocumented scoring rules.

## Amyloid classification conflicts with paired CSF peptide concentrations

**Domain** Neurodegeneration

**Inputs** Sample and draw IDs | Aβ42 and Aβ40 concentrations | Assay and units | Declared ratio cutoff and direction | Assigned amyloid status

**Rule** For studies classifying patients solely by Aβ42/Aβ40, normalize units and divide the lowest possible numerator by the highest denominator and vice versa. Parse percent and reciprocal conventions explicitly. Compare the attainable ratio interval with the status interval, respecting whether the cutoff is inclusive. Prioritize disagreements affecting entry to a treatment cohort. A linear join suffices for matched laboratory exports.

**Control** For a protocol defining positivity below 0.060, 500 and 10,000 in the same units support positive and exclude negative. Abstain for nonpositive denominator bounds, censored values, PET adjudication, equivocal zones, composite criteria and pooled group means.

## Delivered CAR-positive cell dose conflicts with infusion records

**Domain** Cellular therapy

**Inputs** Recipient and infusion IDs | Complete bag list | Actual infused volumes | Viable T-cell concentrations | CAR fraction among viable T cells | Dosing weight | Reported cells per kilogram

**Rule** For each infusion sum the products of delivered volume, viable T cells per mL and the corresponding CAR fraction across bags. Divide by the protocol dosing weight in kg. Test the reported dose against the resulting interval and prioritize discrepancies crossing dose-escalation cohorts. A single pass over signed bag records supports independent checks of exposure assignments in toxicity analyses.

**Control** Two 20 mL bags at 5 million viable T cells/mL, each 50% CAR positive, give 2 million CAR-positive cells/kg at 50 kg. A reported 4 million/kg fails. Exclude planned volumes, partial records, alternate denominators, flat dosing and concentrations already restricted to CAR-positive cells.

## Reperfusion success contradicts final angiographic grades

**Domain** Stroke intervention

**Inputs** Procedure ID | Final core-lab grade | Prespecified mTICI or eTICI version | Success threshold | Arm membership | Missing-data rule | Success count

**Rule** Build the grade order from the trial protocol, then classify the last eligible angiogram per procedure. Count definite successes and add only genuinely uncertain grades for the upper bound, applying any mandated failure imputation first. Escalate a reported count outside this range, especially when the most favorable correction reverses the arm ordering. Ordinal grade tables can be screened without image processing.

**Control** Under a final mTICI 2b or better rule, grades 2a, 2b, 3 and one unresolved reading permit two to three successes. Four fails. Exclude first-pass endpoints, operator ratings compared with core-lab readings, incompatible grading versions, rescue exclusions and multi-vessel aggregation without an explicit rule.
