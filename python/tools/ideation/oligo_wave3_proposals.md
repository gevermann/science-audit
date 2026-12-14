# Four biomedical publication checks

Each check produces a reproducible contradiction for review. A transcription error, a different analysis population or a corrected release can explain a flag. None establishes intent. Yield and false-positive rates remain unmeasured. Validate each on held-out studies with independently reviewed positive and negative examples.

## Diagnostic AUC outside the bounds of a published threshold

For a single empirical ROC curve, sensitivity s and specificity c at any deterministic cutoff force the full AUC into [s × c, 1 − (1 − s) × (1 − c)]. Every true positive outranks every true negative, and every false negative ranks below every false positive. Expand each reported number to its rounding interval and flag only disjoint ranges. This can expose incompatible headline accuracy claims in early cancer detection studies.

Inputs include cohort identity, positive class, score direction, cutoff, sensitivity, specificity, AUC and precision.

Review the threshold table and ROC legend side by side. Exclude smoothed curves, partial AUCs, different validation splits and fold averages. With exact sensitivity and specificity both 0.90, an AUC of 0.75 fails and 0.95 passes.

## Lesion volume incompatible with the deposited binary mask

For a paper claiming an unmodified lesion mask as the source of a reported MRI volume, count foreground voxels and multiply by the absolute determinant of the spatial affine. Convert units and compare with the rounded per-scan volume. Flag only a contradiction that survives the stated measurement precision. This checks quantitative tumor burden and longitudinal atrophy claims against deposited data.

Inputs include scan and visit identifiers, file digest, mask label, spatial units, affine, processing declaration and per-scan volume.

Review the source hash, label count and unit conversion. Exclude interpolated probability maps, resampling, conflicting transforms and intracranial normalization. At 2 cubic millimeters per voxel, 5,000 selected voxels imply 10 mL. A report of 20 mL fails and 10 mL passes.

## Correlation matrix impossible for a common patient cohort

A Pearson correlation matrix from one complete case set must be positive semidefinite. Compute a unit eigenvector v for the smallest eigenvalue of the printed matrix R. With E containing the maximum rounding error per entry, flag only when vᵀRv + |v|ᵀE|v| is strictly below zero after numerical tolerance. The same vector then proves impossibility for every admissible rounded matrix. This can test multibiomarker validation tables without participant records.

Inputs include variable order, coefficient type, reported precision, complete-case declaration, cohort identifier and square matrix.

Review the witness vector and certified upper bound. Exclude pairwise deletion, independently adjusted models and pooled correlations. Off-diagonal values 0.90, 0.90 and −0.90 fail at two decimals. Three values of 0.90 pass.

## Trial drug accountability exceeds documented dispensing

Reconcile complete blinded pharmacy ledgers with a trial's claimed tablet consumption. For each site, arm and closed accounting period, calculate the greatest possible consumption from opening participant holdings plus dispensing minus documented intact returns, losses and closing holdings. Flag a reported minimum above this bound. This tests exposure and adherence claims that support efficacy analyses.

Inputs include anonymized ledger keys, period boundaries, tablet strength, opening and closing balances, dispensing, returns, losses and the consumption definition.

Review only aggregate totals and source locations. Exclude undocumented transfers, replacement packs, uncertain carryover and adherence defined by visits. With zero carryover, 1,000 dispensed and 120 returned intact, 920 consumed fails and 880 passes.
