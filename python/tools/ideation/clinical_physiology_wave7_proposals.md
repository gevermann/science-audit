# Wave 7 clinical detector proposals

Each screen tests a study's own endpoint definition and requires review of the underlying records. Use closed rounding intervals and keep ambiguous cases in the feasible set. Preserve source coordinates and protocol versions. Yield is unmeasured.

## Virologic suppression conflicts with censored RNA results

**Domain** HIV treatment

**Inputs** Arm, participant, assay version and reporting limit, selected visit, censored RNA results in copies/mL, missingness and the protocol's suppression rule.

**Test** Convert each result into an interval, retaining open ends for strict inequalities. Apply the trial's visit selection and missing-as-failure rule. Count participants definitely and possibly below the threshold. Compare that integer range with the reported suppression rate and denominator. Repeat by arm to identify reversals of a treatment contrast. A single pass over assay exports handles the common censoring conventions.

**Validation** At a strict threshold of 50, results below 20, below 100, and exactly 80 allow one or two successes. Three is impossible. Exclude discordant repeat assays without a visit selection rule, nonmatching windows and changes in endpoint population.

## Incident kidney injury conflicts with the protocol creatinine window

**Domain** Acute kidney injury

**Inputs** Dated serum creatinine series in common units, protocol-defined baseline and timing, dialysis history, eligibility and the declared creatinine-only endpoint.

**Test** Maintain the minimum lower and upper baseline within each eligible lookback window. For each current measurement, test the absolute increase and fold increase by interval endpoints under the declared time limits. Count participants with definite and possible first events. Check the arm total and benefit direction. Sliding minima keep cost linear in sorted laboratory records.

**Validation** For a trial defining an event solely by an increase of at least 0.30 mg/dL within 48 hours, a rise from 0.80 to 1.20 within 24 hours qualifies. The same two isolated measurements 72 hours apart cannot establish that event. Exclude incomplete lab capture for negative assertions, urine-output criteria, replacement therapy overrides and unresolved baseline substitutions.

## Bronchodilator responder counts conflict with paired spirometry

**Domain** Respiratory trials

**Inputs** Person, visit, pre- and post-dose FEV1 in liters, accepted maneuvers, denominator and the declared response criteria.

**Test** Under a rule requiring both an absolute gain A and a relative gain r, bound post-dose FEV1 against max(pre + A, pre × (1 + r)). Use opposite rounding endpoints to classify definite, possible and excluded response. Compare the possible arm count with the primary outcome. This uses one pair per participant and avoids reconstructing individual responses from means.

**Validation** At A = 0.20 L and r = 0.12, a rise from 2.50 to 2.75 L fails the relative test. A rise to 2.90 L passes both. Exclude protocols allowing FVC as an alternative, percent-predicted definitions, nonmatching doses and rejected maneuvers.

## Vaccine efficacy conflicts with unadjusted person-time incidence

**Domain** Vaccine efficacy trials

**Inputs** Randomized arms, adjudicated first cases, at-risk person-time with units, surveillance start and end, analysis set and the specified crude incidence estimator.

**Test** For positive control incidence, bound 100 × (1 − cases_v × time_c / (cases_c × time_v)) over printed exposure intervals. Intersect with the efficacy interval from its last displayed digit. A constant-cost table check can identify a reversal in protection after unequal follow-up.

**Validation** With 10 versus 20 cases over 500 versus 1000 person-years, efficacy is 0%, despite a twofold difference in case counts. Equal exposure would support 50%. Exclude adjusted or stratified models, recurrent endpoints, differing surveillance windows and comparisons to a cumulative risk estimator.
