# Four checks for clinical reporting errors

Each proposal tests a necessary numerical condition. An inconsistency warrants a source check and says nothing about intent. Run on matched cohorts with outward rounding, then validate on held-out studies with independent adjudication. Yield and runtime are unmeasured.

## Mean radiation dose outside the dose–volume histogram bounds

A treatment plan can appear to spare an organ if its mean dose is understated. For the same organ contour and plan, express cumulative V(d) as a fraction receiving at least d Gy. Mean dose equals the area under V. Bound each interval between published dose levels by its width times the right and left endpoint fractions. Include zero dose and the reported maximum, allowing the final interval to reach zero. With no reliable maximum, use only the lower bound.

Use the plan identifier, organ and laterality, dose units, cumulative histogram, maximum and reported volume-weighted mean. Exclude mixed plans, differential histograms, unrelated patient medians and differing dose conversions. A V20 of 60% forces a mean of at least 12 Gy. A mean of 10 Gy fails and 14 Gy can pass.

## Organ support–free days incompatible with assigned death scores

An ICU therapy can seem to speed recovery if deaths disappear from a composite endpoint. For an H-day endpoint with D deaths among N randomized participants, each assigned score c, the arm mean cannot exceed ((N−D)H + Dc)/N. If survivor means are available, require equality after weighting both groups.

Use the scoring definition, death cutoff, arm sizes, death counts and unadjusted mean. Exclude survivor-only analyses, medians, adjusted estimates, censoring and deaths outside that window. With H = 28, c = 0 and 25 deaths among 100 patients, 21 days passes and 23 fails.

## ECG heart rate inconsistent with paired beat intervals

A monitoring study can understate tachycardia. When each reported instantaneous rate equals 60,000 divided by its paired RR interval in milliseconds, the product of the two arithmetic means must be at least 60,000 by the arithmetic–harmonic mean inequality. Test the upper endpoint of each rounding interval.

Require the stated rate algorithm, ECG window, beat exclusions and identical averaging weights. Exclude pulse-derived rates, different beat filters, medians and mismatched recording periods. A mean RR of 800 ms and rate of 68 bpm fail. Constant 800 ms intervals at 75 bpm pass.

## Glucose monitor mean outside the reported time-in-range bands

A diabetes intervention can appear safer when low-glucose exposure is misreported. For disjoint glucose bands, constrain their fractions to sum to one within rounding. Minimize and maximize mean glucose by assigning each band its lower or upper boundary and allocating remaining fraction to the cheapest or most expensive bands first. Use verified device reporting limits for open tails.

Require band definitions, sensor range, units, common observation window, missing-data rule and identically weighted mean. Exclude overlapping bands, patient medians, mixed device limits and different weighting. With 90% of readings at 70–180 mg/dL and 10% above 250, a mean of 80 mg/dL falls below the 88 mg/dL minimum. A mean of 130 can pass.
