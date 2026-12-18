export const offsetsCatalog: Record<number, string> = {
  4643: 'PMC6981167',
  4711: 'PMC10696095',
  4721: 'PMC7271128',
  4724: 'PMC10896730',
  4729: 'PMC11166998',
  4730: 'PMC11445535',
  4732: 'PMC12408370',
  4733: 'PMC13052164',
  4741: 'PMC12056112',
  4744: 'PMC13128974',
  4745: 'PMC12402260',
  4746: 'PMC12218581',
  4750: 'PMC13077005',
  4773: 'PMC12475247',
  4791: 'PMC10576099',
  4792: 'PMC9170717',
  4803: 'PMC9170717',
  4980: 'PMC9652403',
  4998: 'PMC11724979',
  5001: 'PMC11790884',
  5009: 'PMC10954637',
  5017: 'PMID34140678',
  5155: 'PMC11392818',
  8813: 'PMID29593330',
  9290: 'PMID36813966',
  9349: 'PMID33664496',
}

type OffsetExample = {
  title: string
  source: string
  colA: string
  colB: string
  shiftUnit?: string
  rows: [a: string, b: string, delta: string, sharedTail: string][]
  matched: number
  total: number
  result: string
  scope: string
}

type ChannelControls = {
  controls: [orai1: number, orai2: number, orai3: number, ...stim2: [] | [number]][]
}

