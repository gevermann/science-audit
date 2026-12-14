# Clinical endpoint checks for wave 14

I compared these four targets with the 112 registered detector names. Each check uses the study's declared rule. The examples are synthetic, and the proposed yield has not been measured. Prioritize cases where the discrepancy changes eligibility, treatment allocation or a primary endpoint. Require the original table, protocol definition and an independent source check before promotion.

## 113. Coronary revascularization eligibility conflicts with paired hyperemic pressures

**Interventional cardiology**

Link the lesion, vessel, pressure wire, time window and maximal hyperemia episode. For a protocol defining fractional flow reserve as mean distal pressure divided by mean aortic pressure, the feasible interval is [Pd.low / Pa.high, Pd.high / Pa.low] for strictly positive Pa. Intersect it with the printed FFR interval and the treatment stratum, respecting equality at the cutoff. Do not combine separate beats, resting indices, group means, drift-corrected ratios with raw traces, or protocols subtracting venous pressure.

A hypothetical lesion with Pd 72.0 and Pa 90.0 mmHg cannot have FFR 0.89 under this definition. A printed 0.80 overlaps. Target catheterization supplements reporting raw pressures alongside the randomized deferral group.

## 114. Invasive breast cancer grade conflicts with Nottingham component scores

**Breast pathology**

Match one invasive focus, specimen, reader and review time. Under a declared Nottingham rule, enumerate each admissible integer score from 1 through 3 for tubule formation, nuclear pleomorphism and mitotic activity. Map totals 3–5, 6–7 and 8–9 to grades 1, 2 and 3. Require the published grade to be absent from all feasible sums. Exclude core versus resection comparisons, ductal carcinoma in situ, consensus grades paired with individual readers, post-treatment specimens and raw mitotic counts without the microscope conversion.

A 3, 3, 2 focus requires grade 3. With the last score missing, grade 2 remains possible. Screen pathology benchmark labels and therapy-stratified patient supplements before checking whether the grade affected enrollment.

## 115. Newborn cardiac screening disposition contradicts serial paired oximetry

**Neonatal screening**

Extract the exact study-specific screening algorithm, limb identities, repeat times, maximum repeats and infant identifier. Enumerate possible pass, repeat and referral states at each visit using both saturation intervals and their absolute difference. Propagate every allowed path, including any missing repeat. Flag a final disposition unreachable by any path. Exclude supplemental oxygen, symptomatic infants triaged separately, screening after intervention and protocol changes without dates.

For a hypothetical protocol requiring immediate referral when either limb is below 90%, readings 88% and 97% cannot yield a screening pass. A later normal echocardiogram does not change the original screen disposition. Pilot on prospective implementation cohorts with infant-level supplements.

## 116. Platelet inhibition endpoint conflicts with paired aggregometry channels

**Antiplatelet pharmacology**

For a study explicitly using percent inhibition = 100 × (1 − PRU / BASE), join concurrent reaction units and the positive reference channel from the same device run. With strictly positive BASE, propagate [100 × (1 − PRU.high / BASE.low), 100 × (1 − PRU.low / BASE.high)]. Apply any stated zero clipping, device rounding and censoring before intersecting the responder class. Exclude percent change from a pretreatment sample, other assays, ratios of group means and unmatched device exports.

A synthetic run with PRU 180 and BASE 240 gives about 25% inhibition. It cannot support a response defined as at least 50%. Search intervention trials reporting both channels and a responder label, then measure the change in the reported response rate.
