# Survival follow-up proposals for wave 14

These are untested review screens. Preserve printed precision, version, arm, cutoff, time origin, units, source hashes and coordinates. Validate with independent event histories and held-out negative controls before measuring yield.

## Greenwood uncertainty exceeds the risk-set envelope

For an ordinary unweighted Kaplan–Meier curve, require a stated Greenwood standard error, positive survival and a closed cohort. At an aligned risk tick with initial size N and remaining risk r > 0, the cumulative Greenwood sum G satisfies 0 ≤ G ≤ 1/r − 1/N. A death block d at risk n contributes 1/(n−d) − 1/n. Censoring consumes part of the same telescoping budget without contributing to G. Check the interval for (SE/S)² against this upper bound, including uncertainty about deaths exactly on the tick. Abstain on transformed confidence intervals, effective sample sizes, weighting or a tail with r = 0. Plant impossible standard errors and test all-event equality, ties and censoring.

## Within-trial quality-adjusted survival exceeds time alive

For a common horizon, patient set and censoring correction, quality-adjusted life years cannot exceed restricted years alive if every living utility is at most one and death is assigned zero. Negative utilities are allowed. If the minimum utility is negative, it gives the corresponding lower bound after multiplication by restricted time alive. Match realized trial observations, discount schedules and day-count conventions. Exclude lifetime models, caregiver utilities, net benefit, different missing-data estimators and baseline-adjusted means. Test by integrating individual utility histories with death and injecting an excess beyond every rounding interval.

## Restricted survival variance incompatible with the reported mean and milestones

For X = min(T, τ), E[X²] = ∫₀^τ 2t S(t) dt. Bound this moment using monotone landmark envelopes with interval weights b² − a². Intersect with μ² + σ² and the universal constraint σ² ≤ μ(τ−μ). Require the actual restricted-time distribution, with the same horizon and estimator as the mean. Convert sample variance using the known N if necessary. Exclude sampling SEs of RMST, model-based contrasts, unrestricted survival SDs and differently weighted populations. Validate with point masses, mixtures at 0 and τ, simulated censoring and swapped SE/SD labels.
