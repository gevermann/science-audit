# Seven proposed quantitative forensic checks

These checks produce reproducible identities or contradictions conditional on the paper's claims. None determines intent. Archive the source SHA-256, stable coordinates, original strings, methods and caption spans, software versions, exclusions considered, and all tested alternatives with each result. Require an explicit mapping from specimen or cohort to result. Ambiguous mappings stay out of the alert queue. Deduplicate at paper and underlying data block level.

## Basis and scope

I inspected the dashboard findings, review decisions and verification records, the playbook, and the scanner implementations. The following are design anchors, not seven retrospective detections.

- PMC13816937, findings 51–53. The 2,516 values comprise 200 each with seeds 2025 and 42 (the latter after 200 discarded draws), 100 with seed 7 and one capped value, and 2,016 with seed 20251021. For the last series a fitted tanh and two-stage rounding chain matches all values. The actual export procedure is unknown. Separate an exact replay from a claim about how it was produced.
- PMC8172219, findings 35 and 37. Three offsets over 11 times establish 33 displayed identities. The exposure finding motivates a separate finite-group test that needs no copied values.
- PMC13771035, findings 93–94. The 376 + 24 splice and the three shifted peaks illustrate why a single global lag misses important reuse.
- PMC6954236, findings 27–28. The recorded =F2 through =F9 links and 10×/15× factors concern a downgraded supplementary finding. Selective 4-SEM omissions in another finding changed significance. Trace dependencies and recompute the actual analysis separately.
- PMC13764880, findings 65–67. The pooled LDL-c and paired SD contradictions motivate conservative rounding and explicit denominator tests. The existing scanner already covers pooled variance, triangle and PSD tests.

**Planning estimates.** Rates below are speculative flagged papers per 10,000 eligible papers for each detector after guards. The selected audits cannot estimate prevalence, precision or recall. CPU is a proposed typical single-core budget per eligible paper on a warm cache, excluding extraction, shared index construction and human review. Scores are implementation priorities out of 100 based on proof strength, coverage, cost and available positive controls. Benchmark eligibility, adjudicated yield, abstentions, and p50/p95 CPU separately in a blinded pilot before scaling.

**Cache contract.** These are proposed logical fields. Each cache list names all accepted inputs, with alternate representations described below. Decode each source once by content hash and parser version. Keep original row order, exact decimal strings, units, precision, missingness, stable IDs, and source pointers. Use rational arithmetic for decimals and outward-rounded bounds for roots and transcendental functions. Closed half-last-place intervals include ties. Expand to cover any documented truncation. Preserve unknowns and abstain on unresolved precision.

- `claim_spans` holds linked captions, methods, populations, outcome roles, transformations, analysis settings, disclosure and exclusion text. `paper_seed_keys` holds the DOI suffix, panel identifiers, explicit byline-associated years, dates and timezone-qualified creation times, each with provenance.
- `xlsx_numeric_cols` holds exact source vectors, including CSV equivalents. `jats_table_grids` holds resolved headers, units and footnotes. `xlsx_formula_graph` holds expanded shared formulas, parsed references, constants, range membership, cached values and sheet visibility. Never execute attached macros.
- `signal_runs` holds sample grids, channels, series IDs, masks and peak boundaries derived from numeric vectors. `prism_fit_blocks` joins observed XY data, weights, inclusion masks, model settings and result exports by stable IDs. Source files lacking fit results need a linked parameter table.
- `pdf_vectors` holds axis transforms, text boxes, gate labels and paths. `gate_trees` joins gate IDs, parents, event totals, denominator roles and declared partitions from tables or vector panels. Raster-only OCR is insufficient.
- `rng_recipe_index` is a shared, versioned library of generator recipes, reference prefixes, sorted samples and count vectors keyed by engine, seed, sampler, call shape, offset and size. Memoize uncommon paper-specific keys under the same schema.

