# Four tests for biomedical endpoint discrepancies

The first comparison covered 76 existing idea names. Each test uses a published endpoint definition and paired records. A single pass can identify exactly which records could change an efficacy or safety result. Yield and error rates are unmeasured. Preserve source coordinates, intervals, protocol text and the affected table for independent review. Check amendments before retaining any discrepancy.

## Obstetric hemorrhage total conflicts with weighed materials and suction

**Domain** Maternal safety and postpartum hemorrhage prevention

**Inputs** Delivery identifier, collection window, wet and dry weights with counts, suction volumes, irrigation and amniotic deductions, declared density, hemorrhage cutoff and published quantitative blood loss.

**Test** Sum net mass across unique materials and divide by the protocol density. Add net suction volume after documented deductions. Propagate display bounds and any allowed density range outward. Compare with the printed total and count only definite or possible threshold crossings to bound the event count. Use complete case-level ledgers to test the primary event rate.

**Validation** At a specified 1 g/mL, exact net mass of 600 g plus 500 mL suction less 200 mL irrigation gives 900 mL. Accept 900 and reject a claim of at least 1000 mL. Exclude double collection, unknown tare, mixed fluids without deductions, unweighed materials, estimated loss and differing time windows.

## Retinal rescue endpoint conflicts with letter scores by eye

**Domain** Vision preservation trials and intravitreal therapy

**Inputs** Participant, eye laterality, designated study eye, baseline and endpoint chart letter counts, protocol adjustment for test distance, responder threshold and the reported count of eyes gaining at least that many letters.

**Test** Pair records by participant and eye. Apply only the explicit scoring transformation and calculate integer gains. Bound the number of responding study eyes across all protocol-permitted visit choices and missing outcomes. Compare with the reported responder numerator using the same denominator. The exact letter threshold makes individual transitions independently checkable.

**Validation** At a 15-letter threshold, pairs 45 to 60 and 72 to 86 give one responder. Accept one and reject two. Exclude best-eye substitution, Snellen conversions, undocumented chart changes, ambiguous laterality, adjusted model predictions and incompatible missing-data rules.

## Treatment-emergent neuropathy conflicts with baseline toxicity grades

**Domain** Neurotoxic chemotherapy and adverse event reporting

**Inputs** Patient-level pretreatment grade, dated on-treatment grades for the same toxicity term, dose dates, safety window, analysis denominator, explicit new-or-worsening rule and reported treatment-emergent count.

**Test** Under a definition requiring both worsening and grade at least two, test whether any eligible grade is at least the larger of two and baseline plus one. Count each patient once. For missing grades and boundary dates track certain and possible events separately. Compare the attainable interval to the published safety numerator. This distinguishes prevalent toxicity from harm first recorded during treatment.

**Validation** For complete baseline to peak pairs 2 to 2, 1 to 2 and 3 to 4, accept two and reject three. Skip grade systems that change, combined terms without mappings, attribution-restricted analyses, recurrent-event counts and tables reporting prevalence alone.

## Preterm infant growth velocity conflicts with serial weights

**Domain** Neonatal feeding trials and postnatal growth failure

**Inputs** Infant identifier, two dated weights, unit conversions, exact interval convention, published exponential growth velocity and protocol-defined start and end milestones.

**Test** For studies specifying the exponential method, compute 1000 times the natural logarithm of end weight divided by start weight, all divided by elapsed days. Enclose the ratio using opposite rounding limits and bound the velocity across permitted day counts. Compare individual velocities or the arithmetic mean of the matched infant intervals with the published nutrition endpoint. A ratio of pooled weights cannot substitute for individual trajectories.

**Validation** Exact weights of 1000 g and 1200 g ten days apart imply 18.232 g/kg/day to three decimals. Accept 18.2 and reject 22.0. Skip average-weight denominators, fitted trajectories, fluid-adjusted measurements without corrections, uncertain regain dates, and reports using different discharge or censoring rules.
