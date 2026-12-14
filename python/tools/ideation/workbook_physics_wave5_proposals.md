# Wave 5 biomedical workbook screens

These are deterministic review rules. Each uses a study's own definitions, records the exact source cells and propagates rounding intervals. Yield and implementation cost are unmeasured. Prioritize complete downloadable tables, then validate on blinded clean and perturbed tables before estimating yield.

## Drug exposure outside the stated trapezoidal integral

**Domain** Pharmacokinetics

**Inputs** Subject and period identifiers, actual times, concentrations, units, quantitation flags, integration convention and reported AUC to the last observation.

**Test** For a complete individual series with stated linear integration, sum (tᵢ₊₁ − tᵢ)(Cᵢ + Cᵢ₊₁)/2. Bound each term using nonnegative concentration intervals and ordered time intervals. A printed AUC interval disjoint from the sum is inconsistent with that series. Prioritize discrepancies that change exposure ratios in comparative studies. Runtime is linear after time sorting.

**Review** Export all segment contributions and the first incompatible bound. Exclude extrapolated AUC, log-down methods, population predictions, ambiguous below-limit substitutions and mean curves with unequal schedules. Check 0, 4, 0 on hours 0, 1, 3 gives 6. Plant 12 as the failing value.

## Pathological complete responses conflict with residual tumor staging

**Domain** Neoadjuvant oncology

**Inputs** Linked participant ID, arm, surgery, residual primary and nodal stages, pathology review version, analysis denominator and the paper's exact pCR definition.

**Test** Compile the stated stage predicate into allowed primary and nodal stage pairs. Count definite successes L and possible successes U, allowing any unresolved record to succeed or fail as the protocol permits. Intersect [L,U] with the integer counts allowed by the reported percentage. Prioritize empty intersections that change the direction of an arm comparison. One pass per arm suffices.

**Review** Export patient aliases, stage cells and the explicit predicate. Keep central and local review separate. Abstain on ambiguous in situ disease, isolated tumor cells or missing denominators. Under a stated ypT0/is and ypN0 rule, a ypTis N0 case qualifies and ypT0 N1 fails. A report of two responses in that pair is incompatible.

## Liver safety threshold counts contradict dated laboratory results

**Domain** Drug safety surveillance

**Inputs** Participant ID, arm, visit dates, analytes, assay-specific upper limits, protocol window and the exact biochemical screening rule.

**Test** Divide each recorded value by its visit-specific limit with outward rounding. Use a sliding date window to test the study's stated joint enzyme and bilirubin predicate, including any required alkaline phosphatase condition. Deduplicate within participant. Compare definite and possible counts with the published number meeting the laboratory screen. This can identify understated safety signals without inferring clinical causality.

**Review** Supply the smallest qualifying date and cell sets. Exclude adjudicated clinical outcomes, unresolved baseline exclusions, mixed units and unknown thresholds. For a stated same-day rule with ratios above 3 and 2, exact ratios 4 and 3 contradict a zero count. Move the second observation to another day as a negative control.

## Dialysis clearance summary conflicts with paired urea measurements

**Domain** Renal replacement trials

**Inputs** Session ID, participant ID, pre- and post-session urea, units, sampling protocol, exclusions, weights and reported urea reduction ratio.

**Test** Compute 100(1 − post/pre) with positive denominators and interval arithmetic. Aggregate under the declared session or patient weighting. Where order is ambiguous, admit both mean of ratios and ratio of means. Compare with the printed interval and prioritize errors that reverse the reported adequacy comparison. Grouping is linear in session count.

**Review** Export the session cells, feasible ratio interval and weighting. Exclude rebound-corrected values, unmatched sessions, mixed solutes and Kt/V endpoints. A pair of 60 and 15 gives 75 percent. A printed 50 percent fails. Repeated sessions from one participant must remain grouped when patient weighting is specified.