**Replay rules for Q3 and Q6.** Pin NumPy build, floating-point environment, sampler API and call sequence. Use Generator with Philox, SFC64, PCG64DXSM or PCG64, and legacy RandomState separately. Test 7, 42, 2025, 20251021, integer last 4/6/8 DOI suffix digits when available, numeric figure ordinal, a year explicitly attached to an author record, year × 100 + figure ordinal (1–99), YYYYMMDD dates, and UTC Unix seconds within ±2 seconds of a timezone-qualified source creation timestamp. Deduplicate and retain the first 32 in that order, recording truncation. No inferred personal dates. Offsets 0, 1, 10 and one block length mean discarded outputs of the same sampler, never raw bit-generator jumps. Use declared parameters first, else a fixed menu of uniform(−1,1), standard normal, Beta(2,5), Gamma(shape 2, scale 1), unit exponential, Student t(5), Poisson(10) and Binomial(20,0.5). Freeze sample sizes and order before replay. Record all trials and equivalent recipes. No chance probability from a selected match. Exclude disclosed simulation, resampling, imputation, privacy perturbation, illustrative chart jitter and software examples. A match requires an empirical claim about the actual deposited numbers.

## Q1. Finite-group exposure lower bound

Priority 97 | Domain quantitative | CPU 2 ms/paper | Expected 3–20 per 10,000 eligible papers
Cache: jats_table_grids, xlsx_numeric_cols, claim_spans

**Mechanism.** Bound mean area under a nonnegative time course by enumerating the integer number of subjects with the smaller value at each endpoint. This tightens the continuous RMS bound in finding 37 even when linear trapezoids are uncertain.

**Algorithm.** Use either table representation. Require a common complete group of n subjects, increasing common times and arithmetic mean exposure over at least the observed span. For endpoint j with mean lower bound m and SD upper bound s, let
`L_j(k) = max(0, k m − s sqrt(d k(n−k)/n))`,
where d is n−1 for sample SD and n for population SD. For SEM convert to SD using sqrt(n). For any k subjects, subtract k/n from their indicator vector and apply Cauchy–Schwarz to the centered observations. This proves their sum is at least L. At consecutive endpoints j and j+1, assign ties arbitrarily. Exactly k subjects take the left minimum and n−k take the right minimum. Compute
`B = sum_j Δt_j min_{k=0..n}(L_j(k)+L_{j+1}(n−k))/n`.
Every interpolation staying between each subject's endpoints has mean area at least B. Unobserved extra time contributes at least zero. Minimize B over supported interpretations. Require B strictly above the upper rounded reported AUC. Cost O(n × times), cap n at 2,000.

**Proof.** Save unit conversions, n, d, time pairs, all minimizing k, per-interval contributions and the final gap. Recomputing from finding 37's saved table strings with n=6, ±0.005, and d=6 gives R-WF CX-1 k = [2,2,2,3,1,1,1,1,5,2], B > 52.1788 versus AUC0–t ≤ 51.785 mg·h/L. The older bound was 51.7416. S-WF FZ gives B > 145.5135 versus ≤ 142.655. Both comparisons are conditional on the analysis assumptions.

**Guard.** Require documented SD, or include SEM if plausible. Suppress sparse designs, changed cohorts, baseline subtraction, model-derived or geometric means, unequal terminal times, missing visits and uncertain units. Test synthetic individual curves with arbitrary row permutations and both linear and log interpolation. None can fall below B.

## Q2. Independently displaced peak shapes

Priority 95 | Domain signal | CPU 5 ms/paper | Expected 2–12 per 10,000 eligible papers
Cache: xlsx_numeric_cols, signal_runs, claim_spans

**Mechanism.** Find complete peaks that retain their exact internal curvature under local baseline and gain changes while moving by mutually inconsistent offsets. This tests the signal itself, independently of noise correlation and rectangular block hashes.

**Algorithm.** Require two distinct acquisition claims on the same ordered grid. Segment by supplied peak masks or maximal positive runs bracketed by at least two baseline zeros on each side. Do not optimize boundaries. For each run y of length ≥7, form second differences D in sample index and divide all entries by the first nonzero D. Hash length and exact reduced rational ratios. Require ≥5 distinct nonzero differences per run. Match equal signatures in order, with unique correspondence in each series. Verify every point of each pair by solving `y'ᵢ = a yᵢ + b + c i` exactly for a>0 from a nondegenerate triple and checking all other rows. Require ≥3 disjoint matched peaks, ≥30 total points, ≥2 distinct lags, and no common positive affine map of source to target sample indices over all matched points. Restrict to ≥3 decimal-place source resolution. Cap at 500 peaks per series. Hash collisions never suffice.

