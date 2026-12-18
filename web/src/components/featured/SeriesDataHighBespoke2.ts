import type { curveChecks, recordings } from './SeriesData'

// Primary-source-verified Series explainer specs for 7 top-cited High Bespoke
// findings (#3390, #3389, #5205, #7288, #3464, #3395, #3396; 87-180 citations,
// incl. Nature 2024 and Hepatology 2019). Every article XML, PDF and workbook was
// re-downloaded from PMC OA S3 and cross-checked against an independent copy
// (publisher PDF and PLOS workbook byte-identical; NCBI E-utilities or Europe PMC
// table text identical; each table's cells also found in order on the published
// PDF page). Raw formulas and cached values were both read for the workbook, and
// the PDF vector paths for Fig. 1m were read directly. No Crossref correction,
// retraction or expression-of-concern record exists for any of the seven papers.
// Zero polyline simplification: every stored vertex or reading comes straight from
// the file. Derived curves (implied case share, attainable accuracy) use each row's
// printed values.

export const highBespoke2Catalog: Record<number, string> = {
  3390: 'PMC5370374',
  3389: 'PMC5912002',
  5205: 'PMC6245514',
  7288: 'PMC11269190',
  3464: 'PMC9855428',
  3395: 'PMC6593451',
  3396: 'PMC6483579',
}

// Normalize each matched pair onto a shared [0, 1] vertical scale (Recordings renderer).
function pairedLines(
  title: string,
  result: string,
  labels: [string, string][],
  rows: number[][],
  marks: 'dots' | 'lines' = 'lines',
): NonNullable<typeof recordings[number]> {
  const plots = rows.map((row, i) => {
    const low = Math.min(...row)
    const span = Math.max(...row) - low
    return {
      labels: labels[i],
      points: row.map((n, k) => [130 * k / (row.length - 1), 1 - (n - low) / span]),
    }
  })
  return { title, result, plots, marks }
}

