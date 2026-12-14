# Wave 21 detector proposals

All proposals require label review and comparison with the current version of the paper. A match establishes a reason to check the presentation. It cannot establish an explanation.

## Event table identity across doses

Identify instrument exports by ordered fields such as frame, position, contrast, mass and fit error. Hash complete runs of typed event tuples and check the original cells before comparing dose, concentration, time and arm labels. Treat repeated untreated groups as possible shared controls. Test against independently exported data, shuffled rows, repeated controls and altered headers.

## Event distribution versus published fit

Extract the selected events, bin width and axis calibration for a labeled mass photometry panel. Compare the mass distribution to the peak locations and relative areas of its published fit across plausible bin origins and normalization choices. Abstain if selection, calibration or fit conventions are unknown. Validate with known fits and blinded label permutations.

## Figure delivery consistency

Match JATS graphic identifiers and captions to PDF image placements by location, aspect ratio and local image features. Detect files served under multiple labels when the PDF shows distinct panels. Route these cases to an asset quality review and suppress image reuse alerts based on those files. Test with swapped thumbnails and expanded-view figures.

## Cytometry control and treatment mapping

Parse dose grids and map each cytometry panel to its cell line, transfection, time and dose. Check event texture after masking gates and percentages. Collapse shared zero-dose controls within a series before comparing independently labeled treatments. Validate on repeated controls, changed axes and unrelated plots with identical gate templates.
