# Five checks for contradictions in clinical evidence

Prioritize papers whose headline treatment benefit, survival advantage, functional improvement or patient selection claim depends on the disputed result. Each check asks whether the paper's own explicit statements can all be true. A discrepancy may reflect a typo, amendment, linkage error or incomplete disclosure. None establishes intent or patient harm.

**Decision rule.** Zero false positives is the design target. Performance is unmeasured. Return `abstain` for incomplete inputs, `compatible` when any admissible interpretation works, and `review` only with a reproducible contradiction. Require two independent reviewers to verify source transcription, assumptions and clinical relevance before counting a confirmed discrepancy. Never promote a candidate automatically. Keep every eligibility decision, including abstentions.

**Evidence contract.** Store document SHA-256, version, DOI or registry ID, exact source spans or worksheet addresses, table headers, footnotes and population definitions. Cache additions below are proposed inputs. Preserve decimal tokens separately from float64 workbook vectors. Use exact rationals, closed intervals of half the last printed unit for rounded numbers, and broader intervals for documented truncation. Unknown precision, units, identity or version history requires abstention. Never use OCR alone. Redact individual identifiers in review exports.

**Validation.** Preregister each eligibility rule and freeze it before the holdout. Split by trial, lab and underlying cohort. Pair every injected violation with a valid near miss. Check every flag and a random sample of compatible and abstained papers, record the eligible denominator, and report false positives separately from precision. A single confirmed false alarm blocks promotion pending revision and a fresh holdout. Zero observed errors on a finite test set cannot guarantee a zero population rate. Compute budgets below are untested estimates per eligible paper on one core with normalized inputs cached. Hit rates are unknown.

## H1. Confirmatory benefit after a failed testing gate

**Claim.** A randomized trial reports a multiplicity-controlled benefit on a later endpoint even though its own binding fixed-sequence plan stopped at an earlier test. Prioritize functional outcomes in Alzheimer's trials and survival claims in oncology.

**Inputs.** Own-study NCT link, dated statistical analysis plan and amendments, analysis cutoff, ordered hypothesis IDs, exact local alpha, sidedness, arm contrast, population, visit, final p-value tokens and the confirmatory sentence. Require the paper to identify the applicable plan and the same family at the same analysis.

**Test.** Parse an explicit serial rule requiring rejection at each previous step. Match hypotheses on the full key above. For every admissible plan, find a predecessor whose smallest plausible unadjusted p-value exceeds its applicable alpha. Report only if every path to the claimed confirmatory hypothesis is blocked. Do not infer a gate from endpoint order in a table. This check can fire with unchanged registry endpoints.

**Certificate.** Quote the plan clause and page, amendment chronology, chain, blocked step, p interval, alpha and the downstream claim. For a fixed 0.025 threshold, a predecessor printed as 0.031 has lower bound 0.0305. A later p of 0.004 cannot reopen that chain.

**Abstain and controls.** Suppress nominal or descriptive claims, alternative branches, alpha recycling, interim spending, changed families, unclear one-sided conversions and unresolved amendments. Test a valid pre-analysis reordering and a rounded 0.025 as negatives. Inject an explicit downstream confirmatory claim after a failed gate as the positive. Linear scan of the chain, budget 3 ms.

## H2. Oncology survival gain outside the area allowed by milestones

**Claim.** A reported restricted mean survival time (RMST) difference cannot fit the same two arms' published survival milestones, even allowing arbitrary event timing between milestones. No PDF trace or risk table is required.

**Inputs.** Arm-specific survival probabilities, common time origin, milestone times, restriction horizon T, endpoint definition, analysis cutoff, population and signed RMST difference. Require the authors to define RMST as the area under those same nonincreasing survival estimates over [0,T]. Use point estimates with printing uncertainty. Confidence limits represent another quantity.

**Test.** Sort times from 0 to T, inserting [0,1] for an unreported terminal survival. Clip each survival interval [lᵢ,uᵢ] to [0,1]. Tighten lower bounds by suffix maxima and upper bounds by prefix minima. Abstain if any interval becomes empty and send the underlying inconsistent milestones for separate review. Over each interval of length Δᵢ, area lies between Δᵢ lᵢ₊₁ and Δᵢ uᵢ. Sum to [L,U] per arm. For treatment minus control require the printed difference interval to be disjoint from [Lₜ−U꜀, Uₜ−L꜀] for all admissible units and orientations.

**Certificate.** Export the interval sums and closest possible gap. At 0, 6 and 12 months, exact treatment survival of 1, 0.8, 0.6 implies area [8.4,10.8] months. Control 1, 0.7, 0.5 gives [7.2,10.2]. A claimed gain of 4.0 months to one decimal exceeds the upper bound of 3.6 by at least 0.35 months.

**Abstain and controls.** Exclude adjusted differences paired with crude curves, modeled extrapolation, mismatched data cuts, conditional survival, incompatible time origins and uncertain arm mappings. Generate monotone step functions with drops immediately before and after milestones and check containment. Test equality at the bound and swap arm order. Inject a gain above the bound. Sorting costs O(m log m) for m milestones, budget 4 ms.