export const highBespoke2CurveChecks: typeof curveChecks = {
  // #3389 · PMC5912002 · PMC5912002.1.xml & PMC5912002.1.pdf (Front Oncol 2018, Table 2 p. 6 and abstract p. 1).
  // SHA-256 (XML): 0261acab9c51cf2b045beab7d51dd2713c15a84949ae6496d4b8ed472369a9f4.
  // SHA-256 (PDF): aa5cc3d34c18477f566600235aa9dcad5752edffcf42acfaf186f4509441bd95.
  // Test row (668 states, cutoff 0.5): accuracy 64.4%, sensitivity 58.9%, specificity 55.3% (PPV 54.2%, NPV 60.0%).
  // On one binary cohort accuracy = p x sensitivity + (1 - p) x specificity, so it lies between 55.3 and 58.9
  // for every nodule share p. 64.4 - 58.9 = 5.5 pp (5.4 pp after allowing half a unit of rounding in each
  // figure). PPV and NPV with these rates both imply p = 47.3% and 47.3% (half-unit intervals 47.22-47.42 and
  // 47.18-47.39), where accuracy would be 57.0%; solving for p from 64.4 gives 253%. The training row
  // (99.1 / 99.2 / 99.1) is consistent.
  // · Plot 1: accuracy attainable at nodule share 0-100% (55.3 -> 58.9, y 52-66 -> [4, 78]) vs the flat 64.4; rise = -5.5 pp (-29.07 px).
  // · Plot 2: training row, y 98.9-99.4 -> [4, 78]; 99.1 sits at the lower end of 99.1-99.2 (orange starts on the attainable line).
  // Zero simplification (both attainable lines use their exact endpoints).
  3389: {
    title: 'Table 2 · Accuracy vs class rates',
    labels: ['Reported', 'Attainable accuracy'],
    plots: [{
      caption: 'Test · 0–100% nodules',
      rise: -29.07,
      lines: [
        `0,69.54 148,69.54`,
        `0,21.44 148,40.47`,
      ],
    }, {
      caption: 'Training · fits',
      lines: [
        `0,33.6 148,33.6`,
        `0,33.6 148,48.4`,
      ],
    }],
    operation: 'Slide 64.4% down to the higher class rate',
    example: '64.4 − 58.9 = 5.5 pp (5.4 with rounding)',
    result: 'Accuracy 64.4% exceeds 58.9% and 55.3%',
    detail: 'PPV and NPV imply 47.3% nodules, so 57.0%',
  },

  // #5205 · PMC6245514 · pgen.1007767.s001.xlsx (PLoS Genet 2018), sheet 'Figure 6'.
  // SHA-256 (xlsx): c7057169aaa9648dd24e2cfd908ce3657770b96ce1a9d6b28db546b053a16dc7.
  // SHA-256 (PDF): 5daa7cfaad1474c77d04ea928da883eceaa8173bc845503f1da82787032c2409.
  // Hourly counts for 12 control (w1118) flies sit in C5:N28 (24 typed readings each, no formulas). D32:D43 lists each fly's mean:
  // D32:D37 and D41:D43 are typed and equal the fly's own 24-hour mean within 3.3e-05 (rounding to 4 decimals), while
  // D38 =AVERAGE(D14:D37), D39 =AVERAGE(D15:D38) and D40 =AVERAGE(D16:D39) average shifted ranges that mix fly 2's hours 10-24 (D14:D28)
  // with the earlier summary cells D32:D37 (cached 178.028, 182.315, 169.330 vs own means 399.125, 251.375, 299.792).
  // Control mean 268.608 -> 303.660 crossings/h. Fig. 6B markers (PDF p. 10 image xref 164, 12 circles found) match the cached
  // D32:D43 within 1.06 crossings/h but differ from the own means by up to 81.8.
  // · Plot: 12 flies, y 0-600 crossings/h -> [4, 78], x over 320 units; release marks the 9 flies whose cell equals their own mean.
  // Zero simplification (all 12 + 12 values at stored precision).
  5205: {
    title: 'Fig. 6B · Control fly activity',
    labels: ['Cells D32:D43', 'Own 24 h mean'],
    plots: [{
      caption: 'Flies 1–12 · beam crossings per hour',
      release: 'M0,67.48L29.09,32.08L58.18,32.46L87.27,28.64L116.36,35.5L145.45,49.55 M261.82,29.51L290.91,47.39L320,45.6',
      lines: [
        `0,67.48 29.09,32.08 58.18,32.46 87.27,28.64 116.36,35.5 145.45,49.55 174.55,25.96 203.64,26.49 232.73,24.88 261.82,29.51
        290.91,47.39 320,45.6`,
        `0,67.48 29.09,32.08 58.18,32.46 87.27,28.64 116.36,35.5 145.45,49.55 174.55,53.23 203.64,35 232.73,40.97 261.82,29.51
        290.91,47.39 320,45.6`,
      ],
    }],
    operation: 'Average each fly’s own 24 hourly readings',
    example: 'D38 =AVERAGE(D14:D37) → 178.0 vs 399.1',
    result: '9 of 12 agree · flies 7–9 differ',
    detail: 'Control mean 268.6 → 303.7 crossings/h',
  },

  // #7288 · PMC11269190 · PMC11269190.1.pdf (Nature 2024, page 2, Fig. 1m vector paths), byte-identical to the Nature PDF.
  // SHA-256 (PDF): 1807bd1f6f2888cf3fa4126aa65ea49415e97e2ec78e682ca8b70ab0da587e7e.
  // SHA-256 (XML): 843ce2cc70621f8d177e064ec34a672c22b361bc157f0a07494cd3abbffffb19.
  // PyMuPDF get_drawings() page index 1: path 535 (CD45.1+ column) and path 545 (CD45.1- column) are the black-filled liver CXCR6+
  // histograms, 108 vertices each, all straight segments. Raw offset 545 - 535 = (78.4404, -0.0027) pt, ranges
  // 0.0030 (x) and 0.0020 (y); each path normalized to its own span differs by at most 0.0001671. The open FMO outlines (536 / 546,
  // 212 vertices) coincide too (6.4e-05); a shared FMO reference is conventional and is not part of the finding. The red-filled row
  // (534 / 544, 109 vs 78 vertices) and the two lower black rows differ.
  // · Plot 1: all 108 vertices of each path, x at 0.9779 units/pt (left path 0-71.3, right path 76.7-148),
  //   y at 6.1375 units/pt from each baseline; shiftX = 76.7082 units (= 78.4404 pt).
  // · Plot 2: red-filled row, own paths at 2.0301 units/pt in x and the same y scale, no shift.
  // Zero simplification (all vertices stored at 0.01 unit).
  7288: {
    title: 'Fig. 1m · Liver 4-1BB histograms',
    labels: ['CD45.1+ virus', 'CD45.1− bulk'],
    plots: [{
      caption: 'CXCR6+ liver · 108',
      shiftX: 76.71,
      lines: [
        `0,4 5.01,4 5.29,4.47 5.85,4.47 6.13,4.95 6.41,4.95 7.52,6.85 8.91,11.59 9.19,13.02 9.75,14.91
        10.03,16.33 10.3,16.8 10.58,17.75 11.14,17.75 11.97,16.33 12.53,16.33 12.81,16.8 13.37,18.71 14.2,22.98 14.76,27.72
        15.04,30.57 15.32,34.36 15.59,38.63 15.87,43.37 16.15,47.64 16.43,50.96 16.71,52.85 16.99,53.33 17.54,51.43 17.82,51.91
        18.1,54.28 18.38,57.61 18.66,61.4 18.94,64.25 19.22,66.61 19.49,67.56 19.77,67.09 20.05,65.66 20.33,63.29 20.61,62.35
        20.89,62.82 21.16,64.72 21.44,67.56 22,71.36 22.56,73.26 22.84,75.15 23.11,76.1 23.39,76.58 23.67,74.68 24.23,66.14
        24.51,64.25 24.78,65.18 25.06,68.51 25.34,72.78 25.62,76.1 25.9,78 26.18,77.53 26.46,75.15 26.73,70.88 27.01,67.09
        27.29,63.77 27.57,61.87 27.85,60.93 28.4,60.93 28.68,61.4 28.96,61.4 29.24,60.93 29.52,60.93 29.8,61.87 30.07,62.35
        30.35,62.35 30.63,60.45 30.91,58.08 31.19,54.76 31.75,49.06 32.86,41.48 33.42,38.63 33.7,37.68 33.97,37.2 34.25,36.25
        34.53,35.78 34.81,34.83 35.09,33.4 35.37,31.51 35.65,30.57 35.92,29.15 36.2,28.19 36.76,25.35 37.59,19.65 37.87,18.23
        38.15,17.28 38.43,16.8 38.71,16.8 38.99,16.33 39.27,16.33 39.82,14.44 40.94,8.74 41.49,6.85 42.61,4.95 43.16,4.95
        43.44,4.47 44.28,4.47 44.56,4 49.01,4 49.29,4.47 52.63,4.47 52.91,4 71.29,4`,
        `76.71,4 81.72,4 82,4.47 82.56,4.47 82.83,4.95 83.11,4.95 84.23,6.85 85.62,11.59 85.9,13.02 86.45,14.91
        86.73,16.33 87.01,16.8 87.29,17.75 87.85,17.75 88.68,16.33 89.24,16.33 89.52,16.8 90.08,18.7 90.91,22.97 91.47,27.72
        91.75,30.56 92.02,34.36 92.3,38.63 92.58,43.37 92.86,47.63 93.14,50.96 93.42,52.85 93.7,53.33 94.25,51.43 94.53,51.9
        94.81,54.28 95.09,57.6 95.37,61.4 95.64,64.23 95.92,66.61 96.2,67.56 96.48,67.08 96.76,65.66 97.04,63.29 97.32,62.35
        97.59,62.82 97.87,64.71 98.15,67.56 98.71,71.35 99.26,73.26 99.54,75.15 99.82,76.1 100.1,76.58 100.38,74.68 100.94,66.14
        101.21,64.23 101.49,65.18 101.77,68.51 102.05,72.78 102.33,76.1 102.61,78 102.88,77.53 103.16,75.15 103.44,70.88 103.72,67.08
        104,63.76 104.28,61.87 104.56,60.93 105.11,60.93 105.39,61.4 105.67,61.4 105.95,60.93 106.23,60.93 106.51,61.87 106.78,62.35
        107.06,62.35 107.34,60.45 107.62,58.08 107.9,54.75 108.45,49.06 109.57,41.48 110.13,38.63 110.4,37.68 110.68,37.2 110.96,36.25
        111.24,35.78 111.52,34.83 111.8,33.4 112.08,31.51 112.35,30.56 112.63,29.15 112.91,28.19 113.47,25.35 114.3,19.65 114.58,18.23
        114.86,17.28 115.14,16.8 115.42,16.8 115.7,16.33 115.97,16.33 116.53,14.43 117.64,8.74 118.2,6.85 119.32,4.95 119.87,4.95
        120.15,4.47 120.99,4.47 121.26,4 125.72,4 126,4.47 129.34,4.47 129.62,4 148,4`,
      ],
    }, {
      caption: 'Red row · differs',
      lines: [
        `0,4 24.28,4 24.86,4.47 26.59,4.47 27.17,4.95 28.9,4.95 29.48,5.42 30.06,4.95 31.8,4.95 32.37,4.47
        34.11,4.47 34.69,4 38.73,4 39.31,4.47 39.89,4.47 41.62,5.9 42.2,6.84 42.78,7.31 43.36,8.26 43.94,8.73
        45.09,10.63 47.4,12.53 50.87,12.53 52.61,13.96 53.18,15.38 54.92,18.23 55.5,18.7 56.65,18.7 57.81,17.75 58.39,17.75
        58.97,17.28 59.54,17.75 60.12,18.7 60.7,20.12 61.86,23.91 62.43,26.76 63.01,29.13 64.17,32.93 65.32,34.83 66.48,34.83
        67.06,34.36 67.64,33.4 68.22,32.93 68.79,31.51 69.37,30.56 70.53,27.71 71.11,27.24 72.26,27.24 72.84,27.71 74,29.61
        74.58,30.08 75.15,30.08 75.73,30.56 76.31,30.56 76.89,31.51 78.04,34.36 79.78,44.31 80.36,47.16 80.93,49.06 81.51,50.01
        82.09,50.01 82.67,49.06 83.25,47.63 83.82,45.73 84.98,40.99 85.56,39.1 86.14,36.73 86.71,34.83 87.87,32.93 89.03,31.98
        89.6,32.93 93.07,35.78 94.23,35.78 94.81,35.3 95.39,34.36 95.96,32.93 97.7,30.08 98.28,29.61 98.86,30.08 99.43,30.08
        100.01,29.61 101.17,27.71 102.32,23.91 104.06,16.8 104.64,14.91 106.95,9.21 110.42,6.37 111.57,6.37 112.15,5.9 112.73,5.9
        113.31,5.42 113.88,5.42 114.46,4.95 115.62,4.95 116.2,4.47 117.35,4.47 117.93,4 120.24,4 120.82,4.47 122.56,4.47
        123.14,4.95 124.87,4.95 125.45,5.42 126.02,4.95 127.76,4.95 128.34,4.47 130.07,4.47 130.65,4 147.99,4`,
        `0,4 19.08,4 19.66,4.47 20.24,4.47 20.81,4.95 21.39,4.95 24.28,7.31 24.86,7.31 26.02,9.22 26.59,9.69
        27.75,11.59 31.22,20.13 32.38,21.07 32.95,21.07 34.11,20.13 35.84,17.28 36.42,16.81 37,15.86 38.16,15.86 38.73,16.33
        39.31,17.28 41.05,21.55 42.78,24.39 43.36,24.39 45.67,22.49 46.83,20.6 47.41,20.13 48.56,20.13 49.72,22.97 50.3,25.34
        51.45,31.04 52.61,37.67 53.19,40.05 53.77,41.94 54.34,42.42 54.92,41.94 56.08,39.09 56.66,36.73 57.23,34.83 57.81,32.46
        58.39,31.04 59.55,29.14 62.44,26.76 65.33,26.76 67.64,30.56 68.8,31.51 69.37,31.04 71.11,26.76 71.69,24.39 72.84,20.6
        73.42,19.18 74.58,17.28 75.16,16.81 78.05,16.81 79.2,15.86 79.78,15.86 80.94,14.91 82.09,14.91 82.67,14.43 84.41,14.43
        84.98,14.91 85.56,14.91 86.14,15.39 87.3,15.39 89.03,13.96 91.92,9.22 93.08,8.27 93.66,8.27 94.23,8.74 95.39,8.74
        96.55,9.69 97.7,9.69 100.59,7.31 101.17,6.37 103.48,4.47 104.06,4.47 104.64,4 148,4`,
      ],
    }],
    operation: 'Slide the left histogram onto the right one',
    example: 'dx = 78.44 pt · dy = 0.00 pt · n = 108',
    result: 'Max normalized difference 0.00017',
    detail: 'Open FMO outlines match too (shared control)',
  },

  // #3464 · PMC9855428 · PMC9855428.1.xml (Biology 2023, Table 12, 'biology-12-00117-t012') & PMC9855428.1.pdf (p. 24).
  // SHA-256 (XML): b809002a7c511250d4c333dec87d54f3ab43419b16a5df6a87d5baeb3cdb89a0.
  // SHA-256 (PDF): fdb1ce18feffe15c54b31e307de0cc2480f058530023c7bfe3eff4ef74d4277e.
  // Columns TN FN TP FP CA CER Sensitivity Specificity. TN + FP = 96 in all five rows. Printed specificity (LDA, QDA, kNN, DT) =
  // 6.25, 7.29, 7.29, 26.98 vs TN/(TN+FP) = 83.33, 81.25, 82.29, 82.29: gaps 77.08, 73.96, 75.00, 55.31 pp (all over 50).
  // The first three equal FN/96 = 6.25, 7.29, 7.29 exactly at two decimals; DT's 26.98 does not (FN/96 = 6.25). The NB specificity is blank
  // (NB sensitivity is printed 30.16 vs 90.48 computed; DT sensitivity 82.29 vs 90.48). All five printed accuracies agree with (TN+TP)/159 within 0.01 pp.
  // · Plot 1: 4 printed specificities vs TN/(TN+FP) (y 0-100 -> [4, 78], x by row).
  // · Plot 2: LDA, QDA, kNN printed vs FN/96 (y 6.0-7.5 -> [4, 78]); release marks the 3 identical readings.
  // Zero simplification (all 4 + 4 and 3 + 3 values verbatim).
  3464: {
    title: 'Table 12 · Specificity vs counts',
    labels: ['Printed (%)', 'From counts (%)'],
    plots: [{
      caption: 'TN/(TN+FP) · 4 rows',
      lines: [
        `0,8.62 49.33,9.39 98.67,9.39 148,23.97`,
        `0,65.66 49.33,64.12 98.67,64.89 148,64.89`,
      ],
    }, {
      caption: 'FN/96 · LDA, QDA, kNN',
      release: 'M0,16.33L74,67.64L148,67.64',
      lines: [
        `0,16.33 74,67.64 148,67.64`,
        `0,16.33 74,67.64 148,67.64`,
      ],
    }],
    operation: 'Recompute TN / (TN + FP) from the counts',
    example: 'LDA 80/(80+16) = 83.33 · printed 6.25',
    result: 'All 4 specificities miss by over 50 pp',
    detail: 'LDA, QDA, kNN printed values equal FN/96',
  },

  // #3395 · PMC6593451 · PMC6593451.1.xml (Hepatology 2019, Table 1 'hep30519-tbl-0001', PDF p. 8) & PMC6593451.1.pdf.
  // SHA-256 (XML): 316bb28c89422adc2ec477433d7e4b19d230d93577302aabb8427600a971daa8.
  // SHA-256 (PDF): 79516b8383a053f499f9270945e796218b13dc46f85c960bc5f3c4c222fafeb5.
  // Validation cohort, 12 rows (4 comparisons x AKR1B10, AFP, AKR1B10 + AFP). Each row's case share was inverted from its printed
  // sensitivity, specificity and PPV, and again from NPV (odds = PPV/(1-PPV) x (1-Sp)/Se and (1-NPV)/NPV x Sp/(1-Se)).
  // With half a unit of rounding in each printed figure (corner enumeration), the PPV and NPV intervals overlap in 11/12 rows.
  // Row 9 (early-stage HCC vs all controls, AKR1B10 + AFP: 62.0 / 87.3 / 84.10 / 93.1) gives 51.87-52.13% (nominal 52.00%)
  // from PPV and 14.43-14.67% (nominal 14.55%) from NPV. The text gives 75 early-stage HCC and 208 + 50 + 22 + 38 = 318 controls (19.08% cases).
  // · Plot: 12 rows in table order, y 0-60% -> [4, 78], x over 320 units. Release marks the 11 rows whose rounding intervals overlap (a rounding
  //   criterion, not exact coincidence: nominal gaps are at most 0.23 units, inside the stroke half-width of 3).
  // Zero simplification (12 + 12 nominal values from the printed rows).
  3395: {
    title: 'Table 1 · Implied case share',
    labels: ['From NPV', 'From PPV'],
    plots: [{
      caption: 'Validation cohort · 12 rows',
      release: 'M0,51.87L29.09,51.92L58.18,51.71L87.27,51.76L116.36,51.74L145.45,51.77L174.55,72.6L203.64,72.68 M261.82,70.56L290.91,70.62L320,70.56',
      lines: [
        `0,52.03 29.09,51.69 58.18,51.87 87.27,51.93 116.36,51.82 145.45,51.77 174.55,72.68 203.64,72.64 232.73,21.94 261.82,70.47
        290.91,70.58 320,70.47`,
        `0,51.87 29.09,51.92 58.18,51.71 87.27,51.76 116.36,51.74 145.45,51.77 174.55,72.6 203.64,72.68 232.73,68.14 261.82,70.56
        290.91,70.62 320,70.56`,
      ],
    }],
    operation: 'Solve case share from PPV, then from NPV',
    example: '84.10% PPV → 52.0% · 93.1% NPV → 14.5%',
    result: 'One row splits: 52.0% vs 14.5% cases',
    detail: 'Stated: 75 early cases among 393 = 19.1%',
  },

  // #3396 · PMC6483579 · PMC6483579.1.xml (Schizophr Bull 2019, Tables 3 'T3' and 4 'T4', PDF p. 6) & PMC6483579.1.pdf.
  // SHA-256 (XML): 5a647e89d2ba8d3d51ee7bba14561726fd7323e89085e0d687ac7cb6dc5d1fbb.
  // SHA-256 (PDF): 333da02d6fd6a8c145b3f27e827157868f5cb9f5b5e0b86415faa730d06b7cf8.
  // Table 3 (PQ-16, PCA, combined; 6 rows) and Table 4 (12, 11 and 10 items; 3 rows) print sensitivity, specificity, PPV % and NPV %.
  // Inverting each row for its case share from PPV and from NPV (same odds formulas as #3395), with half a unit of rounding in
  // each figure, the intervals overlap in all 6 Table 3 rows and in the 12-item row (30.59-32.23 vs 30.08-33.34) but not in
  // the 11-item row (0.84 / 0.51 / 45 / 77: 31.52-33.11 vs 47.05-50.51; nominal 32.31% vs 48.77%) or the 10-item row
  // (0.81 / 0.57 / 54 / 77: 37.50-39.29 vs 45.69-48.84; nominal 38.39% vs 47.26%). Both stay disjoint with +/-1 point per rate.
  // · Plot: 9 rows in table order (Table 3 rows, then Table 4 rows), y 0-60% -> [4, 78], x over 320 units. Release marks the 7 rows
  //   whose rounding intervals overlap (not exact coincidence: nominal gaps are at most 1.20 units, inside the stroke half-width of 3).
  // Zero simplification (9 + 9 nominal values from the printed rows).
  3396: {
    title: 'Tables 3–4 · Implied case share',
    labels: ['From NPV', 'From PPV'],
    plots: [{
      caption: 'Table 3 (6 rows) · Table 4 (3 rows)',
      release: 'M0,31.16L40,31.73L80,32.84L120,32.76L160,32.69L200,43.08L240,42.74',
      lines: [
        `0,31.45 40,30.81 80,33.99 120,31.64 160,33.89 200,44.18 240,43.09 280,64.15 320,62.29`,
        `0,31.16 40,31.73 80,32.84 120,32.76 160,32.69 200,43.08 240,42.74 280,43.85 320,51.35`,
      ],
    }],
    operation: 'Solve case share from PPV, then from NPV',
    example: '11 items: 32.3% (PPV) vs 48.8% (NPV)',
    result: 'The 11- and 10-item rows split',
    detail: '10 items: 38.4% (PPV) vs 47.3% (NPV)',
  },
}

