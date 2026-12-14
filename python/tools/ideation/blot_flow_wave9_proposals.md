# Wave 9 biomedical consistency tests

These are proposed checks, with unmeasured yield and runtime. Require a study-defined rule, identifiers tying all inputs to the same observation, and traceable source locations. Propagate half-unit rounding intervals for displayed measurements. Treat discrepancies as requests for source review.

## Outbreak linkage contradicted by common-site SNP distances

**Domain** Hospital infection control

**Inputs** Isolate IDs | Common callable-site mask ID | SNP distance matrix | Linked outbreak cluster | Transmission cutoff

**Rule** For unweighted mismatch counts on a single shared alignment, every isolate triple must satisfy all three triangle inequalities. For each pair declared linked, use each third isolate as a witness to lower-bound their separation by the absolute difference of its two distances. Prioritize links that cannot meet the study's direct-link cutoff. A matrix scan needs no read realignment. Emit the triple, distances, mask and claimed link.

**Control** With AC = 3 and BC = 18, AB cannot be 4 and must exceed a cutoff of 5. AB = 15 is feasible. Exclude pairwise deletion, changing masks, phylogenetic branch lengths, ambiguous base matching, and single-linkage membership interpreted as direct transmission.

## Radiosurgery conformity exceeds the attainable target overlap

**Domain** Radiation oncology

**Inputs** Plan and lesion IDs | Target volume | Prescription isodose volume | Covered target volume or coverage | Published Paddick index

**Rule** Under the stated Paddick definition, constrain overlap O to the reported coverage interval times target volume T and to [0, min(T, P)] for prescription volume P. Enclose O²/(T P) using positive interval bounds and cap it at one. Flag disjoint reported intervals, especially if an acceptance criterion changes. A single pass over plan tables suffices.

**Control** For T = 10 cc, P = 20 cc and 90% coverage the nominal index is 0.405. A reported 0.90 fails even with whole-unit rounding. Abstain for reciprocal or RTOG conventions, pooled targets, mismatched prescription levels, and ratios of cohort means.

## Molecular relapse call conflicts with independent mutant families

**Domain** Circulating tumor DNA

**Inputs** Patient and draw IDs | Locus and variant | Unique molecule family IDs | Duplex support and quality | Positivity rule | Reported relapse visit

**Rule** Replay a protocol requiring a minimum number of distinct qualifying mutant families at each of a minimum number of tracked variants. Collapse duplicate exports and both strands of one duplex. Compute lower and upper counts from certain and unresolved support, then bracket the earliest possible qualifying visit under the stated confirmation rule. Flag a relapse dated before any feasible positive visit. Grouping consensus exports avoids reprocessing raw reads.

**Control** If two variants each need two independent duplexes, family sets {a, b} and {c, c} support only one variant. Replacing the second c with d permits positivity. Require complete exports and fixed assay criteria. Exclude probabilistic classifiers, changing panels and unresolved family namespaces.

## Automated insulin delivery exceeds the programmed rate envelope

**Domain** Diabetes device trials

**Inputs** Device ID | Synchronized delivery log | Automated basal mode intervals | Active rate ceilings | Suspension intervals | Reported automated basal units

**Rule** Split the observation window at every mode, suspension and ceiling change. Integrate the documented hard upper rate during active automated basal intervals and zero during confirmed suspension. Include timestamp uncertainty and the device's declared pulse quantization allowance. Flag totals whose lower bound exceeds the most permissive delivery bound. Prioritize discrepancies in arms reporting severe hypoglycemia. Sorted event logs require one pass.

**Control** A two-hour window at at most 2 units per hour with 30 minutes suspended permits 3 units before timing and pulse allowances. A total of 5 fails for a 0.05-unit allowance. Exclude manual or correction boluses, uncapped overrides, overlapping devices, missing events and soft targets.
