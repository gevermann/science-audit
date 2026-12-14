# Clinical detector proposals for wave 17

Each proposal requires an explicit endpoint definition, shared patient identifiers and matching time windows. Verify source records and any corrections before promoting a candidate. None has been benchmarked.

## Antibiotic days of therapy exceed documented administrations

Use inpatient administration records, drug identifiers, admission and discharge timestamps, and a declared calendar-day definition. Count distinct patient, agent and local date triples with an administered dose. Compare the sum against the reported days of therapy, allowing all feasible dates for uncertain timestamps. Require complete records and explicit rules for combination drugs. Exclude prescription-only data, outpatient use and measures of length of therapy. Plant two doses of one agent on one day and two agents on one day to distinguish the definitions.

## Atrial fibrillation burden conflicts with adjudicated episode times

Use a continuous monitor export, adjudicated episode boundaries, analyzable intervals and the protocol minimum duration. Intersect the union of qualifying episodes with time under observation. Bound the ratio of affected time to analyzable time using earliest and latest possible boundaries. Reject summaries outside the bound. Exclude device counters with undocumented gap filling, different observation windows, or incomplete exports. Test overlapping episodes, partial recording days and a gap spanning midnight.

## Neonatal Apgar trajectory conflicts with matched component ratings

Use birth identifier, assessment minute, five component ratings and the reported total or threshold count. At each time, sum known ratings and allow each missing component its full protocol range. For a threshold, sum the counts definitely and possibly below it. Flag a disjoint reported total or prevalence. Require ordinary integer scoring and a matching infant roster. Exclude expanded resuscitation scales and mismatched assessment times. Test twins, a missing rating and a swapped one-minute and five-minute total.

## Pacemaker dependence conflicts with the prespecified challenge trace

Use the study definition of dependence, programmed test window, synchronized event annotations and a complete adjudicated rhythm trace. Where the endpoint is absence of any intrinsic ventricular event during a fixed challenge, count only unambiguous intrinsic beats inside every feasible alignment. A positive count excludes a reported absence. Abstain on fusion beats, noise, censored challenges, undocumented programming or a symptom-based endpoint. Test a boundary beat and a paced-only control.
