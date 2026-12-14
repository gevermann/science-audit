# Wave 15 detector proposals

These are testable proposals. No incidence or error rate has been measured. Require a published source pointer, exact sample identifiers and independent review before escalating any discrepancy.

## Absolute lymphocyte counts from counting beads

Reconstruct absolute cells per microliter from cell and bead event counts, certified beads per tube, specimen volume and dilution. Propagate displayed rounding and lot-specific bead uncertainty with rational bounds. Compare the resulting interval with the reported concentration for the same aliquot. Require two independently labeled tubes with disjoint intervals. Exclude volumetric counts, bead aggregates, unknown dilution, incomplete acquisition across gates and unmatched sample identifiers. Validate with unit changes and serial dilutions.

## Cytometry compensation matrix and channel identity

Join the FCS channel names, recorded spillover matrix and single-stain control files for the same acquisition. Estimate the slope in each secondary channel after subtracting the matched negative population on the linear scale. Compare robust uncertainty intervals against recorded spillover coefficients after accounting for channel order, transpose and inverse conventions. Review only repeated disagreements across matched controls. Exclude spectral unmixing, saturation, changed voltages, transformed-only data and already compensated channels.

## Reported median intensity versus archived event ranks

Replay a published gate on an uncompensated or compensated FCS file using the declared processing order. Bound the sample median by adjacent event ranks, including even sample sizes, rounding and digitization. Compare the implied interval with the exported median intensity for that gate. Require explicit median semantics, sample identity and transform metadata. Abstain on geometric means, pooled samples, unrecorded manual gates, uncertain normalization and downsampled exports. Test arithmetic and geometric means as negative controls.

## Acquisition time consistency across event streams

Compare FCS acquisition start and end times with the observed time-channel span multiplied by the declared time step. Resolve midnight rollover, allowed counter wrap, precision and instrument clock offsets. A lower bound on observed event duration exceeding the maximum wall-clock interval in multiple independent files merits review. Exclude concatenated runs, derived subsets, rewritten timestamps and unknown time units. Validate with paused acquisitions, rollover and deliberate unit changes.