const examples: Record<number, OffsetExample | ChannelControls> = {
  // #4643 PMC6981167, 41467_2019_14186_MOESM3_ESM.xlsx, “Fig S4d”.
  // Gapdh M19:M27 vs M43:M51. The first three shifts miss +1 by < 1e-13.
  // M22:M25 vs M46:M49 shown to six decimals, from the six exact pairs.
  4643: {
    title: 'Gapdh qPCR · cycles', source: 'Suppl. Fig. 4d',
    colA: 'Experiment 1', colB: 'Experiment 3', shiftUnit: 'cycles',
    rows: [
      ['17.761623', '18.761623', '+1', '.761623'],
      ['17.610294', '18.610294', '+1', '.610294'],
      ['17.708874', '18.708874', '+1', '.708874'],
      ['17.811606', '18.811606', '+1', '.811606'],
    ],
    matched: 6, total: 9,
    result: 'pairs differ by exactly 1 cycle',
    scope: 'All 9 shifts round to +1 at the 6 decimals shown.',
  },
  // #4711 PMC10696095, 41467_2023_43705_MOESM6_ESM.xlsx, “Suppl Fig 6 ”.
  // Shoot tip B5:C12 (h) and CLV3 domain E5:F12 (i). Every within-row
  // difference is a multiple of 10 µm². E5:F7 and E12:F12 shown.
  4711: {
    title: 'CLV3 area · µm²', source: 'Suppl. Fig. 6h–i',
    colA: 'Wild type', colB: 'CLV3::NOA1', shiftUnit: 'µm²',
    rows: [
      ['437.664', '437.664', '0', '.664'],
      ['508.792', '458.792', '−50', '.792'],
      ['545.408', '445.408', '−100', '.408'],
      ['461.736', '341.736', '−120', '.736'],
    ],
    matched: 8, total: 8,
    result: 'rows share decimal endings',
    scope: 'Both shoot tip areas share those digits in all 8 rows.',
  },
  // #4721 PMC7271128, 41467_2020_16629_MOESM4_ESM.xlsx, “Figure 2c” and
  // “Figure 3g” B6:B13 (B6:B9 shown). Mouse vs rat, rows 6:10 in both:
  // “Figure 7c” vs “Suppl Figure 7b” B:D, “Figure 7d” and “Figure 7e”
  // vs “Suppl Figure 7c” and “Suppl Figure 7d” B:E, respectively.
  4721: {
    title: 'Binding · fmol/mg', source: 'Figs. 2c and 3g',
    colA: 'α4β2', colB: 'α4β2 + NACHO', shiftUnit: 'fmol/mg',
    rows: [
      ['49.6535', '149.6535', '+100', '.6535'],
      ['43.5848', '243.5848', '+200', '.5848'],
      ['37.584', '187.584', '+150', '.584'],
      ['31.9296', '151.9296', '+120', '.9296'],
    ],
    matched: 8, total: 8,
    result: 'pairs share decimal endings',
    scope: '11 mouse–rat series pairs also share all 5 endings.',
  },
  // #4724 PMC10896730, 42255_2023_956_MOESM9_ESM.xlsx, “Source data - Ext. Data Fig. 2”.
  // C45:D48 shown, B45:E53 checked. C, D and E agree after the decimal
  // in every row at source precision. B (control) never shares that tail.
  4724: {
    title: 'MitoSOX · % of control', source: 'Ext. Data Fig. 2j',
    colA: 'ETFDH-ko', colB: 'ETF-ko',
    rows: [
      ['201.941748', '204.941748', '+3', '.941748'],
      ['197.572816', '220.572816', '+23', '.572816'],
      ['203.398058', '206.398058', '+3', '.398058'],
      ['244.53125', '247.53125', '+3', '.53125'],
    ],
    matched: 9, total: 9,
    result: 'rows share decimal endings',
    scope: 'Triple-ko matches in all 9 rows, control in none.',
  },
  // #4729 PMC11166998, 41467_2024_49315_MOESM4_ESM.xlsx.
  // “Figure1” K28:K37 vs M28:M37 (rows 32–35 shown, both non-diabetic).
  // “Figure3” B26:B35 vs E26:E35 (control vs diabetic knockout).
  // 4 Msx2 and 6 TUNEL pairs match in full. All other shifts are exact.
  4729: {
    title: 'Msx2 · % of area', source: 'Fig. 1i · Non-diabetic mice',
    colA: 'NF flox/flox', colB: 'NF SM-KO',
    rows: [
      ['7.3555', '5.3555', '−2', '.3555'],
      ['11.4535', '11.4535', '0', '.4535'],
      ['13.454', '4.454', '−9', '.454'],
      ['15.3434', '13.3434', '−2', '.3434'],
    ],
    matched: 10, total: 10,
    result: 'pairs share decimal endings',
    scope: 'All 10 TUNEL pairs in Fig. 3f also share endings.',
  },
  // #4730 PMC11445535, 41467_2024_52888_MOESM11_ESM.xlsx, “Fig. 2”.
  // GSC21 E50:G61 vs E64:G75, 3 replicates at 12 matching times in A.
  // F57:F60 vs F71:F74 shown, including one of the 12 identical pairs.
  4730: {
    title: 'GSC21 ECAR · mpH/min', source: 'Fig. 2d',
    colA: 'siHEXB #1', colB: 'Gal-P 50 µM', shiftUnit: 'mpH/min',
    rows: [
      ['85.429028', '110.429028', '+25', '.429028'],
      ['92.390025', '98.390025', '+6', '.390025'],
      ['20.095543', '20.095543', '0', '.095543'],
      ['24.344182', '28.344182', '+4', '.344182'],
    ],
    matched: 36, total: 36,
    result: 'pairs share decimal endings',
    scope: '12 pairs match in full across the 3 replicates.',
  },
  // #4732 PMC12408370, 41564_2025_2096_MOESM7_ESM.xlsx, “Figure 3C”.
  // S23:S32 vs S87:S96 (rows 23, 25, 30, 32 shown to six decimals).
  // Shifts round to +10, +10, +8, +8, +7, +5, +5, +4, +5, +6.
  // K23:K32 vs K87:K96 match exactly except for K23 vs K87.
  4732: {
    title: 'qPCR Ct · cycles', source: 'Fig. 3c · Replicate 3',
    colA: 'Peroxide', colB: 'pH 4.5', shiftUnit: 'cycles',
    rows: [
      ['24.685040', '34.685040', '+10', '.685040'],
      ['21.955528', '29.955528', '+8', '.955528'],
      ['20.070026', '24.070026', '+4', '.070026'],
      ['25.449018', '31.449018', '+6', '.449018'],
    ],
    matched: 10, total: 10,
    result: 'shifts are whole cycles ±4.6 × 10⁻¹⁴',
    scope: 'In replicate 2, the last 9 of 10 pairs match exactly.',
  },
  // #4733 PMC13052164, 42255_2026_1491_MOESM4_ESM.xlsx, “Extended Data Fig 1”.
  // A: C3:C14 vs C18:C29 (high-fat diet) and E3:E7 vs E18:E22 (chow).
  // C5, C8, E5, E7 and their week 18 counterparts shown to six decimals.
  // Maximum distance to an integer is 2.2e-15. Controls B3:B14 vs B18:B29,
  // D3:D7 vs D18:D22 and F3:G7 vs F18:G22 are identical.
  // L: BAT G1398:I1415 and O1398:Q1415 vs iWAT F1419:H1436 and L1419:N1436.
  4733: {
    title: 'AAV-Irisin · ng/mL', source: 'Ext. Data Fig. 1A',
    colA: 'Week 8', colB: 'Week 18', shiftUnit: 'ng/mL',
    rows: [
      ['10.641030', '10.641030', '0', '.641030'],
      ['21.256410', '11.256410', '−10', '.256410'],
      ['3.769231', '23.769231', '+20', '.769231'],
      ['3.000000', '33.000000', '+30', '.000000'],
    ],
    matched: 17, total: 17,
    result: 'pairs share all 6 decimal places',
    scope: '27/27 controls, 94/108 BAT–iWAT pairs identical.',
  },
  // #4741 PMC12056112, 41467_2025_59522_MOESM8_ESM.xlsx, “Fig 5f”.
  // H66:H85 vs H87:H106, rows 66, 75, 79, 85 and their counterparts shown.
  // H100 − H79 is 3e−15 below +5 in the XML. All other shifts are exact.
  4741: {
    title: 'Tomato stem growth · %', source: 'Fig. 5f · 25 °C',
    colA: '10 µM NAA', colB: '100 µM NAA', shiftUnit: 'percentage points',
    rows: [
      ['35.22', '37.22', '+2', '.22'],
      ['35.67', '41.67', '+6', '.67'],
      ['36.70', '41.70', '+5', '.70'],
      ['36.89', '41.89', '+5', '.89'],
    ],
    matched: 20, total: 20,
    result: 'pairs share both decimal digits',
    scope: 'NIL-TSP4XHS072 · Shifts of 1–6 percentage points.',
  },
  // #4744 PMC13128974, 41467_2026_70596_MOESM7_ESM.xlsx, “Sheet1”.
  // R113A I2:I17 vs R2:R17 (rows 2, 3, 11, 17 shown). CA4 wild type
  // F2:F26 vs SLAC1 alone M6:M30 crosses conditions and starts 4 rows later.
  // Other shifts are partial: +40 in 22/25 E2:E26 values found in N2:N28,
  // −50 in 11/13 H2:H14 vs Q2:Q14. G2:G14 vs P2:P14 and J2:J11 vs S2:S11
  // have 11 and 8 identical pairs respectively. Suppl. Fig. 8 chloride M232:M241 vs
  // P232:P241 shares all 10 endings at four decimals, 4 pairs identical.
  4744: {
    title: 'R113A lifetime · ps', source: 'Fig. 3b · CO₂',
    colA: '0 µbar', colB: '400 µbar', shiftUnit: 'ps',
    rows: [
      ['2884.3579', '2604.3579', '−280', '.3579'],
      ['2888.3855', '2608.3855', '−280', '.3855'],
      ['2911.9238', '2631.9238', '−280', '.9238'],
      ['2977.8547', '2697.8547', '−280', '.8547'],
    ],
    matched: 16, total: 16,
    result: 'lifetimes fall by exactly 280 ps',
    scope: 'Wild-type CA4 to SLAC1 alone · 25/25 drop 50 ps.',
  },
  // #4745 PMC12402260, 41467_2025_63256_MOESM7_ESM.xlsx, “Figure 5J”.
  // Bortezomib E:F rows 4–10, 15–21, 26–32 and 37–43, excluding the
  // four 100% baselines. E26:F29 shown. g4 D15:F21 vs g11 D26:F32.
  // All shifts are within 8e−15 of whole points in the workbook XML.
  4745: {
    title: 'Bortezomib · viability %', source: 'Fig. 5j · g11 shown',
    colA: 'Replicate 2', colB: 'Replicate 3', shiftUnit: 'percentage points',
    rows: [
      ['88.93933', '86.93933', '−2', '.93933'],
      ['61.70037', '50.70037', '−11', '.70037'],
      ['33.14073', '45.14073', '+12', '.14073'],
      ['25.44366', '32.44366', '+7', '.44366'],
    ],
    matched: 28, total: 28,
    result: 'pairs share all 5 decimal places',
    scope: '4 groups × 7 doses · g4 and g11 share 21/21 endings.',
  },
  // #4746 PMC12218581, 41467_2025_60921_MOESM3_ESM.xlsx, “Figure5”.
  // RML2016.10A vs B: D4:D23 vs D28:D47 (N=10), K4:K23 vs K28:K47
  // (N=20). D9 vs D33 is the only miss (22.67 vs 20.31). K13:K23 vs
  // K37:K47 shift by −16 at two decimals. Rows 13, 14, 15, 23 shown.
  // All 80 vertices in Fig. 5a,b,e,f fit within 0.013 PDF point on page 5.
  4746: {
    title: 'TcssAMR80 accuracy · %', source: 'Fig. 5 · N=20 shown',
    colA: 'RML2016.10A', colB: 'RML2016.10B', shiftUnit: 'percentage points',
    rows: [
      ['53.84', '37.84', '−16', '.84'],
      ['54.58', '38.58', '−16', '.58'],
      ['56.97', '40.97', '−16', '.97'],
      ['60.17', '44.17', '−16', '.17'],
    ],
    matched: 39, total: 40,
    result: 'pairs share both decimal digits',
    scope: 'N=10 misses at −10 dB. Last 11 at N=20 drop by 16.',
  },
  // #4750 PMC13077005, 41467_2026_71769_MOESM11_ESM.xlsx, “SI Fig 2”.
  // E3:E12, N3:N12, V3:V12 and AD3:AD7. Empty vector at −100 mV, pA/pF.
  // AD8:AD12 are blank. All 25 differences from E are integers at four decimals.
  4750: {
    controls: [
      [-58.9055, -10.9055, -5.9055, -10.9055],
      [-50.0316, -5.0316, -5.0316, -12.0316],
      [-41.5076, -4.5076, -8.5076, -7.5076],
      [-80.8951, -8.8951, -8.8951, -8.8951],
      [-62.1595, -10.1595, -2.1595, -9.1595],
      [-53.4853, -5.4853, -5.4853],
      [-41.5438, -4.5438, -4.5438],
      [-50.6888, -5.6888, -10.6888],
      [-60.6998, -6.6998, -10.6998],
      [-69.5395, -6.5395, -6.5395],
    ],
  },
  // #4773 PMC12475247, 41467_2025_63318_MOESM5_ESM.xlsx, “Figure 1b”.
  // 30 s C3:C200 vs 240 s G3:G200 (100.44–290.39 cm⁻¹): 195 of 198 rows differ
  // by integers (185 identical, 10 shifted by −2, −1 or +2). Rows 127, 135, 139,
  // 181 shown. Near 525 cm⁻¹, E429:E469, F430:F470 and G429:G469 share 41 exact values.
  4773: {
    title: 'Raman signal · a.u.', source: 'Fig. 1b · 100–290 cm⁻¹',
    colA: '30 s', colB: '240 s', shiftUnit: 'a.u.',
    rows: [
      ['−4.54641', '−4.54641', '0', '.54641'],
      ['−14.45816', '−16.45816', '−2', '.45816'],
      ['−17.54662', '−15.54662', '+2', '.54662'],
      ['−16.54415', '−17.54415', '−1', '.54415'],
    ],
    matched: 195, total: 198,
    result: 'points share all 5 decimals',
    scope: '185 exact · 41-pt match near 525 cm⁻¹ (120–240 s).',
  },
  // #4791 PMC10576099, 41467_2023_42341_MOESM7_ESM.zip (432141_2_supp_8119989_s1443x.xlsx).
  // “Figure 7A” Cyto. C12:C19, C32:C41, C52:C61 vs “Figure 7D,E” D8:D15, D50:D59,
  // D64:D73: 28 paired rows in three stretches (8, 10, 10) differ by exact integers
  // (plus 2 more in PS, C20:C21 vs D6:D7). OS rows 52–54 and 61 vs 64–66 and 73 shown.
  4791: {
    title: 'YAP cytoplasm · a.u.', source: 'Figs. 7A, 7D · OS',
    colA: '7A · OS', colB: '7D · siYWHAE', shiftUnit: 'a.u.',
    rows: [
      ['751.142702', '611.142702', '−140', '.142702'],
      ['600.677', '600.677', '0', '.677'],
      ['530.211295', '550.211295', '+20', '.211295'],
      ['716.951384', '516.951384', '−200', '.951384'],
    ],
    matched: 28, total: 28,
    result: 'paired rows share decimals',
    scope: '3 stretches (8, 10, 10) · Nuclear & total linked.',
  },
  // #4792 PMC9170717, 41467_2022_30868_MOESM3_ESM.xlsx, “Figure 2e” vs “Figure 3h”.
  // High-fat diet controls B4:AD10 (even cols, 15 weeks × 7 rats): 98 of 105 pairs
  // differ by integers within 1e−10 (44 identical), vs 2/105 treated; high-salt 2f/3i
  // matches 77/91. Week 10 (V4:V7) shown rounded to six decimals.
  4792: {
    title: 'HFD pressure · mmHg', source: 'Figs. 2e, 3h · Week 10',
    colA: 'Sham (2e)', colB: 'Saline (3h)', shiftUnit: 'mmHg',
    rows: [
      ['159.111111', '147.111111', '−12', '.111111'],
      ['136.923077', '116.923077', '−20', '.923077'],
      ['120.153846', '156.153846', '+36', '.153846'],
      ['165.166667', '140.166667', '−25', '.166667'],
    ],
    matched: 98, total: 105,
    result: 'control pairs share decimals',
    scope: '44 exact · Treated 2/105 · High-salt 2f/3i 77/91.',
  },
  // #4803 PMC9170717, 41467_2022_30868_MOESM3_ESM.xlsx, “Figure 2c” vs “Figure 3g”.
  // SHR controls B4:AF9 (even cols, 16 weeks × 6 rats): 61 of 88 non-integer pairs
  // differ by integers within 1e−8 (17 identical, 44 shifted −33 to +15 mmHg), vs
  // 0/84 treated. Week 2 (F4, F5, F7, F9) shown rounded to six decimals.
  4803: {
    title: 'SHR pressure · mmHg', source: 'Figs. 2c, 3g · Week 2',
    colA: 'Sham (2c)', colB: 'Saline (3g)', shiftUnit: 'mmHg',
    rows: [
      ['162.714286', '155.714286', '−7', '.714286'],
      ['178.916667', '173.916667', '−5', '.916667'],
      ['154.461538', '159.461538', '+5', '.461538'],
      ['161.055556', '160.055556', '−1', '.055556'],
    ],
    matched: 61, total: 88,
    result: 'control pairs share decimals',
    scope: '17 exact, 44 shifted · 0/84 treated pairs match.',
  },
  // #4980 PMC9652403, 41467_2022_34462_MOESM4_ESM.xlsx, “Figure 5a” D:F vs
  // “Figure 5b” C:E across ARNGs, NGs, Free and RNGs (72/108 pairs within
  // 1e-9 of integers, including 4 equal readings). RNGs E59:E62 vs D60:D63 shown.
  4980: {
    title: 'Blood levels · % ID/g', source: 'Figs. 5a–b · RNGs',
    colA: 'TMZ (Fig. 5a)', colB: 'ICG (Fig. 5b)', shiftUnit: '% ID/g',
    rows: [
      ['35.4430004', '46.4430004', '+11', '.4430004'],
      ['33.50074654', '54.50074654', '+21', '.50074654'],
      ['34.89296158', '34.89296158', '0', '.89296158'],
      ['23.7957782', '27.7957782', '+4', '.7957782'],
    ],
    matched: 72, total: 108,
    result: 'pairs share decimal endings',
    scope: 'RNGs 29/30, NGs 18/30, ARNGs 15/30, Free 10/18.',
  },
  // #4998 PMC11724979, 41467_2025_55815_MOESM4_ESM.xlsx, “Fig. 3c” (unlabelled
  // device tables matching Figs. 3d–g). Fill factor N1:N20 vs O1:O20 differs by
  // exact integers in 17 of 20 rows (4 ties, 13 shifts −4 to −1). Rows 1, 2, 7, 8
  // shown. Jsc cols F and G also shift E by +0.02 (15/20) and +0.01 (14/20).
  4998: {
    title: 'Fill factor · %', source: 'Fig. 3d–g · Sheet Fig. 3c',
    colA: 'Column N', colB: 'Column O', shiftUnit: 'percentage points',
    rows: [
      ['82.91539', '81.91539', '−1', '.91539'],
      ['83.28801', '80.28801', '−3', '.28801'],
      ['82.49626', '78.49626', '−4', '.49626'],
      ['81.19735', '81.19735', '0', '.19735'],
    ],
    matched: 17, total: 20,
    result: 'devices share decimals',
    scope: '4 ties · Jsc cols F, G shift +0.02 and +0.01.',
  },
  // #5001 PMC11790884, 41467_2025_56498_MOESM7_ESM.xlsx, “Fig.9”.
  // Non-responder tumor PD-L1 RNA K6:K31 vs stool DHA C46:C71: 19 of 26 pairs share
  // all stored decimals (12 identical, 7 shifted −5 to +10; K6/C46 misses +8 by 4e−6).
  // K7, K10, K17, K25 vs C47, C50, C57, C65 shown. 61/61 stains equal 4× RNA within 5e−6.
  5001: {
    title: 'PD-L1 RNA vs DHA', source: 'Figs. 9b, 9f · Non-resp',
    colA: 'Tumor RNA', colB: 'Stool DHA', shiftUnit: 'units',
    rows: [
      ['13.51863', '13.51863', '0', '.51863'],
      ['13.59448', '21.59448', '+8', '.59448'],
      ['5.613784', '3.613784', '−2', '.613784'],
      ['6.82759', '16.82759', '+10', '.82759'],
    ],
    matched: 19, total: 26,
    result: 'pairs share decimal endings',
    scope: '12 exact, 7 shifted · 61/61 stains are 4× RNA.',
  },
  // #5009 PMC10954637, 41467_2024_46883_MOESM3_ESM.xlsx, “Fig.6a”.
  // Specific capacity B3:B64 (PVFH-PVCA) vs D3:D64 (CLE): all 62 early cycles differ
  // by exact integers (+12 in 35 cycles including 1–29, +10 in 3, +9 in 15, +8 in 7,
  // +7 in 2); 0 of 338 cycles match after cycle 62. Cycles 1, 25 (peak), 30, 41 shown.
  5009: {
    title: 'Capacity · mAh/g', source: 'Fig. 6a · Cycles 1–62',
    colA: 'Polymer', colB: 'Liquid', shiftUnit: 'mAh/g',
    rows: [
      ['163.85179', '175.85179', '+12', '.85179'],
      ['223.09572', '235.09572', '+12', '.09572'],
      ['221.99802', '230.99802', '+9', '.99802'],
      ['220.14129', '228.14129', '+8', '.14129'],
    ],
    matched: 62, total: 62,
    result: 'early cycles share decimals',
    scope: 'Shifts +7 to +12 in cycles 1–62 · 0/338 after.',
  },
  // #5017 PMID34140678, 41590_2021_939_MOESM9_ESM.xlsx, “f”.
  // D3:D83 equals D84:D164 in order (81 RGS1 values); E84:E164 minus E3:E83
  // are exact integers from −12 to +6 (75 nonzero, 6 equal). Rows 3, 4, 38, 83
  // vs 84, 85, 119, 164 shown.
  5017: {
    title: 'TI-TH1 infiltration', source: 'Fig. 2f · right',
    colA: 'Rows 3–83', colB: 'Rows 84–164', shiftUnit: 'counts',
    rows: [
      ['4.07', '2.07', '−2', '.07'],
      ['4.83', '3.83', '−1', '.83'],
      ['8.61', '14.61', '+6', '.61'],
      ['21.14', '9.14', '−12', '.14'],
    ],
    matched: 81, total: 81,
    result: 'pairs share both decimal digits',
    scope: 'Paired RGS1 repeats in order · Shifts −12 to +6.',
  },
  // #5155 PMC11392818, 41556_2024_1473_MOESM11_ESM.xlsx, “Sheet29” and “Sheet37”.
  // 5-FU survival: sh-cGAS-2 Y22:Y27 (Fig. 4f) vs sh-Src AI4:AI9 (Fig. 4h) differ by
  // −1, −2, −3, −30, −30, −30 points across all 6 nonzero doses, agreeing across all
  // 11–13 stored decimals; Y22:Y27 repeats in Sheet37 R13:R18 (ED Fig. 9g). First 4
  // doses shown rounded to eight decimals.
  5155: {
    title: '5-FU survival · %', source: 'Figs. 4f, 4h · Rep. 1',
    colA: 'sh-cGAS-2', colB: 'sh-Src', shiftUnit: 'percentage points',
    rows: [
      ['99.81704838', '98.81704838', '−1', '.81704838'],
      ['94.21212644', '92.21212644', '−2', '.21212644'],
      ['90.34098669', '87.34098669', '−3', '.34098669'],
      ['81.77293129', '51.77293129', '−30', '.77293129'],
    ],
    matched: 6, total: 6,
    result: 'doses share decimal endings',
    scope: '11+ decimals match · Repeats in Ext. Data Fig. 9g.',
  },
  // #8813 PMID29593330, 41556_2018_65_MOESM6_ESM.xlsx, “Figs3” (Fig. S3l).
  // SLC+Ctrl means E64:E71 vs SLC+D4476 K64:K71 (and SLC+CQ W64:W71) share all
  // 4 decimal digits across Days 7–28 (E67:E70 vs K67:K70 shown). Globally, 237
  // same-row groups across 13 sheets share 4-decimal tails.
  8813: {
    title: 'SLC group means', source: 'Suppl. Fig. 3l',
    colA: 'SLC + Ctrl', colB: 'SLC + D4476',
    rows: [
      ['95.1897', '110.1897', '+15', '.1897'],
      ['126.5489', '146.5489', '+20', '.5489'],
      ['158.8496', '172.8496', '+14', '.8496'],
      ['187.4537', '206.4537', '+19', '.4537'],
    ],
    matched: 8, total: 8,
    result: 'days share all 4 decimal places',
    scope: 'SLC+CQ also matches 8/8 · 237 groups in 13 sheets.',
  },
  // #9290 PMID36813966, 41586_2023_5739_MOESM4_ESM.xlsx (“Figure 1b”) and
  // 41586_2023_5739_MOESM8_ESM.xlsx (“Extended_Figure 1a”).
  // Human p-PI3K d7 H4:H33 vs human p-JAK2 d2 F4:F33 share 26/30 exact decimal
  // tails (16 identical, 10 shifted by +100 to +640); rows 4, 5, 9, 13 shown.
  // Human p-AKT d1 D38:D67 vs mouse p-p44/42 MAPK d1 C140:C169 share 28/30 tails.
  9290: {
    title: 'Fluorescence · signal', source: 'Fig. 1b & ED 1a',
    colA: 'p-PI3K (d7)', colB: 'p-JAK2 (d2)', shiftUnit: 'units',
    rows: [
      ['61.8490566', '161.8490566', '+100', '.8490566'],
      ['55.53571429', '525.53571429', '+470', '.53571429'],
      ['40.12154696', '240.12154696', '+200', '.12154696'],
      ['73.29746835', '713.29746835', '+640', '.29746835'],
    ],
    matched: 26, total: 30,
    result: 'values share decimal endings',
    scope: 'Human p-AKT vs mouse MAPK also shares 28/30 tails.',
  },
  // #9349 PMID33664496, 41556_2021_639_MOESM20_ESM.xlsx, “Extend Fig1”.
  // GBM samples 13–44 (rows 62–93): all 10 other genes × 2 replicates (640/640)
  // differ from Circ-E-cad rep 1 by exact multiples of 0.1, sharing all 9 trailing
  // decimal digits; all 352/352 replicate pairs are identical. B62:B65 vs AZ62:AZ65 shown.
  9349: {
    title: 'GBM qPCR Ct · cycles', source: 'Ext. Data Fig. 1a',
    colA: 'Circ-E-cad', colB: 'Actin', shiftUnit: 'cycles',
    rows: [
      ['22.5187518054', '16.2187518054', '−6.3', '187518054'],
      ['22.6386788413', '15.4386788413', '−7.2', '386788413'],
      ['22.5842088967', '15.8842088967', '−6.7', '842088967'],
      ['22.2601722776', '15.5601722776', '−6.7', '601722776'],
    ],
    matched: 640, total: 640,
    result: 'cells share 9 decimal digits',
    scope: '11 genes in GBM 13–44 · 0/238 in samples 1–12.',
  },
}

