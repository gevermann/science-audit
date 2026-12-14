# Four audits of treatment evidence

These checks identify contradictions for source review. A transcription error or an omitted method can explain a discrepancy. Each check retains the paper version, analysis ID, source cells, exact calculation and exclusions. Hit rates are unknown. Budgets assume cached structured inputs and exclude retrieval and human review.

## Shared comparator counted as independent evidence

**Evidence synthesis.** Match treatment contrasts to randomized arms using registry identifiers, arm names, event counts, outcome windows and analysis populations. In a pairwise synthesis that explicitly assumes independent contrasts, trace each control arm to its contribution. Require the same participants to be counted in full more than once and reproduce the published independent weighting. Report the effect and precision after combining compatible treatment arms or using the documented covariance.

**Test.** Two active arms of 50 share one control arm of 60. Two independent comparisons claiming 220 unique participants conflict with the 160 randomized. Export both rows, arm IDs and denominators. Accept valid splits, distinct controls and covariance-aware models. Abstain if subgroups may be disjoint or the source does not identify the controls. Budget 25 ms.

## Noninferiority margin violates the stated preservation fraction

**Clinical trials.** Extract the protocol's explicit log-ratio rule, historical confidence bound, comparator direction, fraction preserved and final margin. For adverse outcomes with historical active versus placebo upper bound U below one, the stated rule permits a new versus active margin of at most U raised to the power −(1−f), where f is the preserved fraction. Propagate printed precision and flag only a disjoint, more permissive margin used to declare success.

**Test.** U = 0.64 and f = 0.50 imply a margin of 1.25. A reported margin of 1.50 admitting a trial upper bound of 1.36 changes the decision. Accept the reciprocal comparison after reorientation. Abstain on a different historical synthesis, absolute scales, amended rules or an unspecified confidence bound. Export protocol text, orientation and both decisions. Budget 8 ms.

## Exact randomization probability below its attainable minimum

**Cluster trials.** Reconstruct the allowed assignments from the published number of clusters, strata, allocation ratios and restrictions. Under an explicitly exhaustive, equally weighted randomization test including the observed assignment, every nonzero tail has probability at least one divided by the assignment count. An upper bound on the count gives a conservative lower bound on the probability. Compare the entire reported rounding or inequality interval with that bound.

**Test.** Six clinics randomized three per arm permit 20 assignments. A claimed exact one-sided p below 0.001 is impossible under this rule. Accept 0.05. Exclude mid-p, model-based tests, unequal assignment probabilities, participant randomization and Monte Carlo methods. Export strata, combinatorial count and the quoted test definition. Budget 5 ms.

## Paired crossover variance cannot support the claimed precision

**Crossover trials.** For a complete paired two-period analysis, recover the within-person difference SD from its unadjusted standard error and number of pairs. Require it to lie between the absolute difference and the sum of the two marginal SDs. For a declared paired t interval recover the standard error from its half-width and the stated degrees of freedom. Propagate rounding outward and export the implied correlation interval.

**Test.** For 100 matched pairs with SDs 8 and 3, the difference SE must fall between 0.5 and 1.1. An SE of 0.20 violates the bound. Accept 0.50 and retain the boundary case as a regression test. Abstain on unequal samples, period adjustment, mixed models, transformed outcomes, imputation or uncertain SD versus SE labels. Budget 7 ms.
