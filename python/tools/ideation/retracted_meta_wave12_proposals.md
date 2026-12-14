# Wave 12 · Clinical endpoint checks

Reviewed all 104 existing names before design. Each rule requires a stated study definition, exact record linkage and a contradiction across all rounding-compatible values. Priorities are prospective. Yield and false-positive rates remain unmeasured.

## 105. Severe neutropenia counts conflict with paired leukocyte differentials

Chemotherapy safety reports may undercount severe events. Require total white cells, segmented neutrophil and band percentages, draw ID, cycle, arm, the protocol threshold and the complete denominator. Reconstruct the absolute count from white cells times the combined fraction and collapse repeated draws to the worst eligible count per participant. Compare the minimum confirmed severe cases with the arm total.

Skip instruments that include bands in the neutrophil percentage, mismatched units, adjudicated causality endpoints and unknown sampling windows. Plant one extra severe case and retain controls for repeated samples, rounding at the boundary and a draw before cycle one.

## 106. Obstetric hypertension onset violates the confirmation interval

In trials reporting incident gestational hypertension, a wrong onset can change whether an event preceded treatment. Group timestamped systolic and diastolic pairs by pregnancy. Apply the named protocol's cutoffs, minimum spacing and gestational window. Find the earliest qualifying pair, allowing for timestamp precision, and check the reported confirmation time.

Require a complete observation ledger. Exclude home readings absent from the ledger, emergency or severe-range exceptions, alternate diagnostic routes and endpoint definitions backdated to the first reading. Plant two qualifying measurements spaced too closely and retain a valid later confirmation and an emergency exception.

## 107. Dialysis access patency survives a disqualifying procedure

Vascular access trials may overstate primary unassisted patency. Join index access ID, creation date, coded interventions, censor dates and risk-set membership. Under the specified protocol, derive the earliest patency-ending intervention or thrombosis and check that the same access never contributes event-free time beyond it.

Exclude other limbs, staged maturation procedures, assisted patency, competing events, uncertain device identity and same-day ambiguity. Plant an angioplasty followed by an event-free visit, with contralateral and assisted-patency controls.

## 108. Tuberculosis treatment success includes a documented failure

Drug-resistant tuberculosis trials may retain treatment successes after protocol-defined regimen failure. Link participant, episode, permanently discontinued drugs, documented cause and disposition. Apply the study's explicit failure rule for permanent substitutions due to resistance or toxicity, counting distinct drugs per episode. Bound the maximum possible successes after forced failures.

Skip temporary holds, routine step-downs, reformulations, later treatment episodes and amended endpoint definitions. Plant one success meeting the declared permanent-change threshold and retain controls for duplicate medication rows and a scheduled change.
