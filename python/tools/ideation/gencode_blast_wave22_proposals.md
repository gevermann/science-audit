# Wave 22 detector proposals

All three ideas are proposed for validation. Yield, runtime and false positive rates are unmeasured.

## Specimen laterality across paired pathology records

Link deidentified lesion IDs across operative tables, pathology supplements and annotated figure legends. Flag a left versus right contradiction only for a unique unilateral excision with the same organ, date and specimen ID. Exclude bilateral procedures, multiple primaries, viewer-relative image orientation and revisions. Plant side swaps and include bilateral cases as negative controls. Have a pathologist adjudicate source pages before retention.

## Digital pathology area calibration

Compare reported square millimetres with pixel counts and both physical pixel spacings for a named mask at an explicitly specified pyramid level. Propagate rounding bounds and require the same annotation version. Exclude rescaled screenshots, incomplete tiles, anisotropy without both spacings and overlap between regions. Test on published masks with known conversions and planted level errors. Review any discrepancy against the original image metadata.

## Proteomics reporter channel identity across sample sheets

Join each reported specimen to a multiplex run and channel in the paper, repository sample sheet and exported abundance matrix. Detect a unique channel mapped to incompatible clinical arms within the same run. Require exact run IDs and immutable specimen keys. Exclude bridges, pools, swaps documented in processing notes, batch reuse and blinded recoding. Validate with planted permutations and deliberate reuse across runs. Ask a proteomics reviewer to check the three original records.
