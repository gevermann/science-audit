# Wave 16 biomedical detector proposals

These tests would identify inconsistencies between reported measurements. Each requires matched experimental units, uncertainty bounds from source precision, and a check of the paper's methods before review.

## Transwell migration count versus sampled membrane area

For each insert, reconstruct the area covered by the union of registered microscope fields. Compare the count of distinct stained cell centroids within that union with the reported whole-insert count or density and the manufacturer's membrane area. A whole-insert count cannot be smaller than the count in its sampled subset. Require an explicit whole-insert claim and traceable insert IDs. Exclude density extrapolations, overlapping fields without registration, representative images, uncertain segmentation, and independent wells. Validate with a tiled image containing edge duplicates and a deliberately reduced total.

## Metabolic cage gas exchange versus heat output

Align per-animal oxygen consumption, carbon dioxide production and energy expenditure by acquisition interval. Apply the study's specified calorimetry equation after reconciling standard gas conditions, flow units, lean mass normalization and time integration. Compare interval bounds for measured and reconstructed heat. Require sustained separation in multiple bins. Exclude direct calorimetry, proprietary smoothing, unknown nitrogen corrections and unmatched gas delays. Validate using exported calibration sessions and planted mass-normalization errors.

## Scratch assay closure versus registered wound masks

Link a field's time-zero and follow-up binary wound masks to its reported percentage closure. Compute the range of closure allowed by registration uncertainty and a one-pixel boundary perturbation under the stated area formula. Screen only time points whose intervals remain disjoint from the deposited values. Exclude width-based metrics, cropping, unpaired fields and untraceable replicate averages. Validate with translated masks and deliberately swapped time-point labels.
