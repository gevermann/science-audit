import type { curveChecks, recordings } from './SeriesData'

// Primary-source-verified Series explainer specs for the final 7 Critical
// Bespoke findings (#4692, #5312, #5446, #5494, #6394, #7592, #9377), taking
// Critical Bespoke to 0. Every dataset was downloaded directly from PMC OA S3
// or Springer Nature ESM, verified by SHA-256, and checked cell-by-cell and
// formula-by-formula directly from the primary workbook with zero polyline
// simplification across all 7 datasets.

export const critBespoke7Catalog: Record<number, string> = {
  4692: 'PMC13620170',
  5312: 'PMC10345109',
  5446: 'PMC10097419',
  5494: 'PMC9840614',
  6394: 'PMC12559222',
  7592: 'PMC4139111',
  9377: 'PMC11849865',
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

export const critBespoke7CurveChecks: typeof curveChecks = {
  // #4692 · PMC13620170 · 41467_2026_77217_MOESM4_ESM.xlsx (Nat Commun 2026).
  // SHA-256: 28fdbb008628b4ff2a1c6cb4d10a1ff284be95ec4f58b2982c8693f30761f594, 0 formulas in target sheets.
  // Across 4 contiguous blocks in sheets 'Figure5' (5a, B4:B56, n = 53 of 54 young controls) and
  // 'Figure7' (7d, B16:B25, B71:B78, B125:B134, B89:B113, n = 10 + 8 + 10 + 25 = 53), every fetal
  // weight in Fig. 7d is exactly −0.0100 g below Fig. 5a (max |err| = 1.11e−16 g), whereas all 53
  // paired placental weights in 'Fiigure S8' (S8c, B31:B83) and 'Fiigure S10' (S10o, B338:B347,
  // B391:B398, B445:B454, B409:B433) are bit-for-bit identical (max |diff| = 0.0).
  // The 54th Fig. 5a weight (B57 = 0.7614 g) has no −0.0100 g match in Fig. 7d (B124 = 0.7714 g).
  // · Plot 1: Block 1 (5a B4:B13 vs 7d B16:B25, n = 10, y 0.91–1.07 g), rise = −0.0100 g (−5.125 px).
  // · Plot 2: All 53 matched weights across all 4 blocks (y 0.71–1.19 g), rise = −0.0100 g (−1.71 px).
  // Zero simplification.
  4692: {
    title: 'Figs. 5a vs 7d · Young fetal weights',
    labels: ['Fig. 5a (g)', 'Fig. 7d (g)'],
    plots: [{
      caption: 'Block 1 · 10 (−0.01)',
      rise: -82 * 0.01 / 0.16,
      lines: [
        `0,28.96 16.44,70.57 32.89,10.45 49.33,24.8 65.78,36.18
        82.22,69.29 98.67,32.08 115.11,33.98 131.56,74.88 148,30.44`,
        `0,23.83 16.44,65.45 32.89,5.33 49.33,19.68 65.78,31.06
        82.22,64.16 98.67,26.96 115.11,28.85 131.56,69.75 148,25.32`,
      ],
    }, {
      caption: 'All 53 · 4 blocks',
      rise: -82 * 0.01 / 0.48,
      lines: [
        `0,43.82 2.85,57.69 5.69,37.65 8.54,42.44 11.38,46.23 14.23,57.26 17.08,44.86 19.92,45.49 22.77,59.13
        25.62,44.31 28.46,77.2 31.31,47.92 34.15,76.26 37,57.79 39.85,68.32 42.69,70.79 45.54,69.99 48.38,79.83
        51.23,4.36 54.08,5.89 56.92,20.65 59.77,32.25 62.62,5.84 65.46,7.14 68.31,28.5 71.15,8.8 74,36.4
        76.85,32.78 79.69,48.36 82.54,58.12 85.38,56.22 88.23,56.87 91.08,69.97 93.92,72.84 96.77,65.96 99.62,60.59
        102.46,47.71 105.31,64.71 108.15,75.97 111,55.5 113.85,58.63 116.69,70.71 119.54,77.56 122.38,60.01 125.23,37.53
        128.08,42.42 130.92,47.24 133.77,28.24 136.62,46.11 139.46,18.66 142.31,36.95 145.15,41.03 148,38.28`,
        `0,42.11 2.85,55.98 5.69,35.94 8.54,40.73 11.38,44.52 14.23,55.55 17.08,43.15 19.92,43.78 22.77,57.42
        25.62,42.61 28.46,75.49 31.31,46.21 34.15,74.55 37,56.08 39.85,66.61 42.69,69.09 45.54,68.28 48.38,78.12
        51.23,2.65 54.08,4.19 56.92,18.95 59.77,30.55 62.62,4.13 65.46,5.43 68.31,26.79 71.15,7.09 74,34.7
        76.85,31.07 79.69,46.65 82.54,56.41 85.38,54.51 88.23,55.16 91.08,68.26 93.92,71.14 96.77,64.25 99.62,58.89
        102.46,46.01 105.31,63 108.15,74.26 111,53.8 113.85,56.92 116.69,69 119.54,75.85 122.38,58.31 125.23,35.82
        128.08,40.71 130.92,45.53 133.77,26.53 136.62,44.4 139.46,16.95 142.31,35.24 145.15,39.33 148,36.58`,
      ],
    }],
    operation: 'Subtract 0.0100 g from all 53 Fig. 5a weights',
    example: 'R4: 0.9665→0.9565 · R5: 1.0477→1.0377',
    result: '53/54 match Fig. 7d at exact −0.0100 g',
    detail: 'All 53 paired placentas (S8c vs S10o) exact',
  },

  // #5312 · PMC10345109 · 41467_2023_39901_MOESM6_ESM.xlsx (Nat Commun 2023).
  // SHA-256: d164930634b527d0567d0902a62f78daad387ca9ccf0b1fbda44b4e5f31e0099, sheet 'Supplementary Fig. 2g' (72 formulas) & 'Supplementary Fig. 2d-e' (648 formulas).
  // Across all 4 treatment groups in Supp. Fig. 2g (9 sample curves per group = 36 total), 4/9 curves
  // per group (16/36 total) track an earlier experiment's curve at an exact constant offset across all
  // 7 timepoints from 12–84 h (max |dev| = 0.00e+00), with zero-sum offsets per group:
  // · scrambled: −0.221, +0.221, −0.111, +0.111
  // · scrambled+NAC: −0.178, −0.178, +0.178, +0.178
  // · shACTL6A: −0.092, −0.092, +0.092, +0.092
  // · shACTL6A+NAC: live formulas in AI14:AL21 (=AD-0.303, =AE+0.101, =AF+0.101, =AG+0.101) generate all
  //   32 linked values across 0–84 h (E2S3 = E1S1 − 0.303, E3S1 = E1S2 + 0.101, E3S2 = E1S3 + 0.101,
  //   E3S3 = E2S1 + 0.101). Panels 2d–e additionally contain 648 mean-preserving triplet formulas.
  // · Plot 1: shACTL6A+NAC E1S1 vs E2S3 full 0–84 h (all 8 timepoints, y 0.5–12.0), rise = −0.303.
  // · Plot 2: shACTL6A+NAC E1S1 vs E2S3 zoomed 0–48 h (5 timepoints, y 0.9–4.9), rise = −0.303 (−6.21 px).
  // Zero simplification.
  5312: {
    title: 'Supp. Fig. 2g · Fixed-offset growth',
    labels: ['Exp 1 S1 (AD)', 'Exp 2 S3 (=AD−.303)'],
    plots: [{
      caption: '0–84 h · =AD−0.303',
      rise: -82 * 0.303 / 11.5,
      lines: [
        `0,6.4 21.14,10.53 42.29,14.26 63.43,19.51 84.57,29.58 105.71,41.66 126.86,58.6 148,78.02`,
        `0,4.24 21.14,8.37 42.29,12.1 63.43,17.35 84.57,27.42 105.71,39.5 126.86,56.44 148,75.86`,
      ],
    }, {
      caption: '0–48 h · zoomed',
      rise: -82 * 0.303 / 4.0,
      lines: [
        `0,10.19 37,22.08 74,32.8 111,47.9 148,76.84`,
        `0,3.98 37,15.87 74,26.58 111,41.69 148,70.63`,
      ],
    }],
    operation: 'Apply live formula =AD−0.303 (AI14:AI21)',
    example: 'AI14=AD14-0.303 · AJ14:AL14=+0.101',
    result: '16/36 curves lock across 4 groups',
    detail: '32 formulas in 2g; 648 triplets in 2d–e',
  },

  // #9377 · PMC11849865 · pone.0317193.s001.xlsx (PLOS ONE 2025), sheet 'ROC-AUC'.
  // SHA-256: b617cd91e4491426bcda531f52774c4d01a02159f9646901588dee6250f18b79, 36 live subtraction formulas across rows 4–30 (27 FPR points, 0.05–1.00).
  // Three classifiers compute TPR points directly from rival models via live constant-offset formulas:
  // · KNN (Col J): 20/27 formulas =I7-0.05..=I26-0.05 (CatBoost − 0.05 across FPR 0.20–0.86).
  // · TPR-XGBoost (Col G): 9/27 formulas =D<r>-0.02 (SWI-BITR-Unet − 0.02 at R5, 9, 11, 13–15, 19–20, 22).
  // · TPR-RF (Col E): 7/27 formulas =J<r>-0.04 (KNN − 0.04 at R14–17, 24–26), chaining to CatBoost − 0.09.
  // Six of seven ROC curves also exhibit 22 impossible downward TPR drops (SWI-BITR-Unet 3, RF 5, SVM 0,
  // XGBoost 5, AdaBoost 1, CatBoost 4, KNN 4), and trapezoidal AUCs (0.6770–0.8704) fall 4.8–21.5 pp
  // below the text-reported AUCs (86.15%–91.85%).
  // · Plot 1: CatBoost (I) vs KNN (J) across all 27 FPR points (y −0.04..1.02), rise = −0.05 (−3.87 px);
  //   highlight marks the 20 consecutive formula-locked points (R7–R26, FPR 0.20–0.86).
  // · Plot 2: CatBoost (I) vs RF (E) across all 27 FPR points (y −0.04..1.02), rise = −0.09 (−6.96 px, via
  //   =J<r>-0.04 & =I<r>-0.05); highlight marks R14–R17 & R24–R26 (7 chained formula points).
  // Zero simplification.
  9377: {
    title: 'Fig. 7 · Formula-shifted ROC curves',
    labels: ['CatBoost (I)', 'KNN / RF (J, E)'],
    plots: [{
      caption: 'KNN = I−0.05 (20)',
      rise: -82 * 0.05 / 1.06,
      release: 'M23.37,37.91L26.48,47.96L31.16,54.15L38.95,55.7L45.18,57.25L49.85,62.66L54.53,61.11L59.2,60.34L65.43,63.43L70.11,61.89L74.78,62.66L81.01,63.43L85.68,61.11L90.36,68.85L95.03,69.62L101.26,70.4L105.94,71.17L112.17,71.94L118.4,72.72L126.19,73.49',
      lines: [
        `0,8.51 7.79,18.57 15.58,37.91 23.37,41.77 26.48,51.83 31.16,58.02 38.95,59.57 45.18,61.11 49.85,66.53
        54.53,64.98 59.2,64.21 65.43,67.3 70.11,65.75 74.78,66.53 81.01,67.3 85.68,64.98 90.36,72.72 95.03,73.49
        101.26,74.26 105.94,75.04 112.17,75.81 118.4,76.58 126.19,77.36 132.42,78.13 137.09,80.45 143.33,80.45 148,80.45`,
        `0,6.96 7.79,10.83 15.58,15.47 23.37,37.91 26.48,47.96 31.16,54.15 38.95,55.7 45.18,57.25 49.85,62.66
        54.53,61.11 59.2,60.34 65.43,63.43 70.11,61.89 74.78,62.66 81.01,63.43 85.68,61.11 90.36,68.85 95.03,69.62
        101.26,70.4 105.94,71.17 112.17,71.94 118.4,72.72 126.19,73.49 132.42,76.58 137.09,78.91 143.33,80.45 148,80.45`,
      ],
    }, {
      caption: 'RF = I−0.09 (7)',
      rise: -82 * 0.09 / 1.06,
      release: 'M59.2,57.25L65.43,60.34L70.11,58.79L74.78,59.57 M112.17,68.85L118.4,69.62L126.19,70.4',
      lines: [
        `0,8.51 7.79,18.57 15.58,37.91 23.37,41.77 26.48,51.83 31.16,58.02 38.95,59.57 45.18,61.11 49.85,66.53
        54.53,64.98 59.2,64.21 65.43,67.3 70.11,65.75 74.78,66.53 81.01,67.3 85.68,64.98 90.36,72.72 95.03,73.49
        101.26,74.26 105.94,75.04 112.17,75.81 118.4,76.58 126.19,77.36 132.42,78.13 137.09,80.45 143.33,80.45 148,80.45`,
        `0,6.96 7.79,38.68 15.58,41 23.37,47.96 26.48,56.47 31.16,57.25 38.95,68.85 45.18,68.85 49.85,67.3
        54.53,61.11 59.2,57.25 65.43,60.34 70.11,58.79 74.78,59.57 81.01,72.72 85.68,72.72 90.36,72.72 95.03,72.72
        101.26,61.11 105.94,66.53 112.17,68.85 118.4,69.62 126.19,70.4 132.42,76.58 137.09,77.36 143.33,80.45 148,80.45`,
      ],
    }],
    operation: 'Subtract 0.05 (KNN) & 0.09 (RF=J−0.04)',
    example: 'J7=I7-0.05 · E14=J14-0.04 · G5=D5-0.02',
    result: '36 formula pts (KNN 20, XGB 9, RF 7)',
    detail: '22 impossible TPR drops across 6/7 curves',
  },
}

export const critBespoke7Recordings: typeof recordings = {
  // #5446 · PMC10097419 · elife-82649-fig1-data1.xlsx & elife-82649-fig4-data1.xlsx (eLife 2023).
  // fig1-data1 SHA-256: 6216754c6bedb78685dea0bcf16fafa9c7bc5ee413480376d09b016d0aaf96bc, 0 formulas.
  // fig4-data1 SHA-256: f089c2ae3173c5a037ad06affcd90527649b215375a83127bf1cb1d52ff0aa73, 0 formulas.
  // Undisclosed exact copying across NB124-injected mice (Fig. 1) and chronic DMH minipump mice (Fig. 4):
  // · Daily food intake (Fig. 1G vs Fig. 4E, Days 0–14): Lepr KO mice 1–4 match 60/60 readings verbatim;
  //   Control mice 1–4 match 59/60 verbatim (M1, M3, M4 = 45/45; M2 = 14/15, only Day 13: 4 vs 3.83 g),
  //   while corresponding body weights (Fig. 1H vs Fig. 4F, mice 1–4) share 0/120 exact matches.
  // · Glucose tolerance (Fig. 1I vs Fig. 4G, 0–120 min): Control M1–5 match 20/25 (1 edit/mouse) and
  //   Lepr KO M1–4 match 15/20 (5 asterisk-flagged cells in 1I replaced by clean integers in 4G); within
  //   Fig. 4G itself, Control+Bic (DMH) M1–4 match vehicle Control M1–4 on all 20/20 readings verbatim.
  // Zero simplification (all 60 + 45 + 20 = 125 verbatim matched readings stored directly).
  5446: pairedLines(
    'Figs. 1 vs 4 · Food intake & GTT copies',
    '119/120 FI + 20/20 4G GTT exact (BW 0/120)',
    [
      ['1G · Lepr KO M1–4', '4E · Lepr KO (60)'],
      ['1G · Ctrl M1,3,4', '4E · Ctrl (45/45)'],
      ['4G · Ctrl M1–4', '4G · +Bic (20/20)'],
    ],
    [
      [
        3.81, 3.5, 3.97, 3.92, 4.69, 4.33, 4.44, 5.22, 4.64, 5.36,
        5.22, 4.78, 5.06, 5.36, 6.36, 2.78, 4.11, 4.19, 4.14, 4.83,
        4.83, 4.83, 5.81, 5.64, 5.5, 6.11, 5.64, 4.86, 5.94, 6.42,
        3.08, 3.08, 3.64, 3.81, 4.28, 4.28, 4.97, 4.69, 4.86, 5.17,
        5.33, 4.86, 5.81, 5.17, 5.33, 2.78, 3.31, 3.97, 3.81, 4.94,
        4.94, 4.97, 5.64, 5.33, 5.5, 5.5, 5.17, 5.17, 5.03, 6.58,
      ],
      [
        3.08, 3.72, 3.97, 3.81, 4.22, 3.92, 3.81, 3.39, 4.03, 3.72,
        3.5, 3.5, 3.81, 3.92, 3.81, 3.61, 3.61, 4.19, 3.92, 4.03,
        3.78, 3.81, 3.72, 3.72, 3.92, 3.5, 3.81, 3.81, 3.61, 3.72,
        3.19, 3.72, 3.86, 4.03, 4, 3.56, 4.17, 3.5, 3.72, 3.81,
        3.72, 3.19, 3.39, 4.11, 3.5,
      ],
      [
        121, 257, 296, 188, 166, 121, 252, 318, 176, 138,
        126, 229, 267, 195, 133, 144, 249, 289, 171, 155,
      ],
    ],
  ),

  // #5494 · PMC9840614 · 41467_2023_35786_MOESM4_ESM.xlsx (Nat Commun 2023).
  // SHA-256: 21f8b3234cf747d1c15016340b388be50d32d9ffe294b738241948a60100e015, sheets 'Figure 7b' (10 µM A1N) & 'Figure 7g' (30 µM A1N), 0 formulas.
  // In Fig. 7g (n = 28/group), 24 of 28 WT slopes and 24 of 28 Hom slopes reproduce cells #1 and #3–#25
  // from Fig. 7b verbatim to 6 decimal places (max |diff| = 0; cell #2 omitted: WT 0.006085, Hom 0.046069).
  // Hom keeps all 24 copied cells contiguously at #1–#24 (4 new cells at #25–#28); WT preserves exact
  // order with 4 inserted cells at #11, #18, #20, #27. Het shares 0/28 with 7b Het (note: 4/28 Het values
  // in 7g match 7b WT cells #29, #32, #33, #34). Zero simplification (all 48 shared slopes verbatim).
  5494: pairedLines(
    'Fig. 7b vs 7g · Ca²⁺ slopes (10 vs 30 µM)',
    '24/28 WT & 24/28 Hom exact (Het 0/28)',
    [
      ['7b · WT #1, #3–25', '7g · WT (24/28)'],
      ['7b · Hom #1, #3–25', '7g · Hom (24/28)'],
    ],
    [
      [
        0.008238, 0.003673, 0.002188, 0.003909, 0.006295, 0.00541, 0.008459, 0.005716,
        0.008306, 0.002975, 0.009577, 0.011259, 0.007, 0.008859, 0.007097, 0.012333,
        0.003729, 0.014205, 0.00775, 0.003928, 0.007565, 0.006938, 0.007234, 0.010053,
      ],
      [
        0.014956, 0.019918, 0.007905, 0.016531, 0.022265, 0.010016, 0.010042, 0.032515,
        0.019458, 0.030038, 0.022788, 0.02631, 0.022419, 0.016825, 0.006172, 0.010814,
        0.012565, 0.012308, 0.017147, 0.021176, 0.0143, 0.012694, 0.024484, 0.03175,
      ],
    ],
  ),

  // #6394 · PMC12559222 · 41467_2025_64498_MOESM6_ESM.xlsx (Nat Commun 2025), sheet 'Figure 5d'.
  // SHA-256: c5408a3b336b0750aa4e4d30e4a24f090dfe95e96d4b84a6df30cf4f06138b0c, 0 formulas, 359 paired readings (rows 3–361, 0.02–149.46 s).
  // Middle finger (Col F) minus Index finger (Col D) stays exact constant across four runs totaling
  // 144 readings while every reading within each run fluctuates (spans 0.073–0.179 pp):
  // · R3–39 (n = 37, 0.02–14.96 s): F − D = +10.00000 pp (max residual 0.00e+00)
  // · R112–146 (n = 35, 45.14–59.87 s): F − D = +7.50000 pp (max residual 0.00e+00)
  // · R183–218 (n = 36, 75.07–89.86 s): F − D = +10.00000 pp (max residual 3.55e−15)
  // · R326–361 (n = 36, 134.78–149.46 s): F − D = +12.70000 pp (max residual 3.55e−15)
  // Zero simplification (all 144 exact Index readings across the 4 constant-offset runs).
  6394: pairedLines(
    'Fig. 5d · Index vs Middle finger (4 runs)',
    '144 readings lock at 10, 7.5, 10, 12.7 pp',
    [
      ['R3–39 · Index', 'Middle − 10.0 pp'],
      ['R112–146 · Index', 'Middle − 7.5 pp'],
      ['R183–218 · Index', 'Middle − 10.0 pp'],
      ['R326–361 · Index', 'Middle − 12.7 pp'],
    ],
    [
      [
        20.13938, 20.14892, 20.08977, 20.02882, 19.99266, 20.02327, 20.0575, 20.08514,
        20.10966, 20.1252, 20.13126, 20.13056, 20.12404, 20.12029, 20.12768, 20.12226,
        20.12071, 20.11845, 20.11969, 20.12867, 20.14905, 20.17147, 20.08222, 20.1035,
        20.13474, 20.14507, 20.08609, 20.09245, 20.14036, 20.15778, 20.11237, 20.087,
        20.146, 20.1658, 20.1083, 20.10008, 20.15493,
      ],
      [
        22.63722, 22.66531, 22.5383, 22.61325, 22.64853, 22.65994, 22.56442, 22.58644,
        22.60854, 22.62187, 22.6265, 22.62402, 22.6245, 22.61852, 22.61581, 22.61095,
        22.61283, 22.61105, 22.6076, 22.60962, 22.6082, 22.61023, 22.62008, 22.62964,
        22.67122, 22.61312, 22.60307, 22.60723, 22.62361, 22.63342, 22.5829, 22.59882,
        22.60787, 22.61814, 22.633,
      ],
      [
        22.63112, 22.57636, 22.56632, 22.57713, 22.59073, 22.62206, 22.56226, 22.57146,
        22.58091, 22.59181, 22.64099, 22.55823, 22.57301, 22.58141, 22.59292, 22.62997,
        22.58272, 22.56998, 22.57541, 22.59286, 22.63179, 22.56537, 22.56376, 22.57328,
        22.57981, 22.63157, 22.55844, 22.56472, 22.57847, 22.59111, 22.63176, 22.56194,
        22.57156, 22.58482, 22.59121, 22.62177,
      ],
      [
        20.09268, 20.08789, 20.09022, 20.08604, 20.08902, 20.08187, 20.08329, 20.08081,
        20.08315, 20.0803, 20.07626, 20.07524, 20.07448, 20.06738, 20.05876, 20.04199,
        20.03116, 20.03139, 20.04021, 20.03445, 20.0426, 20.05156, 20.06863, 20.05525,
        20.02907, 20.03675, 20.04248, 20.04015, 20.04159, 20.04345, 20.04389, 20.04608,
        20.04383, 20.03895, 20.0325, 20.01963,
      ],
    ],
  ),

  // #7592 · PMC4139111 · 41593_2014_BFnn3681_MOESM3_ESM.xlsx (Nat Neurosci 2014), sheet 'Fig.2'.
  // SHA-256: 4d1507cdbe6881236dc81aa844d2be4a6d959262ace3a61e0aa7d1ca0aa71a82, 0 formulas.
  // Peak EPSC current amplitudes (Fig. 2b, Cols A–I, nA) and fast release fractions (Fig. 2f upper,
  // Cols AE–AM, dimensionless) share identical trailing digits (exact 0.1-multiple differences, so
  // v mod 0.1 matches to 0.00e+00) across 51 paired entries in three mutant groups:
  // · 1xPro (Cols H & AL): 22/33 exact mod-0.1 matches (15 identical + 7 exact 0.1-multiples; the other
  //   11/33 also share 4–6 trailing digits via manual leading-digit edits, e.g. 2.21462 -> 0.861462).
  // · 1xGly (Cols F & AJ): 16/35 exact mod-0.1 matches (9 identical + 7 exact 0.1-multiples).
  // · 2xGly (Cols G & AK): 13/36 exact mod-0.1 matches (3 identical + 10 exact 0.1-multiples).
  // All six remaining groups (WT, KO, 0.5xWT, 2xWT, 3xWT, 2xPro; n = 223 cells) have 0 identical and
  // 0 exact 0.1-multiple pairs. Zero simplification (all 51 exact mod-0.1 tails stored verbatim).
  7592: pairedLines(
    'Fig. 2b vs 2f · Shared digits (mod 0.1)',
    '51 exact mod-0.1 pairs (6 ctrl: 0/223)',
    [
      ['1xPro · 2b (nA)', '2f mod 0.1 (22/33)'],
      ['1xGly · 2b (nA)', '2f mod 0.1 (16/35)'],
      ['2xGly · 2b (nA)', '2f mod 0.1 (13/36)'],
    ],
    [
      [
        0.07052, 0.08729, 0.036324, 0.015722, 0.070516, 0.043169, 0.070473, 0.095665,
        0.093705, 0.026873, 0.061891, 0.068177, 0.021684, 0.023981, 0.044019, 0.020812,
        0.077127, 0.022739, 0.058166, 0.083188, 0.038633, 0.05836,
      ],
      [
        0.03982, 0.03664, 0.06143, 0.052681, 0.078327, 0.027921, 0.06891, 0.034791,
        0.053355, 0.05086, 0.063439, 0.037866, 0.026368, 0.003456, 0.001686, 0.053321,
      ],
      [
        0.03761, 0.09285, 0.031823, 0.035474, 0.069812, 0.069669, 0.035318, 0.038448,
        0.01869, 0.024115, 0.025578, 0.07037, 0.018018,
      ],
    ],
  ),
}
