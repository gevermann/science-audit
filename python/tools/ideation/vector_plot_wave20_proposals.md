# Wave 20 biomedical detector proposals

These are untested review checks. Preserve source versions, axis calibration and the most permissive interval allowed by rounding. A mismatch alone does not establish a cause.

## Continuous glucose monitor time outside the displayed trace

For a single participant-day with visible glucose samples and explicitly specified thresholds, bound time in range by assigning every missing interval both ways. Compare with that day's printed time in range under the stated sample weighting. For 90 in-range minutes and 10 missing in a 120-minute window, 95% is outside both the observed fraction 90/110 and the most favorable full-window fraction 100/120. Accept 82%. Exclude aggregate profiles, unknown smoothing and unmatched wear periods.

## Paired force plates and centre-of-pressure trajectory

At synchronized frames with positive bilateral vertical forces, the net centre of pressure must lie on the segment joining the two foot centres in a common coordinate system, weighted by the forces. Test distance from the allowed segment after spatial and timing uncertainty. With centres 10 and 30 cm and equal forces, accept 20 cm and reject 35 cm. Exclude walking aids, unloaded plates, incompatible frames and separately averaged curves.

## Optical coherence tomography sector area reconciliation

For a single macular thickness map with standard concentric circular sectors, weight the sector means by their physical areas to reconstruct the reported total retinal volume. A uniform 250 µm layer across a 6 mm diameter disk yields about 7.07 mm³. A reported 9 mm³ requires checking segmentation boundaries and scale. Exclude masked sectors, unmatched scans, alternate anatomical slabs and unverified magnification corrections.

## Ambulatory blood pressure dipping classification from paired means

For each individual with linked awake and asleep systolic means and an explicit definition, calculate the entire rounding interval of 100 × (1 − asleep/awake). Check that the reported dipping category intersects it. Means of 140 and 138 mmHg cannot indicate a drop of at least 10% under whole-unit rounding. Accept 140 and 120 for that threshold. Exclude population averages, different nights, changes of sleep window and classifications based on diastolic pressure.