function ease(p: number, start: number, duration: number) {
  const t = Math.max(0, Math.min(1, (p - start) / duration))
  return t * t * (3 - 2 * t)
}

const teal = '#007267'
const muted = '#716772'

function Channels({ controls, progress }: ChannelControls & { progress: number }) {
  const index = 1 + Math.round(ease(progress, 0.34, 0.4) * (controls.length - 2))
  const highlight = ease(progress, 0.05, 0.18)
  const summary = ease(progress, 0.71, 0.14)
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="Supplementary Fig. 2. Control current densities at −100 mV. ORAI1, ORAI2 and ORAI3 with STIM1 share all four decimal digits in 10 of 10 rows. ORAI1 with STIM2 shares the first five, its only readings. Differences from ORAI1 with STIM1 range from +33 to +72 pA/pF in whole units."
      fontFamily="DM Sans, sans-serif" fill="#21172a" fontSize="14">
      <text x="20" y="23" fontWeight="650">Suppl. Fig. 2 · Controls at −100 mV</text>
      <text x="340" y="23" textAnchor="end" fill={muted}>pA/pF</text>
      <path d="M20 34H340" stroke="#d4cdbc" />
      <text x="20" y="51" fill={muted} fontSize="13">Channel pair</text>
      {['ORAI1 + STIM1', 'ORAI2 + STIM1', 'ORAI3 + STIM1', 'ORAI1 + STIM2'].map((label, i) =>
        <text key={label} x="20" y={74 + i * 25} fontSize="13" fontWeight="600">{label}</text>)}
      {[0, index].map((r, j) => (
        <g key={j} transform={`translate(${149 + j * 117} 0)`} opacity={j ? ease(progress, 0.21, 0.12) : 1}>
          <text x="8" y="51" textAnchor="middle" fill={muted} fontSize="13">Row {r + 3}</text>
          {controls[r].map((value, i) => (
            <g key={i} transform={`translate(0 ${74 + i * 25})`} fontFamily="IBM Plex Mono, monospace">
              <rect y="-14" width={42 * highlight} height="19" fill="#d9eee6" rx="3" />
              <text textAnchor="end">−{Math.trunc(-value)}</text>
              <text fill={highlight > 0.5 ? teal : undefined}>{value.toFixed(4).slice(-5)}</text>
              {i > 0 && <text x="49" fill="#cb3916" opacity={highlight}>+{value - controls[r][0]}</text>}
            </g>
          ))}
          {controls[r].length === 3 && <text x="8" y="149" textAnchor="middle" fill={muted} fontSize="13">No reading</text>}
        </g>
      ))}
      <path d="M20 165H340" stroke="#d4cdbc" />
      <text x="20" y="185" fill={muted} fontSize="13">
        <tspan fill="#cb3916">Whole-number shifts</tspan> from ORAI1 + STIM1
      </text>
      <g opacity={summary}>
        <text x="20" y="206" fontWeight="650" fill={teal}>All 3 STIM1 groups share 10/10 endings</text>
        <text x="20" y="226">STIM2 matches in all 5 rows · Shifts +33 to +72</text>
      </g>
    </svg>
  )
}

