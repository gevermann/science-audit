# Five checks for clinical and translational evidence

Each check produces a review lead. A transcription error, correction or omitted method can resolve a discrepancy. None establishes intent. Preserve versioned sources, hashes, exact printed values, analysis identifiers, exclusions and a reproducible witness. Record abstentions separately. Review each candidate against the original source and amendments before escalation. For validation, split by trial or laboratory and pair each injected discrepancy with a compatible boundary case. Hit rates are unknown. Compute budgets below assume cached structured inputs and exclude retrieval.

## W2.1 Reference-normalized qPCR fold closure

**Application.** Check molecular response claims used to nominate oncology biomarkers or treatment targets.

**Inputs.** Plate map, target and reference Cq values, sample and calibrator IDs, replicate exclusions, averaging order, efficiencies and signed comparison. Require an explicit equal-efficiency base-2 calculation. Keep the exact reference gene set fixed across comparisons.

**Test.** For each group g compute d(g) = mean target Cq minus the specified reference Cq average. The reported fold for A relative to B must intersect 2^(d(B) − d(A)). Propagate half-last-digit intervals through the grouping and exponentiation with outward rounding. In a linked A/B, B/C, A/C series from the same group means, require F(A/B) × F(B/C) to intersect F(A/C). Shared reference values must be consistent across all targets in one sample. Solve the linear constraints jointly in log space when references repeat.

**Witness and controls.** If d(A) = 4.00 and d(B) = 6.00, 4.0-fold is compatible and 0.25-fold contradicts that orientation. Reverse the calibrator as a negative control. Abstain on differing plates without a bridge, undetermined cycles, efficiency correction, an arithmetic mean of per-sample folds or ambiguous normalization. Export the plate cells, reference IDs and feasible fold interval. Budget 8 ms.

## W2.2 Forest plot weights and heterogeneity closure

**Application.** Check the numerical evidence behind guideline-driving pooled benefits or harms.

**Inputs.** Versioned forest table, effect measure, study IDs, exclusions, standard errors, model, displayed weights, Q, degrees of freedom and I². Require independent study rows and the declared inverse-variance model.

**Test.** Convert ratios to log effects yᵢ. With fixed weights wᵢ = 1/SEᵢ², bound the weighted mean and Q = Σ wᵢ(yᵢ − mean)². For k included rows and Q > 0 check I² = 100 × max(0, 1 − (k − 1)/Q). For explicit random-effects weights use 1/(SEᵢ² + τ²) for pooling and retain fixed weights for conventional Q. Propagate rounding conservatively. If an unweighted Egger regression is explicitly specified, reproduce its intercept from yᵢ/SEᵢ versus 1/SEᵢ on the identical rows. Asymmetry alone never triggers a finding.

**Witness and controls.** Two fixed-effect rows at 0 and 2 with unit SE imply pooled effect 1, Q = 2 and I² = 50%. Inject 95% I² at precise inputs. Test a changed exclusion and rounded weights. Abstain on dependent contrasts, unknown corrections, alternate heterogeneity estimators or plot coordinates without printed data. Export the contributing rows and disjoint intervals. Budget 15 ms.

## W2.3 Reagent identity and knockout lineage conflict

**Application.** Check target validation in preclinical drug studies before treating a reported signal as target-specific.

**Inputs.** Lot and date, antibody catalog and RRID records with historical aliases, exact clone, host and target, cell-line accession and authenticated derivative, perturbation record, assay panel and claimed specificity.

**Test.** Resolve a catalog number and RRID independently as of the experiment date. Intersect possible clone identities, then join explicitly named target isoforms and epitopes to the documented lineage and deleted sequence. Flag a conflicting identity only if the catalog and RRID sets are disjoint. Separately flag a claimed intact endogenous epitope in a sequence-confirmed derivative lacking every copy of that epitope. A band by itself can reflect cross-reactivity.

**Witness and controls.** Two authoritative records for different clones under the same stated reagent identity supply the first witness. A deletion of all copies spanning the mapped epitope supplies the second. Test catalog renumbering and a rescue construct as negatives. Abstain on uncertain lineage, mixed cultures, partial knockouts, unknown epitope, unverified species predictions or untracked rebranding. Export dated accession paths and the exact claim. Budget 12 ms.

## W2.4 Hill midpoint and potency rank feasibility

**Application.** Check reported drug potency and selectivity ratios used to prioritize compounds.

**Inputs.** Same cell line, exposure time, concentration units, normalization, fitted response table, asymptotes, slope convention and relative IC50. Require a specified four-parameter decreasing Hill fit with positive slope.

**Test.** For fitted points use y = B + (T − B)/(1 + (x/C)^h). Require the printed relative midpoint C to admit y(C) = (T+B)/2. For interior points, bound log((T−y)/(y−B)) = h × (log x − log C) using outward intervals. Intersect admissible C ranges and propagate to the reported selectivity ratio. Reject only when no shared parameter set can work. Raw observations may deviate from the fit.

**Witness and controls.** With B = 20, T = 100, C = 10 and h = 1, the fitted value at 10 is 60. Inject a fitted value of 90. Keep the same 90 as a noisy observation for a negative control. Abstain on absolute 50% inhibition, biphasic fits, mixed mass and molar units without a conversion or censored potencies. Export fitted rows, units and empty intersection. Budget 10 ms.

## W2.5 Active recommendation dependence on withdrawn trials

**Application.** Prioritize current clinical recommendations whose stated evidence may need reassessment.

**Inputs.** Guideline version, active status, evidence cutoff, recommendation and evidence profile IDs, included-study tables, trial registration and DOI crosswalk, formal withdrawal or retraction notices, replacements and correction dates. Maintain a separate watch list for unresolved scanner leads.

**Test.** Trace each recommendation to its graded evidence profile, linked synthesis, included outcome row and exact trial report. Require affirmative inclusion and chronology. De-duplicate reports by trial and analysis. Separate notices predating evidence cutoff from later notices. If reproducible, recompute the prespecified synthesis excluding affected rows and record whether it crosses the guideline's own decision threshold. Keep unresolved leads separate from publisher-confirmed withdrawals.

**Witness and controls.** A current recommendation supported by a pooled estimate containing a formally retracted row is a review lead. A citation in a bibliography, explicit exclusion, superseded guideline or corrected replacement is a negative control. Abstain on uncertain trial linkage, stale guideline status or missing outcome membership. Export the dated citation path, inclusion excerpt and sensitivity result. No automatic treatment advice or causal claim. Budget 25 ms per cached evidence profile.
