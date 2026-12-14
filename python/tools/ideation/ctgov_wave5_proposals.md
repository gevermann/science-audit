# Four biomedical consistency checks

These rules produce review candidates only. Require an exact join between identifiers, source data, methods and printed claim. Save file hashes, cell addresses or DICOM tags, quotation, units, interval arithmetic and exclusion decisions. Treat rounded values as intervals of half a printed unit and expand for documented measurement tolerances. Abstain on ambiguous rounding, joins or transformations. A mismatch cannot establish its cause. Yield and runtime remain unmeasured.

## Allele counts contradict the reported pharmacogenomic carrier burden

**Domain** Pharmacogenomics

**Inputs** Variant build and alleles | Diploid genotype counts per stratum | Called denominator and reported carrier fraction

**Rule** For one directly typed biallelic autosomal locus in one treatment stratum, enumerate integer genotype counts AA, AB, BB consistent with the source table. Require called N = AA + AB + BB, B allele frequency = (AB + 2BB)/(2N) and B carrier fraction = (AB + BB)/N simultaneously. Flag if no assignment survives all reported intervals. A wrong carrier fraction can change a drug safety subgroup. No assumption of Hardy–Weinberg equilibrium is needed.

**Abstain** Exclude imputed dosages, uncertain strand or allele coding, weights, copy number variants, mixed ancestry strata with unmatched denominators and unreported missing calls.

**Test** For AA = 70, AB = 20, BB = 10, accept 20% B frequency and 30% carriers. Reject 20% carriers. Accept consistent allele reversal with relabeled counts.

## Immunoblot lane normalization cannot reproduce a treatment contrast

**Domain** Preclinical signaling

**Inputs** Lane map and blot identifier | Background-corrected integrated densities | Exact reference lanes and normalization formula

**Rule** For a stated mean of per-lane ratios, compute each positive target density divided by its matched loading control. Divide the mean treated ratio by the mean control ratio, propagating rounding through each division and mean. Flag a reported fold outside the interval. A discrepant pathway response can affect target selection. Use instrument exports, never inferred pixel darkness.

**Abstain** Exclude saturation, nonpositive denominators, different exposures without calibration, unidentified lane exclusions, unstated pooling, ratio of means and mismatched replicate levels.

**Test** Treated target/control pairs (8,2), (6,3) and reference pairs (4,2), (2,2) give a twofold contrast. Accept 2.00 and reject 3.00. Exclude a zero loading control.

## Adjusted single-cell marker significance violates the declared BH family

**Domain** Single-cell transcriptomics

**Inputs** Full gene test universe | Unadjusted p-values | Adjusted p-values and exact contrast family

**Rule** For explicitly unweighted Benjamini–Hochberg correction of m tests in one cell type and contrast, sort raw p-values and take the reverse cumulative minimum of min(1, m p(i)/i). Map back to gene IDs. Evaluate the procedure separately at the lower and upper input vectors, re-sorting each time. Coordinatewise monotonicity bounds each adjusted value even when ranks overlap. Flag only a disjoint printed adjusted interval. An unsupported marker can change cell-target prioritization.

**Abstain** Exclude truncated lists, undisclosed filtering, pooled contrasts, duplicated gene identifiers, independent weighting, Bonferroni, Storey q-values or a different number of tests.

**Test** Exact raw p-values 0.001, 0.020, 0.021, 0.8 give adjusted values 0.004, 0.028, 0.028, 0.8. Reject 0.010 for gene two. Permuting rows preserves all decisions.

## PET uptake conflicts with administered activity and decay correction

**Domain** Quantitative oncology imaging

**Inputs** PET series and voxel identifier | Calibrated activity concentration and decay reference | Patient weight, net activity, injection time and isotope half-life

**Rule** For a static PET image in Bq/mL decay-corrected to acquisition start and an explicitly identified peak voxel, reconstruct body-weight SUVmax as calibrated voxel activity times body mass in grams divided by net injected Bq decayed to the same instant. Apply the documented rescale transform once. Propagate time, dose, weight and calibration intervals. Flag a disjoint SUVmax claim for that exact voxel and series. Response classification can depend on this normalization.

**Abstain** Exclude lean-body-mass or surface-area normalization, unknown residual dose, ambiguous clocks, already normalized pixels, smoothed reconstructions, dynamic scans or uncertainty about series and voxel correspondence.

**Test** With 70,000 g, 350 MBq injected, exactly one half-life elapsed and 10,000 Bq/mL, accept SUVmax 4 and reject 2. With zero elapsed time accept 2. Exclude a series in SUV units.
