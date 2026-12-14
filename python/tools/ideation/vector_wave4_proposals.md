# Four checks on clinical claims

Each check identifies a specific inconsistency for review. Retain the source version, quoted definitions, table or figure coordinates, and the most favorable calculation under printed rounding. A positive result can reflect a reporting error. Hit rates and runtime are unmeasured.

## Competing first events exceed the available probability

In a transplant cohort, reconcile the cumulative incidence of first relapse and first death without relapse with relapse-free survival at one landmark. For a common Aalen–Johansen analysis of these exhaustive states, the three estimates sum to one. Test whether the sum of the rounding intervals includes one. Excess probability can distort the apparent balance of disease control and treatment mortality.

**Validation.** At two years, 24% relapse, 16% nonrelapse death and 71% relapse-free survival give a lower bound of 109.5% at whole-percent precision. Accept 60% survival. Require matching risk sets, estimators, event definitions, time origin and cutoff. Exclude separate cause-specific Kaplan–Meier complements, adjusted predictions, recurrent events and overlapping causes.

## Stroke treatment delay quantiles violate the patient timeline

Match door-to-imaging, imaging-to-needle and door-to-needle summaries for the same complete set of treated patients. When total time T equals X plus Y, at least half the observations have both X and Y at or below their respective 75th percentiles under the empirical inverse CDF. Thus the 50th percentile of T cannot exceed the sum of those upper quartiles. Check attainable ranks for the actual sample size and reported quantile convention before challenging a claimed workflow improvement.

**Validation.** For 101 patients with nearest-rank quartiles of 18 and 27 minutes, at least 51 have total times at most 45 minutes. A median of 59 conflicts even after minute rounding. Accept 42. Exclude transfers with different clocks, overlapping intervals, unmatched missing data and unspecified quantile rules when rank uncertainty changes the result.

## Decision curve benefit contradicts the treatment counts

Recompute unstandardized net benefit for a clinical prediction model from the same validation cohort's true positives, false positives and threshold probability p. The quantity is (TP − FP × p/(1 − p))/N. Compare its rounding interval with the published decision curve and check whether the discrepancy reverses the recommendation against treating nobody.

**Validation.** At p = 0.20, TP = 12 and FP = 60 among 200 people imply −0.015. A claim of +0.025 reverses the sign. Accept −1.5 per 100. Match endpoint, horizon, threshold inclusion rule and model version. Exclude prevalence correction, utility adjustments, time-dependent weighting, bootstrap correction and standardized curves.

## Interim efficacy declared before the stopping boundary was crossed

Link a trial's early efficacy declaration to its dated monitoring charter, actual information fraction and specified nominal boundary for that look. Normalize the direction and tail of the unadjusted test. Flag a claim that the prespecified efficacy boundary was crossed only when the entire reported p-value interval exceeds the permitted value. Premature stopping can affect the evidence supporting adoption.

**Validation.** A first look requiring one-sided p ≤ 0.003 cannot cross on a one-sided p of 0.012. Accept 0.002. Require the same endpoint, look and test statistic. Exclude discretionary safety stops, revised boundaries, stagewise adjusted p-values and spending rules that cannot be evaluated at the observed information fraction.