export function Offsets({ id, progress }: { id: number; progress: number }) {
  const example = examples[id]
  if (!example) return null
  if ('controls' in example) return <Channels controls={example.controls} progress={progress} />
  const { title, source, colA, colB, rows, matched, total, result, scope } = example
  const tally = ease(progress, 0.62, 0.22)
  const caption = `${matched} of ${total} ${result}`
  const monoSize = rows.some(([, , , tail]) => tail.length > 7) ? 13 : 16
  const cw = monoSize * 0.6 // IBM Plex Mono
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${title}, ${source}. ${colA} to ${colB}: ${rows.map(r => r[2]).join(', ')} ${example.shiftUnit ?? 'points'}. ${caption}. ${scope}`}
      fontFamily="DM Sans, sans-serif" fill="#21172a" fontSize="14">
      <text x="20" y="25" fontWeight="700" fontSize="15">{title}</text>
      <text x="340" y="25" fill={muted} textAnchor="end">{source}</text>
      <path d="M20 36H340" stroke="#d4cdbc" />
      <g textAnchor="middle" fontWeight="600">
        <text x="76" y="56">{colA}</text>
        <text x="180" y="56" fill={muted}>Shift</text>
        <text x="284" y="56">{colB}</text>
      </g>
      <g fontFamily="IBM Plex Mono, monospace" fontSize={monoSize}>
        {rows.map(([a, b, delta, tail], i) => {
          const reveal = ease(progress, 0.15 + i * 0.11, 0.14)
          const y = 80 + 25 * i
          return (
            <g key={i}>
              {[a, b].map((value, j) => {
                const x = j ? 264 : 56
                const prefix = value.slice(0, -tail.length)
                const suffix = value.slice(-tail.length)
                return (
                  <g key={j}>
                    <rect x={x} y={y - monoSize} width={cw * tail.length * reveal} height={monoSize + 5} rx="3" fill="#d9eee6" />
                    <text x={x - cw * prefix.length} y={y}>
                      {prefix}<tspan fill={reveal > 0.5 ? teal : undefined}>{suffix}</tspan>
                    </text>
                  </g>
                )
              })}
              <text x={168 + 12 * reveal} y={y} textAnchor="middle" fill="#cb3916"
                fontWeight="600" opacity={reveal}>{delta}</text>
            </g>
          )
        })}
      </g>
      <rect x="20" y="173" width="320" height="7" rx="2" fill="#e3dfd6" />
      <rect x="20" y="173" width={320 * tally * matched / total} height="7" rx="2" fill={teal} />
      <g opacity={ease(progress, 0.74, 0.13)}>
        <text x="20" y="202" fontWeight="700" fontSize="15" fill={teal}>{caption}</text>
        <text x="20" y="223" fill={muted} fontSize="13">{scope}</text>
      </g>
    </svg>
  )
}