export const highBespoke2Recordings: typeof recordings = {
  // #3390 · PMC5370374 · PMC5370374.1.xml (J Behav Addict 2016, Table 4 'T4', PDF p. 6) & PMC5370374.1.pdf.
  // SHA-256 (XML): bc06f6b4fb976aa3c31e7e45d674f5d768480c2cbc4f73b456ae85fe9e7c4336.
  // SHA-256 (PDF): be00741ecf3d6744915b59d5104bfea384aaca211e85fd8d8c3e04e619c39439.
  // Cutoffs 15-25 (TP + TN + FP + FN = 687 in every row). Printed PV+ = TN/(TN+FN) and printed PV- = TP/(TP+FP) at all 11 cutoffs
  // to two decimals, i.e. the two predictive-value columns are reversed (e.g. cutoff 21: TP 99, FP 80 -> 55.31%, printed under
  // PV-; TN 492, FN 16 -> 96.85%, printed under PV+). The Sensitivity and Specificity columns are reversed in 10 of these 11 rows too
  // (cutoff 21 is not). The cutoff-28 row sums to 690 cells vs 687 participants.
  // Zero simplification (all 11 + 11 printed values, each identical to its recomputed counterpart at two decimals).
  3390: pairedLines(
    'Table 4 · Predictive values by cutoff',
    'PV+ = NPV and PV− = PPV at all 11 cutoffs',
    [
      ['Printed PV− (%)', 'PPV = TP/(TP+FP)'],
      ['Printed PV+ (%)', 'NPV = TN/(TN+FN)'],
    ],
    [
      [43.03, 46.26, 48.37, 49.51, 52.85, 54.30, 55.31, 56.00, 58.68, 60.25, 65.73],
      [97.74, 97.83, 97.67, 97.30, 97.37, 97.21, 96.85, 96.68, 96.73, 96.58, 96.14],
    ],
  ),
}
