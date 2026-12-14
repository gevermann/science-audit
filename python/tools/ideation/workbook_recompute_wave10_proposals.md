# Four candidate biomedical audit rules

These are proposals. Their yields and costs have not been measured. Each uses the paper’s own endpoint definition, units and population. None supplies clinical cutoffs. Archive the paper version, exact passage, source file hash, cell references, joins, exclusions, tested conventions and the smallest numerical witness. Keep blinded or incompletely linked observations unknown. Apply closed half-last-place intervals with outward rounding, widen for documented truncation and censoring, and abstain if any eligible convention can produce the claim. A positive result calls for source review.

## Albuminuria remission incompatible with same-specimen urine measurements

**Decision.** A kidney trial’s reported remission count can depend on a concentration ratio that appears only in derived fields. Reconstruct the count from the deposited measurements.

**Inputs.** Specimen and participant IDs, visit dates, arm, urinary albumin and creatinine concentrations and units, quantitation limits, the trial’s remission threshold and confirmation window, and the analysis set.

**Algorithm.** For each same-specimen pair convert albumin to mg/L and creatinine to g/L, then bound the quotient in mg/g by dividing opposite interval endpoints. For a molar denominator retain mg/mmol where that is the stated scale. For each patient enumerate all eligible visit pairs and enforce the stated confirmation and baseline rules. Compute the minimum and maximum possible remissions by arm. Flag a reported count outside the interval only if the claimed arm contrast also changes materially.

**Vetoes.** Do not divide group averages. Reject mixed samples, timed excretion endpoints, substituted collection windows, unclear denominator units, and unresolved imputation. If creatinine could be zero, leave that observation unclassified.

**Test.** At a study-defined threshold below 30 mg/g, two confirmed visits each at 80.00 mg/L and 1.00 g/L cannot qualify. Change the albumin measurements to 20.00 for a clean control. Censor both below 100 and require abstention.

## Osteoporosis responder classification contradicts the declared DXA reference

**Decision.** Verify claims that participants moved above a trial-defined bone density threshold. A shift in the selected site or reference can change both eligibility and benefit estimates.

**Inputs.** Participant, visit, scanner calibration, anatomical site, side, areal bone mineral density, the authors’ stated young-adult reference mean and SD, T-score and responder definition.

**Algorithm.** Match each observation to exactly one reference stratum. Evaluate all endpoint combinations of (density minus reference mean) divided by positive reference SD. Propagate the resulting score intervals through the stated site selection rule, including a minimum over sites if required. Compare the feasible number crossing the stated threshold with the raw responder table. Retain a case only when the row-level mismatch changes eligibility or the endpoint count.

**Vetoes.** Exclude Z-scores, volumetric measurements, unresolved reference versions, transformed or cross-calibrated values without coefficients, vertebral exclusions and missing required sites.

**Test.** With density 0.7000, reference 1.0000 and SD 0.1000, a stored T-score of −1.0 cannot support crossing above −2.5. Use −3.0 as a control and repeat with a missing reference to test abstention.

## Anticoagulant adherence exceeds unique days supplied

**Decision.** Check whether an adherence subgroup used for stroke prevention analyses is achievable from complete pharmacy records.

**Inputs.** Enrollment days, index date, days supplied per dispensing, agent, reversals, inpatient stays, switches, permitted carry-in, stockpiling rules, censoring and the exact proportion-of-days-covered definition.

**Algorithm.** Reconstruct covered calendar days on the eligible time axis. Cancel reversed transactions, propagate permitted inventory, union coverage across eligible agents, and count a day only once. Evaluate every allowed ordering for same-day switches and ambiguous admission boundaries. Bound numerator and denominator jointly under each policy. Flag only if the claimed adherence category is impossible for all policies and changes the reported outcome stratum.

**Vetoes.** Require closed dispensing capture and a defined lookback. Exclude medication possession ratios, unmeasured samples, unrecorded dose changes, uncertain outside supplies, and unspecified treatment holds.

**Test.** Two 30-day fills on days 1 and 16 with no carry-in cover at most 60 of 90 eligible days under full carryover. A claim of at least 80% is impossible. Add a third 30-day fill on day 61 for a passing control under carryover.

## Neonatal hypothermia exposure contradicts timestamped core temperatures

**Decision.** Check claims about achieving a target temperature during therapeutic cooling when the paper reports time in range or a continuous qualifying interval.

**Inputs.** Infant ID, treatment start and stop, temperature channel, acquisition timestamps, device precision, permitted interpolation, target band, minimum dwell duration, and rules for outages and rewarming.

**Algorithm.** Normalize timestamps to one timeline and clip segments to the protocol window. For linear interpolation, interpolate lower and upper sensor envelopes. Their intersection with the target band bounds possible exposure, and simultaneous containment gives guaranteed exposure. Also evaluate step-hold if permitted. Treat unobserved eligible spans as possibly entirely in range for the upper bound. Merge adjoining spans before testing uninterrupted dwell. Flag only when the claimed duration exceeds every upper bound or falls below every lower bound and changes a prespecified endpoint.

**Vetoes.** Exclude skin measurements, unlinked probes, unknown clocks, clinician overrides with undocumented timing and adaptive target bands without a change log.

**Test.** For an illustrative band of 33–34 degrees and piecewise-linear readings 35, 33.5, 35 at minutes 0, 30 and 60, only 20 minutes qualify at exact precision. A claimed 45 minutes fails. Twenty minutes passes. Declaring the full hour missing must prevent a flag.
