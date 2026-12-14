# Biomedical image detector proposals, wave 18

All three proposals need an independent validation set. None estimates the frequency or cause of discrepancies.

## Fluorescence merge provenance by residual channels

Fit the declared display mixing matrix from single-channel images to the composite on a training mask. On held-out nuclei, test whether a residual channel instead matches a different treatment field. Require agreement on rare spatial landmarks and a large gap over shuffled field controls. Exclude saturation, sequential staining, nonlinear lookup tables and disclosed composites. Validate with known acquisition stacks and synthetic channel swaps.

## Colony well identity from peripheral debris

Register the rim of each culture well in polar coordinates. Compare irregular peripheral debris and colony centroids in disjoint sectors after subtracting plate-wide lighting. Require a joint match across incompatible well identifiers and verify plate maps and acquisition timestamps. Exclude time series, repeated readouts and common lens dust using independent plates from the same imager. Validate with known repeat scans and blind well swaps.

## Serial section order from branching landmarks

For ordered histology sections with recorded spacing, trace bifurcations of vessels and ducts across slides. Test whether a different ordering restores continuity across multiple independent branches and stain types. Require confirmation against block and slide identifiers. Exclude missing sections, folds, orientation changes and documented re-cuts. Benchmark on annotated volumes with seeded permutations and naturally irregular spacing.