**Proof.** Save both ranges, grid hash, ordered signatures, per-peak (a,b,c), lag and every residual. I checked the deposited PMC13771035 workbook with rational arithmetic. Fig. 6a B25:B31, B44:B58, B85:B93 match Fig. 6b D30:D36, D43:D57, D85:D93 with shifts +5, −1, 0 and 5, 13, 7 distinct curvature entries. All 31 values match directly, with a=1 and b=c=0.

**Guard.** Suppress shared references, library components, template-based fitting, disclosed peak alignment, repeated displays of one acquisition and known reprocessing. A single calibration shift fails the lag criterion. Change one interior amplitude in the three-peak fixture to test rejection. The certificate establishes reuse at export precision only.

## Q3. Seeded perturbations of linked measurements

Priority 93 | Domain PRNG | CPU 85 ms/paper | Expected 1–8 per 10,000 eligible papers
Cache: xlsx_numeric_cols, jats_table_grids, claim_spans, paper_seed_keys, rng_recipe_index

**Mechanism.** Replay a random innovation added to a real, independently supplied baseline. The published column can preserve genuine subject variation and have no resemblance to the rank order of the generator.

**Algorithm.** Join two vectors from either representation by immutable sample ID and independent labels. Require ≥64 complete ordered pairs, ≥32 distinct baseline values and a fixed observed baseline x with known precision. Try `yᵢ = clip(g(h(xᵢ)+b+a T(z)ᵢ), L,U)`, a>0. Pair identity, log, logit and standard-normal probit h with their inverse g. Use only domain-valid baselines. T is identity, cumulative sum, or trailing full-window mean of width 3 or 5 with explicitly aligned output. Draw n+w−1 innovations for n full windows. Fit on the first half only, using ≥24 unclipped points. Transform rounding intervals through h, then intersect the resulting linear strips for (a,b). Choose the feasible point minimizing |b| then the midpoint of the remaining scale interval, requiring a finite positive value. For discrete samplers ambiguity in scale must be recorded. Use only declared or physical clip points. Require one frozen candidate to reproduce every displayed value including clips under the specified rounding rule, ≥32 uncensored validation rows with ≥24 distinct innovations, and a validation perturbation range ≥100 rounding steps. No refitting, skips or row permutations. Limit to four explicitly linked pairs and 4,096 unique stream prefixes per paper, ordered by seed, offset, sampler, engine and pair. Prefixes are shared across transformations. Cache transformed prefixes. Reject inconsistent strips early.

**Proof.** Save the ID join, baseline, seed derivation, sampler state digest, transform, train/validation split, constants, full predicted and observed strings and clipping mask. Positive fixture uses xᵢ = 1+i²/200 for i=0..63, Philox(42) uniform(−1,1), a=0.1, b=0, rounded to six decimals. A changed validation digit must break that recipe. A prefix fit may miss a genuine rounded stream. Test exact-scale candidates from a predeclared grid {0.01, 0.05, 0.1, 1} with b=0 alongside the fitted candidate, freezing all before validation.

**Guard.** Require genuinely separate measurement claims. Suppress disclosed dequantization, simulated follow-ups, privacy changes, plotting jitter and uncertain joins. An algebraic difference alone never qualifies. Skip baselines available only as uncertain rounded proxies for latent inputs.

## Q4. Inverse-test formulas feeding reported measurements

Priority 91 | Domain spreadsheet | CPU 6 ms/paper | Expected 1–6 per 10,000 eligible papers
Cache: xlsx_formula_graph, xlsx_numeric_cols, jats_table_grids, claim_spans

**Mechanism.** Prove the direction of a workbook dependency from a literal target p through an inverse test to a reported dispersion and purported raw replicates. A suspicious p-value distribution or a formatting change is unnecessary.

