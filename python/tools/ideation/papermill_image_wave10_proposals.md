# Four biomedical consistency checks for Wave 10

I checked the 80 registered ideas before drafting these proposals. Each check uses an explicit definition from the study. Require a claim about efficacy, eligibility, safety or clinical stratification that changes under every feasible reconstruction. Retain record identifiers, table cells, units, rounding intervals and the quoted protocol rule for review. Abstain on ambiguous linkage or missing inputs. These are unbenchmarked hypotheses.

## Chemotherapy dose intensity contradicts the cycle calendar

**Inputs** — Agent, patient, complete cycle dates, delivered doses per square metre, planned intensity, final cycle duration and the study's intensity threshold.

**Rule** — For protocols defining relative dose intensity as delivered dose per week divided by planned dose per week, sum delivered doses for one drug. Divide by elapsed weeks including the specified final cycle window, then by planned intensity. Propagate dose and date rounding. Bound the possible number above threshold from definite and possible members and compare with the published high-intensity group size. This can change an apparent survival advantage attributed to maintaining dose.

**Exclusions and replay** — Exclude combination averages, undocumented treatment holds, changing body surface area without per-cycle normalization and missing last-cycle rules. Insert a two-week delay into a complete calendar and verify that an equal delay outside follow-up has no effect.

## ICU fluid balance strata contradict the intake and output ledger

**Inputs** — Patient, complete daily intake and output totals, observation boundaries, baseline weight, stated loss adjustments and the protocol's fluid accumulation cutoff.

**Rule** — Sum net millilitres across the declared window, applying each declared adjustment once. For studies defining percentage accumulation relative to admission weight, divide by 10 times baseline kilograms. Use interval arithmetic to reconstruct possible membership in the fluid-overload stratum. Flag an impossible exposure count in a mortality analysis. The arithmetic requires one pass over the existing patient-day supplement.

**Exclusions and replay** — Exclude incomplete transfer days, undocumented insensible losses, different weight anchors or ambiguous inclusion of renal replacement output. Plant a duplicated ultrafiltration subtraction and test a valid ledger where ultrafiltration is already included.

## Diffusion MRI response contradicts paired signal measurements

**Inputs** — Lesion identifiers, two declared diffusion weightings, positive signal summaries from the same region, acquisition dates, scaling factors, and an explicit two-point formula applied to those summaries.

**Rule** — Under the study's two-point model reconstruct the apparent diffusion coefficient as log of the low-weighting signal divided by the high-weighting signal, all divided by the weighting difference. Bound the result at both visits and propagate to percentage change. Flag a lesion whose stated treatment response is impossible at the declared cutoff. Paired source tables suffice without acquiring raw scans.

**Exclusions and replay** — Skip voxelwise parameter averages, multivalue fits, noise-floor corrections, changed regions and unspecified rescaling. Plant a reversed visit and a factor-of-1,000 transcription error. Include correctly scaled values and a voxelwise average as negative controls.

## Transplant cold storage duration conflicts with procurement timestamps

**Inputs** — Graft identifier, donor flush time, recipient ice-removal time, date and time zone at each site, declared perfusion intervals, storage definition and prolonged-storage threshold.

**Rule** — For protocols measuring cold storage between these events, convert documented timestamps to UTC, subtract only intervals explicitly excluded by the protocol and bound uncertainty from time precision. Recompute the possible prolonged-storage count used in a graft-failure comparison. A single pass over linked graft records can expose a shifted risk stratum.

**Exclusions and replay** — Exclude unresolvable daylight transitions, unknown transport time zones, ambiguous paired organs, partial machine perfusion logs and definitions ending at reperfusion. Plant a date rollover error and verify that a correctly documented overnight transfer and time-zone crossing pass.