## H3. Dementia scale change inconsistent with every component

**Claim.** An Alzheimer's treatment effect on a prespecified additive functional or cognitive score cannot be reconciled with the reported domain changes for those same participants.

**Inputs.** Paper-defined scoring key, fixed signed weights, complete domain list, direction of improvement, arm and visit keys, linked analysis sets and printed arithmetic mean changes. Require explicit common complete cases or identical subject rosters within each arm. Equal sample sizes alone do not establish membership.

**Test.** For each arm let the stated score be b + Σ wⱼ xⱼ. The constant cancels in change. Bound the mean change by summing the weighted intervals of the domain mean changes, reversing endpoints for negative weights. If only baseline and final means exist for the same complete cases, subtract their intervals first. Subtract control from treatment with outward bounds, enumerate supported sign conventions and intersect with the published raw contrast. Flag only a strict gap under all supported interpretations. Correlations between domains cannot change this identity.

**Certificate.** Save the scoring equation, roster evidence, signed domain intervals, arm sums and contrast. For three unit-weight domains printed to one decimal, treatment changes −1.0, −0.5, 0.0 and control 0.0, 0.0, 0.0 permit [−1.8,−1.2]. A reported raw difference of −2.1 ± 0.05 in printing precision is disjoint.

**Abstain and controls.** Exclude global staging categories, nonlinear conversions, prorating, unequal missingness, imputation without common completed records, least-squares means and adjusted contrasts. Use valid synthetic complete-case scores with reversed domains and rounding ties. Change one aggregate beyond the rounding envelope as the positive. Linear in domain count, budget 2 ms.

## H4. Terminal animal cohorts exceed the available animals

**Claim.** A neurodegeneration or tumor model reports treatment efficacy in more distinct animals than could have belonged to its declared closed cohort after accounting for mutually exclusive terminal collections.

**Inputs.** Cohort roster or explicit upper bound per arm, species, treatment, enrollment window, documented additions, terminal collection days, legends defining n as animals, and explicit statements connecting panels to that cohort. Require a common origin and a single terminal event per animal.

**Test.** Group panels that may share an animal at the same terminal collection. Take the maximum animal count within a group, never the sum of tissues, images, markers or fields. Sum demands only across provably mutually exclusive collections. With multiple possible source cohorts, connect a source node to each cohort with capacity equal to its maximum available animals, then connect each cohort to every compatible collection with unrestricted capacity. Connect collections to the sink with their minimum demands. Permit every plausible assignment. Only a maximum flow below total demand proves a deficit. Do not deduct deaths unless explicitly outside every counted collection. Abstain if a source could be unbounded.

**Certificate.** Show the cohort quotes, diagram of allowed assignments, minimum cut and deficit. Twelve treated animals, terminal day 7 panels of six and five, and a terminal day 28 panel of eight require at least 6 + 8 = 14 distinct animals. The deficit is two even with maximal tissue sharing.

**Abstain and controls.** Exclude serial live imaging, overlapping collection windows, unlinked experiments, replacement cohorts of unknown size, pooled specimens and ambiguous replicates. Add two documented replacements or make day 7 nonterminal as negative controls. Restore both terminal days with only twelve animals as the positive. Solve one small integer flow per arm, budget 8 ms.

## H5. Shared donors in independent stem-cell validation

**Claim.** A paper claims validation on entirely unseen patient donors for an iPSC-derived drug-response or disease classifier, while its own provenance tables place a donor in both development and final evaluation.

**Inputs.** Exact quoted donor-independence claim, frozen model or fold ID, actual training, tuning and held-out membership, study-scoped identifiers, and an explicit sample → clone → line → donor crosswalk. Require source records linking the evaluated predictions to the stated model. Cache only pseudonymous donor keys scoped to the data release.

**Test.** For a single fitted model, join training and tuning observations to donor IDs using only documented identities. Resolve held-out predictions through the same crosswalk. Intersect the development and held-out donor sets. Retain only witnesses with an unambiguous path on each side and explicit inclusion in both sets. For cross-validation compare within each fit, never across fits. A repeated clone name or a text similarity match is insufficient. Count distinct affected test donors and predictions without inferring an accuracy bias.

**Certificate.** Save both source paths, model and partition keys, a redacted overlap table and the independence claim. If line L4 clone A enters training and line L9 clone B enters evaluation, and both are explicitly assigned to donor D7 in the same namespace, the unseen-donor claim fails even when the cell lines differ.

**Abstain and controls.** Exclude unrelated ID namespaces, shared reference lines used only for calibration, pooled donors, withheld crosswalks, ambiguous aliases, pretraining outside the claim and claims limited to unseen cells or clones. Reuse a donor across different folds as a negative control. Inject a sibling clone into the same fit's held-out set as the positive. Hash joins are linear in membership rows, budget 12 ms.