**Algorithm.** Resolve shared formulas, named local ranges and absolute references into a directed acyclic graph. Start at literal p in (0,1) feeding T.INV.2T(p,n−1) or its legacy equivalent. For a two-sided one-sample test, recognize `s = abs(m−m₀) sqrt(n) / tcrit` by canonicalizing products and quotients. Require n≥4, m and m₀ independent of p, and a path from s to every claimed raw cell `rᵢ = m+s zᵢ`. Recognize fixed coefficients or z from centering a separate template and dividing by its sample SD. Check sum z=0 and sum z²=n−1 within certified arithmetic bounds. Verify m, s and the forward two-sided t probability from r against the cached and published summaries. Require two distinct measured groups using the construction. Change only the literal input to p/2 in a safe evaluator. Require dispersions and at least two raw cells per group to change beyond reporting precision and recomputed p to follow the new target. Limit to 100,000 graph edges and a whitelist of pure functions.

**Proof.** Save the dependency subgraph, original formulas, root addresses, template coefficients, linked table rows, cached-value agreement and both counterfactual computations. Fixture with n=10 and |m−m₀|=2 gives s≈2.780617 at p=.049 and s≈2.495419 at p=.032. For ten template entries use five each of ±sqrt(9/10). The template is a test input only.

**Guard.** Exclude power analyses, teaching sheets, reconstructions for meta-analysis, declared dummy values, confidence-limit conversions, unknown external references, stale caches and circular calculations. A p computed from raw data is ineligible. Without a published mapping to claimed observations there is no alert. The proof concerns construction of the deposited values, never motive.

## Q5. Integer feasibility of nested event gates

Priority 89 | Domain quantitative | CPU 4 ms/paper | Expected 2–15 per 10,000 eligible papers
Cache: gate_trees, pdf_vectors, jats_table_grids, claim_spans

**Mechanism.** Test whether displayed parent and descendant percentages can share a single assignment of integer event counts. Every percentage may be in range and sibling percentages may sum to 100%.

**Algorithm.** Use a vector panel or table with a single known root event count N. For each edge with parent count m>0 and printed percentage interval [l,u], intersect `[ceil(ml/100), floor(mu/100)]` with [0,m] and any printed exact child count. For a percent-of-total label substitute N in the percentage calculation only. Use exact rationals. Recursively mark each candidate count feasible if all descendants are feasible. For declared disjoint exhaustive children require the parent count in the sumset of feasible child counts, computed by bitset shifts and OR. For disjoint nonexhaustive children require a sum ≤m. With unknown overlap require only individual feasibility. Enforce positive denominators for reported child percentages. Memoize by node and count, stop at 50,000 states or 200,000 shifts and abstain on exhaustion. Test every plausible shared rounding or truncation convention and denominator assignment. Require the root infeasible throughout, replicated in two distinct samples.

**Proof.** Save the rooted tree, labels with positions, exact intervals, candidate count sets and a bottom-up trace showing the empty intersection for each interpretation. With known nearest rounding, N=1,000 and 33.3% fix a parent at 333. A child labeled 50.0% of parent needs 166.3335–166.6665 events, which contains no integer. The same contradiction holds for 335. A parent with 334 permits 167. These are arithmetic unit fixtures, not claims about a particular sample.

**Guard.** Exclude pooled percentages, weighted or smoothed frequencies, downsampled event displays, changing denominators, overlapping gates treated as partitions, ambiguous root counts and averaged replicates. Require directly parsed values and explicit gate ancestry. Unknown rounding can invalidate the example and must be tested.

## Q6. Seed replay across sorted samples and histograms

Priority 86 | Domain PRNG | CPU 120 ms/paper | Expected 0.5–5 per 10,000 eligible papers
Cache: xlsx_numeric_cols, jats_table_grids, claim_spans, paper_seed_keys, rng_recipe_index

**Mechanism.** Recover a generator from an order-free distribution and predict a second separately labeled distribution from the immediately following generator state. Sorting destroys the original Lehmer code. Binning can remove all individual draws.

