# Clinical consistency proposals for wave 17

These screens would produce review candidates. Each needs a matching XML or supplement record, published PDF coordinates, SHA-256 hashes, and independent adjudication of the cohort and endpoint definition. A printing or transcription difference can explain a disagreement.

## Glucose monitor wear time versus eligible day counts

For a reported **number of days** meeting a minimum continuous glucose monitoring wear threshold, bound how much recording time those days require. For D full days of duration L, compliant count k and threshold t minutes per day, observed wear W must meet k t ≤ W ≤ k L + (D − k) t. Apply exact sample cadence and strictness for discrete intervals. Intersect with the reported wear interval after removing duplicate device timestamps. Require a shared per-person calendar, matching device coverage definition and explicit treatment of gaps. Exclude daylight-saving changes, partial days and modeled wear. Test a day exactly at threshold and one recording interval below the necessary total. This checks which days can enter a trial endpoint.

## Dialysis solute removal conflicts with complete effluent collections

In a fully collected session, reconcile reported recovered mass with a volume-weighted pooled dialysate concentration times measured effluent volume. For split collections sum products over nonoverlapping bags after outward unit conversion. Require the same analyte form and assay, blank subtraction convention, collection clock and documented completeness. Exclude spot concentrations, estimated clearance, residual circuit waste, predilution samples and cross-patient averages. Validate a correct split collection and a mass beyond the maximal interval. This targets dialysis efficacy tables where recovery is the endpoint.

## Blood pressure control claims contradict paired threshold counts

At one visit, let S and D count participants below prespecified systolic and diastolic cutoffs. When control explicitly requires both, the reported count C must obey max(0, S + D − N) ≤ C ≤ min(S, D). Enumerate integer counts compatible with each rounded percentage. Require the same complete roster, visit averaging rule, device and cutoff inclusivity. Exclude patient-specific targets, repeated-visit response, imputation and weighted estimates. Test equality at each bound and one participant outside. This can check a binary primary outcome without individual records.

## Retinal lesion area versus calibrated en-face mask

For a published macular atrophy endpoint with deposited aligned binary segmentations, sum the device-calibrated physical areas of all included pixels within the prespecified field. Bound uncertain boundary pixels using the union and intersection of admissible masks. Compare with the published per-eye lesion area after rounding. Require the correct eye, scan date, pixel aspect ratio and scale calibration. Exclude projections with unknown distortion, axial-length corrections lacking inputs, reader adjudication after export, and square-root-transformed endpoints. Plant one missing region and a correct anisotropic-pixel negative control.
