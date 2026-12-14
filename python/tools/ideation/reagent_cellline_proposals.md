# Four publication integrity checks

These proposals detect contradictions in published records. A flag warrants checking transcription, versions and clinical interpretation before drawing conclusions. None establishes intent. Estimated costs assume cached normalized inputs. Yield and accuracy remain unmeasured.

## Incompatible scale bars at a declared common scale

Check whether every scale bar in a group explicitly printed at the same physical scale admits a common number of micrometers per page unit. Read endpoints from the final PDF vectors, convert all lengths into a common unit, allow line caps and rounding, and intersect the resulting intervals. A gap is a reproducible conflict.

**Inputs** — Final PDF hash, panel bounding boxes, vector paths and transforms, printed labels, common-scale legend.

**Review** — Preserve the legend and two disjoint intervals. Exclude uncertain assignments, insets and claims limited to objective magnification. Test equal displayed lengths labeled 10 and 20 μm as a conflict and a twice-longer second bar as a negative. Budget 8 ms.

## Reader agreement incompatible with the published margins

Check whether two independent pathology readers could have achieved the stated unweighted Cohen’s kappa on the same binary calls. For total N and positive counts a and b, enumerate the integer overlap from max(0, a+b−N) through min(a,b). For each overlap t compute observed agreement (N−a−b+2t)/N and expected agreement [ab+(N−a)(N−b)]/N². Compare each admissible kappa with the rounded report.

**Inputs** — Reader identities within the study, pre-adjudication counts, common case roster, binary rubric, kappa definition and printed precision.

**Review** — Preserve the margin table and closest attainable values. Abstain on undefined kappa, missing calls, weights, pooled readers or adjudicated labels. With ten cases and five positives per reader, 0.60 is attainable and 0.80 is impossible at two decimal places. Budget 2 ms.

## Clinical observations dated after documented death

Test whether an explicitly live examination in a longitudinal dementia cohort occurs after the same participant's latest possible death date. Resolve dates as intervals at their published precision and require that the earliest possible visit is strictly later than the upper death bound.

**Inputs** — Study-local participant key, linked mortality record, visit type, acquisition dates, uncertainty and common date-shifting policy.

**Review** — Export only redacted source locations and the minimum gap. Exclude informant visits, chart entry dates, retrospective ratings, postmortem assessments and independently shifted clocks. Test an in-person visit a full month after death, then replace the visit with a proxy interview or widen both dates to the same year. Budget 1 ms.

## Prospective model lock contradicted by version history

Check a claim that an exact prediction model was frozen before external evaluation. Join the immutable digest cited in the paper to an append-only record explicitly documenting its creation and the previous digest. Require a recorded change to decision rules after the first evaluation and an explicit claim that the later version generated the original predictions.

**Inputs** — Model digest, signed creation and change records, dated prediction receipts, evaluation cohort key and exact prospective claim.

**Review** — Preserve both version records and timestamps with clock uncertainty. A late upload alone is insufficient. Exclude metadata-only changes, retrospective reruns, untrusted clocks and ambiguous version mappings. Test a threshold first defined in July against predictions explicitly ascribed to that version in May. A July upload of an unchanged April digest must pass. Budget 5 ms.

For each check, separate holdout sets by source study, retain all abstentions, and have independent readers examine every flagged case plus sampled negatives. Report precision, eligible denominator and disagreements separately.