**Algorithm.** Use ordered panel pairs from either representation, each with known sample size 128–2,048. Accept sorted source vectors or integer histograms with fixed edges, complete tails and total n. Predeclare one sampler per panel from the shared menu, using the same sampler unless the source specifies two different outcome families or an explicitly labeled proportion → count pair using Beta(2,5) → Poisson(10). Generate the first block, save the full post-call state including buffered values, then transform and sort or count. Use raw, exp, logistic, normal CDF or z-scoring with ddof 0 or 1, optionally followed by a source-specified affine scale and fixed clipping or Winsorization at 1/99 or 5/95 percentiles using linear quantiles. Require physical or prespecified bounds. Fix bin membership to the documented convention, including the last edge. Compare sorted rounded strings elementwise or counts binwise. Hash only for lookup. Require ≥64 distinct sorted values or ≥16 occupied bins with ≥10 distinct nonzero counts and no bin over 25%. Require a unique first-panel generator state and recipe after merging equivalent aliases. Determine the second sampler and transform from panel labels and declared settings alone before opening either numeric block. Default to the first transform for matching roles and identity for a change to counts. Freeze the selected state before reading panel two values. Generate the complete next block without any skips or reseeding, applying the predeclared second recipe. Demand every value or bin match and the same diversity floor. Cap at 2,048 stream prefixes and 12,000 recipe comparisons per paper. Skip any unsearched tail and report coverage. No fitting to histogram edges or second-panel values. Iterate in shared seed order, then offset, sampler and engine, trying identity before other transformations and unclipped before clipped.

**Proof.** Save both panel definitions and sizes, generator build, initial and bridge state digests, all candidate counts, full sorted strings or bin counts, underflow/overflow and zero-difference vectors. Fixture uses 256 sorted Beta(2,5) variates then 256 Poisson(10) counts from one Philox(42) Generator with half-integer edges 0.5 through 19.5 and infinite tails. Moving one event between bins preserves n but breaks replay.

**Guard.** Require two independent empirical claims. Reject cumulative percentages, unknown tail censoring, density estimates, re-binning of the same sample, declared simulations and standard reference distributions. A single sorted match is a search key only. A histogram match proves aggregate agreement, with no recovery of individual identities or row order.

## Q7. Curve-fit residuals that identify an omitted observation

Priority 84 | Domain signal | CPU 8 ms/paper | Expected 2–10 per 10,000 eligible papers
Cache: prism_fit_blocks, xlsx_numeric_cols, jats_table_grids, claim_spans

**Mechanism.** Test the normal equations for a reported least-squares line and identify a unique missing observation whose removal recovers the reported fit. Repeat across independent fits. This tests the estimator even when the residuals look random.

**Algorithm.** Join Prism XY data or equivalent source columns to a linked results export or table. Require an explicitly unconstrained linear least-squares fit with intercept, ≥8 included observations, fixed x and positive known weights w, identity scale, and a declared all-point analysis. Let `rᵢ=yᵢ−a−b xᵢ` for the printed intercept and slope. Compute interval enclosures of `S₀=sum wᵢ rᵢ` and `S₁=sum wᵢ xᵢ rᵢ`, with outward rounding for x, y, parameters and any stated numerical tolerance. If both contain zero, abstain. Otherwise enumerate each single deletion by subtracting its contributions from the five sufficient statistics Σw, Σwx, Σwy, Σwx², Σwxy. Require a positive design determinant. For exactly one deletion the refitted a,b must fall within the printed intervals and any reported residual sum of squares must also agree. Use source values as a constructive witness and interval bounds to rule out every rival deletion. If another deletion cannot be excluded, abstain. Require replication in two distinct fit blocks. Work is linear in points per fit, capped at 10,000 points.

**Proof.** Save inclusion mask, parameter intervals, residual table, excluded-zero score interval, per-deletion refit bounds and unique row ID. For x=0..7 and y=[2,1,6,7,10,9,14,22], a=1, b=2 and unit weights, the scores are 7 and 49. Omitting x=7 restores both to zero. Reporting the actual full-data fit is the negative control. A constructive deletion explains compatibility, not the history of the analysis.

**Guard.** Exclude robust or constrained fits, hidden transforms, unreported weights, rounded charts without data, regression on group means, missing values, intentional holdouts and documented outlier removal. If only the full-data contradiction is supported, do not assert an omitted observation.

## Validation and triage

Q1 and Q2 have numerical cross-checks against project evidence. The remaining examples are synthetic fixtures. No production detector has been implemented or benchmarked here. Test each with a valid negative control, a planted positive, a near miss, and inputs with ambiguous methods that must abstain. For Q3 and Q6, split fixture seeds by family and retain the full search count, including failed transforms and positions. For all detectors, compare alerts against original data and independent review before drawing conclusions. Measure precision separately for arithmetic or replay correctness and for whether the paper actually makes the conflicting claim.
