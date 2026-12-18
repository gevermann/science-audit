import { useId } from 'react'
import { sensor, survival } from './SourceRows'

export const averagesCatalog: Record<number, string> = {
  3454: 'PMC8169200',
  3853: 'PMC6368552',
  3297: 'PMC6728375',
  3267: 'PMC8131593',
  3462: 'PMC11286534',
  1347: 'PMC7611962',
  3363: 'PMC10382535',
  3854: 'PMC6754459',
  3762: 'PMC11186790',
  4130: 'PMC9588060',
  3274: 'PMC6940392',
  3916: 'PMC6277446',
  3807: 'PMC6702226',
  3808: 'PMC7052193',
  3763: 'PMC6707268',
  4616: 'PMC11069524',
  4645: 'PMC12075613',
  9008: 'DOI_10.1038_s41560-020-0666-x',
  9194: 'PMID29743679',
  8875: 'PMC7979729',
  8517: 'PMC11785918',
  8521: 'PMC11926090',
  4798: 'PMC10611727',
  5444: 'PMC10834982',
  5148: 'PMC12003737',
  8732: 'PMID37872400',
  5219: 'PMC11794888',
  8511: 'PMC11696549',
  5220: 'PMC9998874',
  8516: 'PMC11882788',
  5263: 'PMC12141490',
  4990: 'PMC8568969',
  8552: 'PMC12003775',
  8800: 'PMC12352889',
  8637: 'PMC11758388',
  8547: 'PMC12287315',
  8633: 'PMC12815649',
  8604: 'PMC11496682',
  8527: 'PMC11219040',
  8640: 'PMC12019401',
  8783: 'PMC13284908',
  8798: 'PMC13066577',
  8791: 'PMC11686370',
  8628: 'PMC10712305',
  8797: 'PMC13009398',
  8810: 'PMC13645721',
  9116: 'PMID33664496',
  8530: 'PMC11502734',
  5172: 'PMC11144254',
  4787: 'PMC6981123',
  8533: 'PMC10977981',
  5217: 'PMC11035554',
  5171: 'PMC10861538',
  4822: 'PMC9741591',
  5265: 'PMC12246257',
  5286: 'PMC11695607',
  5288: 'PMC11615375',
  5261: 'PMC10556141',
  8638: 'PMC11953402',
  8491: 'PMC11871322',
  8814: 'PMC11437213',
  8734: 'PMC12022045',
  8522: 'PMC11873251',
  8775: 'PMC11685451',
  8523: 'PMC12696101',
  8531: 'PMC12092653',
  8525: 'PMC10770330',
  8733: 'PMC12537927',
  8605: 'PMC12227724',
  8883: 'PMC10502109',
  9362: 'PMC12915943',
  9360: 'PMC12818665',
  9364: 'PMC13108814',
  9363: 'PMC13016327',
  9361: 'PMC12822970',
  8790: 'PMC11563670',
  8554: 'PMC12180509',
  8524: 'PMC13076227',
  8784: 'PMC11850603',
  4828: 'PMC12583774',
  8796: 'PMC12638898',
  8548: 'PMC12053578',
  4837: 'PMC12271380',
  8802: 'PMC12675509',
  8789: 'PMC11515964',
  8803: 'PMC13550616',
  8555: 'PMC12582565',
  8634: 'PMC11374996',
  4847: 'PMC12982132',
  8801: 'PMC11602027',
}

// Each example is from the finding's original source workbook. The entire
// panel's result is stated separately from the selected row's comparison.
type Partition = {
  label: string
  total: number
  segments: { label: string; count: number; color: string }[]
  // Optional ordered per-slot segment index; defaults to contiguous segments.
  slots?: number[]
}

type Midpoint = {
  title: string
  source: string
  inputs: [string, string]
  cells: [string, string, string]
  value: string
  errorBar?: string
  note?: string
  groups: [label: string, matches: number, total: number][]
  partition?: Partition
  layout?: 'grid'
  // Third value is √(a × b): halfway between the inputs on a log scale.
  formula?: 'geometric'
  result: string
}

const orange = '#cb3916'
const teal = '#007267'
const tealMid = '#229686'
const tealLight = '#64bfb0'
const muted = '#645b69'
const mono = 'IBM Plex Mono, monospace'
const rule = '#d4cdbc'

const midpoints: Record<number, Midpoint> = {
  // DOI_10.1038_s41560-020-0666-x, 41560_2020_666_MOESM4_ESM.xlsx, sheet
  // Acetone (Supplementary Fig. 19), Cu/C-6 AA6:AC13, example AA11:AC11.
  // Ordered by potential (-0.5 V to -1.2 V, rows 6 to 13):
  // R6 +1.2, R7 mid-1.0, R8 +1.2, R9 +1.4, R10 -1.8, R11 mid, R12 +1.0, R13 +0.9.
  9008: {
    title: 'Acetone FE · Cu/C-6', source: 'Supp. Fig. 19 · −1.0 V',
    inputs: ['5.83137', '9.78377'], cells: ['AA11', 'AB11', 'AC11'], value: '7.80757',
    note: 'Trial 3 = mean of trials 1 and 2',
    groups: [],
    partition: {
      label: 'All 8 Cu/C-6 potentials (−0.5 to −1.2 V)',
      total: 8,
      segments: [
        { label: '0.1-step offset', count: 6, color: teal },
        { label: 'Midpoint', count: 1, color: tealMid },
        { label: 'Mid − 1.0', count: 1, color: tealLight },
      ],
      slots: [0, 2, 0, 0, 0, 1, 0, 0],
    },
    result: '8 of 8 Cu/C-6 potentials are algebraically linked',
  },
  // PMID29743679, 41586_2018_110_MOESM13_ESM.xlsx. ED Figure 5i2 F7:H14
  // (Tie2-cre;Notch1fl/fl, example Anf F7:H7): H = √(F × G) within 2.3e-15
  // for 7 of 8 genes, while the arithmetic mean of F7 and G7 is 1.123039.
  // ED Figure 5i G13 (Hey2, Nrg1tm/tm) is the arithmetic mean of F13 and H13.
  9194: {
    title: 'Anf · embryo pools', source: 'ED Fig. 5i2 · rounded',
    inputs: ['1.225219', '1.020859'], cells: ['F7', 'G7', 'H7'], value: '1.118381',
    formula: 'geometric',
    note: 'Log-scale halfway · arithmetic mean 1.123039',
    groups: [['ED 5i2 · √(a×b)', 7, 8], ['ED 5i · (a+b)/2', 1, 8]],
    result: 'Pool 3 = √(pool 1 × pool 2) in 7 of 8',
  },
  // PMC7979729, 41467_2021_21758_MOESM6_ESM.xlsx, sheet Figure 3,
  // C31:C33 (CPP14) and the other eight cell lines D:K. |(r1 + r3) / 2 - r2|
  // is at most 5e-10, and |r1 - r2| and |r2 - r3| round to the SD in row 35.
  8875: {
    title: 'CPP14 · FTO mRNA', source: 'Fig. 3b',
    inputs: ['0.959264119', '0.447512535'], cells: ['C31', 'C33', 'C32'], value: '0.703388327',
    note: 'Midpoint to 5×10⁻¹⁰ · gap = printed SD 0.2559',
    groups: [['Midpoint', 9, 9], ['Gap = SD', 9, 9]],
    result: 'All 9 lines are exact mean ± SD triples',
  },
  // PMC11785918, jci-135-174910-s078.xlsx, Fig1F E2:G2 (LGG Tnfα). G = √(E × F)
  // within 7.2e-7 in all 28 Fig1F blocks and 40 more in Sfig1E (14 of 28),
  // Sfig3B (14 of 21), Fig5E (6 of 12), Fig4B (4 of 6) and Fig2H (2 of 4).
  8517: {
    title: 'Tnfα · LGG', source: 'Fig. 1F · 6 decimals',
    inputs: ['1.409079', '1.289004'], cells: ['E2', 'F2', 'G2'], value: '1.347705',
    formula: 'geometric',
    note: 'Log-scale halfway · arithmetic mean 1.349042',
    groups: [['Fig. 1F', 28, 28], ['Supp. 1E · 3B', 28, 49], ['Fig. 2H, 4B, 5E', 12, 22]],
    result: '68 blocks in six sheets: x₃ = √(x₁ × x₂)',
  },
  // PMC6707268, 41467_2019_11830_MOESM12_ESM.xlsx, Supplementary Fig.20b-j
  // E3:G154 (example E115:G115) and Fig.7 E3:G74. Apply the 0.01 Ct cap
  // before rounding to steps. Rows 48 and 152 on the supplement exceed it.
  // Other Ct triplets: Fig.5a D3:F72, Fig.5e D3:F48, Fig.6e C3:E10,
  // Supplementary Fig.5b-l C4:E89, 12b-k C3:E80, 15 D3:F72, 19b C3:E13
  // and Supplementary 20a C3:E24.
  3763: {
    title: 'Rice Ct · rounded', source: 'Supp. Fig. 20b–j',
    inputs: ['30.742623', '30.854767'], cells: ['E115', 'F115', 'G115'], value: '30.798695',
    note: 'Mean ± 0.00001 Ct steps · limit 0.01 · tolerance 10⁻¹¹',
    groups: [['Fig. 7', 28, 64], ['Fig. S20b–j', 90, 136], ['Other qPCR', 0, 292]],
    result: 'ChIP · 118 of 200 (43 means, 75 shifted)',
  },
  // PMC11069524, 41467_2024_47283_MOESM12_ESM.zip, datafile fig6.xlsx,
  // Fig 6a 10 layer A1:M16 (example G1:I1) and N1:P16. The 96 horizontal
  // and 91 vertical matches overlap at 42 positions.
  4616: {
    title: '10 mm sensor map', source: 'Fig. 6a',
    inputs: ['0.55066', '0.55318'], cells: ['G1', 'I1', 'H1'], value: '0.55192',
    note: 'Neighbour averages match within 0.000005',
    groups: [['A–M · means', 145, 208], ['N–P · random', 48, 48]],
    result: '193 of 256 · means or added 0.2 × RAND()',
  },
  // PMC12075613, 41467_2025_59571_MOESM6_ESM.xlsx, Figure 5 C94:E105.
  // E94:E103 use AVERAGE, while the two RPL18 rows E104:E105 are constants.
  4645: {
    title: 'PsbP · UnRNA', source: 'Fig. 5f · rounded',
    inputs: ['0.11991', '0.12587'], cells: ['C98', 'D98', 'E98'], value: '0.12289',
    note: 'Rep 3 = AVERAGE(C98:D98)',
    groups: [['UnRNA', 5, 6], ['InRNA', 5, 6]],
    result: '10 of 12 are means · RPL18 is the exception',
  },
  // PMID37872400, MOESM6 Sheet1 N10:P10 (Fig. 2e, GZV 10 µM, nT-N/G1-cT).
  // P = (N + O) / 2 to the printed 4 decimals. Rule: |mean - third| <= 10^-d for the
  // third value's d printed decimals. MOESM6: Fig. 2e K9:M16 (6 of 8) and N9:P16 (8 of 8),
  // Fig. 2l S30:U40 and V30:X40 (11 of 11 each). MOESM9 Fig. 5f G62:X68, six
  // 7-row blocks (7, 7, 3, 4, 5 and 3). MOESM19 ED Fig. 9b H34:J41, K34:M41 and
  // 9d H47:J54, K47:M54 (8 of 8 each).
  8732: {
    title: 'GZV 10 µM · Fig. 2e', source: 'MOESM6 · row 10',
    inputs: ['231.3768', '217.8948'], cells: ['N10', 'O10', 'P10'], value: '224.6358',
    note: 'Third replicate = mean of the first two',
    groups: [['Fig. 2e', 14, 16], ['Fig. 2l', 22, 22], ['Fig. 5f', 29, 42], ['ED Fig. 9b, 9d', 32, 32]],
    result: '97 of 112 rows: third = mean of two',
  },
  // PMC11794888, 41467_2025_56460_MOESM3_ESM.xlsx, sheet Figure 5, BI:BK (24 h) and
  // BL:BN (480 h), rows 3–8 (heart, liver, spleen, lung, kidney, blood). Example BL6:BN6.
  // BK = mean(BI, BJ) exactly in five rows; kidney BK7 = 2.8 vs 2.7955.
  5219: {
    title: 'Lung · 480 h', source: 'Fig. 5h · row 6',
    inputs: ['0.11', '0.32'], cells: ['BL6', 'BM6', 'BN6'], value: '0.215',
    note: 'Mouse 3 = mean of mice 1 and 2',
    groups: [],
    partition: {
      label: 'All 12 treated sets (24 h, 480 h)',
      total: 12,
      segments: [
        { label: 'Exact midpoint', count: 11, color: teal },
        { label: 'Kidney, rounded', count: 1, color: tealLight },
      ],
      slots: [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0],
    },
    result: 'All 12 sets: mouse 3 = mean of 1 and 2',
  },
  // PMC11696549, 41467_2024_55445_MOESM6_ESM.xlsx. Fig. 4a B:R rows 3–1003 (300–1300 nm):
  // C = (B + D) / 2 and E = (D + F) / 2 to four places at all 1,001 wavelengths, example
  // row 740 (1037 nm); the other 13 interior columns match at 19–295 wavelengths.
  // Supplementary Fig. 32 CJ (ESi5-S-28MIN) = (CI + CK) / 2 at all 1,001 wavelengths
  // and 0 of the other 15 of 16 interior spectra do.
  8511: {
    title: '2% MeOH · ESi5-S', source: 'Fig. 4a · 1037 nm',
    inputs: ['0.4392', '0.4373'], cells: ['B740', 'D740', 'C740'], value: '0.4383',
    note: 'Mean 0.43825 rounded to 4 places',
    groups: [['Fig. 4a', 2, 15], ['Supp. Fig. 32', 1, 16]],
    result: '3 spectra match at all 1,001 wavelengths',
  },
  // PMC9998874, 41467_2023_37013_MOESM8_ESM.xlsx, sheet Fig 6, rows 4–9 and 13–18:
  // E = mean(C, D) and H = mean(F, G), 24 triples. Example F8:H8 (LP-1, FOS).
  5220: {
    title: 'FOS · LP-1 · HP1γ', source: 'Fig. 6f · row 8',
    inputs: ['6.767234', '4.407445'], cells: ['F8', 'G8', 'H8'], value: '5.58734',
    note: 'Mean 5.5873395 · stored 5.58734',
    groups: [],
    partition: {
      label: 'All 24 Fig. 6f–g groups',
      total: 24,
      segments: [
        { label: 'Exact', count: 9, color: teal },
        { label: 'Rounded', count: 14, color: tealMid },
        { label: '3.8×10⁻⁶ off', count: 1, color: tealLight },
      ],
      slots: [1, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1, 1, 0, 1, 1, 1, 0, 1, 0, 1, 0, 2, 0, 1],
    },
    result: '24 of 24 third entries are two-entry means',
  },
  // PMC6368552, Figure 2 C1520:F1525 and five adjacent blocks.
  3853: {
    title: 'Catalyst runs', source: 'Fig. 2c · row 1523',
    inputs: ['53.2', '57.0'], cells: ['Run 2', 'Run 1', 'Run 3'], value: '55.1', errorBar: '1.9',
    // Figures 2c, 3 and S10: 34/36, 31/32 and 104/108.
    groups: [['Fig. 2c', 34, 36], ['Fig. 3', 31, 32], ['Fig. S10', 104, 108]],
    result: '169 of 176 sets at ± one error bar',
  },
  // PMC8131593, Sup Fig 5 L5:O7, Q5:T7, L12:O14, Q12:T14.
  3267: {
    title: 'TNF-α · ng/mL', source: 'Supp. Fig. 5a',
    inputs: ['0.10412', '0.16230'], cells: ['L5', 'L6', 'L7'], value: '0.13321',
    groups: [],
    partition: {
      label: 'All 16 replicate sets',
      total: 16,
      segments: [
        { label: 'Exact midpoint', count: 9, color: teal },
        { label: 'Within 0.00001', count: 7, color: tealLight },
      ],
    },
    result: '16 of 16 groups match within 0.00001',
  },
  // PMC11286534, Fig S10a S3:U502.
  3462: {
    title: 'Panc 04.03', source: 'Ext. Fig. 10a',
    inputs: ['193,120', '203,560'], cells: ['S4', 'T4', 'U4'], value: '198,340',
    layout: 'grid',
    groups: [['Panc 04.03', 100, 100], ['SU.86.86', 100, 100], ['PK-45H', 100, 100], ['Panc 02.03', 100, 100], ['SUIT-2', 100, 100]],
    result: 'exact midpoints',
  },
  // PMC10382535, figure 4c G6:I11 and O6:Q11. Uncoated group.
  3363: {
    title: 'Uncoated · 10 μm', source: 'Fig. 4c',
    inputs: ['1,114,350', '1,533,825'], cells: ['O6', 'P6', 'Q6'], value: '1,324,087.5',
    groups: [['Uncoated', 6, 6], ['Mitochondrial', 6, 6], ['Other groups', 0, 12]],
    result: '12 exact midpoints in two of four groups',
  },
  // PMC11186790, fig2i C:E, G:I and K:M, rows 2–8.
  3762: {
    title: 'Heart · rounded', source: 'Fig. 2i',
    inputs: ['0.974844', '1.009704'], cells: ['C2', 'D2', 'E2'], value: '0.992274',
    groups: [['Fig. 2i', 19, 21], ['Fig. S6a · aged', 16, 16], ['Fig. S7b · p21', 8, 8], ['Fig. S7c · p21', 5, 16]],
    result: 'Midpoints recur across four panels',
  },
  // PMC6940392, Figure 6 F:H, J:L and N:P, rows 17–19.
  3274: {
    title: 'Butyrate · Iγ1', source: 'Fig. 6d',
    inputs: ['1.4541', '2.1715'], cells: ['G17', 'H17', 'F17'], value: '1.8128',
    groups: [['Butyrate', 3, 3], ['Propionate', 3, 3], ['Both', 3, 3]],
    result: 'All nine first readings equal the mean',
  },
  // PMC6702226, Fig5d I4:K9.
  3807: {
    title: 'IL-2 · pg/mL', source: 'Fig. 5d · lymph node',
    inputs: ['1,720', '1,800'], cells: ['I6', 'J6', 'K6'], value: '1,760',
    // All of Fig. 5d, across six treatment groups, three signals and two tissues.
    groups: [['Lymph node', 18, 18], ['Spleen', 17, 18]],
    result: '35 of 36 sets within 1 part per million',
  },
  // PMC12141490, 41467_2025_60476_MOESM4_ESM.xlsx, Fig.6k F4:H15 (AAV-Ucp2 oxygen
  // consumption, example F4:H4) and Fig.6l F4:H5. H = (F + G) / 2 in 12 of 12 time points
  // and 2 of 2 summaries, to 1e-12. Two-sided pooled t-tests, C:E vs F:H, give P = 0.0290
  // (Maximal Res) and 0.0368 (Spare Res); against F:G only, 0.0815 and 0.0969.
  5263: {
    title: 'OCR · AAV-Ucp2', source: 'Fig. 6k · row 4',
    inputs: ['25.424099', '21.563186'], cells: ['F4', 'G4', 'H4'], value: '23.4936425',
    note: 'Third sample = mean of the first two',
    groups: [['Fig. 6k', 12, 12], ['Fig. 6l', 2, 2]],
    result: '14 of 14 · omit it: P = 0.082 and 0.097',
  },
  // PMC8568969, 41467_2021_26588_MOESM6_ESM.xlsx, sheet Fig.3, Fig.3d E9:G24 (HEK-293T
  // SPINDOC KO-2) and K9:M24 (HeLa KO). Example CREBBP E11:G11: G11 = √(E11 × F11) to 2e-10,
  // while the arithmetic mean is 1.242797. The middle value of each triple is √(low × high)
  // within the rounding of all three entries in 16 of 16 genes per line (exact to 2e-9 in 6
  // HEK rows), and it is the same experiment in both lines. Fig.6 Q136:AI141 and Fig.S6
  // K39:AC44 (rescue, 18 triples each) have Experiment 1 as the geometric middle in 18 of 18.
  4990: {
    title: 'CREBBP · HEK-293T KO-2', source: 'Fig. 3d · row 11',
    inputs: ['1.281515083', '1.204078088'], cells: ['E11', 'F11', 'G11'], value: '1.242193315',
    formula: 'geometric',
    note: 'Log-scale halfway · arithmetic mean 1.242797',
    groups: [['HEK-293T KO-2', 16, 16], ['HeLa KO', 16, 16], ['Rescue · Fig. 6', 18, 18], ['Rescue · Fig. S6', 18, 18]],
    result: '68 of 68 groups: middle = √(low × high)',
  },
  // PMC12003775, 41467_2025_58869_MOESM15_ESM.xlsx, sheet Fig.7i rows 3–32 (2 to 60 s),
  // WT-22C F:O, pgsl1-2-22C P:Y, WT-35C Z:AI, pgsl1-2-35C AJ:AS. Example row 3 of WT-22C:
  // G3 = (F3 + H3) / 2 = 0.91, and G = mean of the I/K, M/O and J/L pairs to 1e-16. Every
  // group has matrix rank 2 (singular values 3 to 10 at most 1.1e-15; P4 holds the text
  // '0.641+E34:N56445', so pgsl1-2-22C uses the other 29 rows).
  8552: {
    title: 'WT-22 °C · actin', source: 'Fig. 7i · t = 2 s',
    inputs: ['0.9352', '0.8848'], cells: ['F3', 'H3', 'G3'], value: '0.91',
    note: 'I/K, M/O and J/L also average to G3',
    groups: [['WT-22 °C', 10, 10], ['pgsl1-2-22 °C', 10, 10], ['WT-35 °C', 10, 10], ['pgsl1-2-35 °C', 10, 10]],
    result: 'Each group: 10 columns from 2 base curves',
  },
  // PMC12352889, jci-135-187907-s049.xlsx. Fig 8 AA5:AC10 (WT-Alt, example row 10), V5:X10
  // (TNFR2-/- Nuc), Q5:S10 (WT-Nuc) and Fig 7 AE6:AG11 (cGAS-/- A+N): third = mean of the first
  // two to 1e-6 in 6, 6, 5 and 5 of 6 doses. The sixth dose of WT-Nuc is the midpoint
  // - 0.35 and of cGAS-/- A+N the midpoint - 0.5. There are no formulas in the workbook.
  8800: {
    title: 'WT-Alt · 100 mg/mL', source: 'Fig. 8A · row 10',
    inputs: ['4.71735', '6.645602'], cells: ['AA10', 'AB10', 'AC10'], value: '5.681476',
    note: 'Mouse 5 = mean of mice 3 and 4',
    groups: [],
    partition: {
      label: 'All 24 doses in four cohorts',
      total: 24,
      segments: [
        { label: 'Exact midpoint', count: 22, color: teal },
        { label: 'Top dose edited', count: 2, color: tealLight },
      ],
      slots: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1],
    },
    result: '22 of 24 doses: one mouse = mean of two',
  },
  // PMC11758388, 41467_2025_55945_MOESM4_ESM.xlsx, Fig. 5d B6:D27 and Fig. 5e B6:D27
  // (fentanyl vehicle, 1 to 90 min). D = (B + C) / 2 within 1e-5 in 22 of 22 and 18 of 22
  // rows; in the other four Fig. 5e rows (1 to 4 min) D = C. Of the 40 midpoints, 31 are
  // the mean rounded to 5 places and 9 differ in the last place. Example Fig. 5d row 6.
  8637: {
    title: 'Fentanyl · vehicle', source: 'Fig. 5d · 1 min',
    inputs: ['59.2212', '91.53927'], cells: ['B6', 'C6', 'D6'], value: '75.38024',
    note: 'Mean 75.380235 rounded to 5 places',
    groups: [],
    partition: {
      label: 'All 44 timepoints in Figs. 5d and 5e',
      total: 44,
      segments: [
        { label: 'Rounded', count: 31, color: teal },
        { label: 'Off by 1e-5', count: 9, color: tealMid },
        { label: 'Copy of C', count: 4, color: tealLight },
      ],
      slots: [
        0, 0, 1, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0,
        2, 2, 2, 2, 0, 0, 1, 1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0,
      ],
    },
    result: '40 of 44 are means · 4 copy the second',
  },
  // PMC12287315, 41467_2025_62133_MOESM4_ESM.xlsx, sheet Figure 5 K16:M22 (GPR139, example
  // row 16) with B:D, E:G and H:J, and sheet Supplemental Fig 2 B:J rows 16–30. Third = mean
  // of the first two + k for a whole number k in 28 of 28 and 23 of 23 triples (to 5e-7 and
  // 1.4e-14). k = 0 in 7 GPR139 and 4 MOR+GPR139 triples, none in the supplement.
  8547: {
    title: 'GPR139 · 10 µM JNJ', source: 'Fig. 5c · row 16',
    inputs: ['108.201572', '118.113731'], cells: ['K16', 'L16', 'M16'], value: '113.157652',
    note: 'Mean 113.1576515 · stored 113.157652',
    groups: [],
    partition: {
      label: 'All 51 triplets, Fig. 5c and Supp. 2b',
      total: 51,
      segments: [
        { label: 'Exact midpoint', count: 11, color: teal },
        { label: 'Mean + integer', count: 40, color: tealMid },
      ],
      slots: [
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
      ],
    },
    result: '51 of 51 third values: mean + whole number',
  },
  // PMC11219040, five eLife workbooks. Example fig2-figsupp1 B531:D531 (Trpm2+/+ LLOMe).
  // Third = mean of the first two to display rounding, all non-zero triples: Figure 2-S1B
  // B5:J7 7 of 7; 2-S1E B526:G532 13 of 14 (G529 is the midpoint + 200.000); Fig. 6e B5:G8
  // 8 of 8; Fig. 7E 1 of 5 and 7H 6 of 7 (B5:J14); Fig. 1-S1b B4:G7 4 of 4; Fig. 6-S1 S63:U68
  // 6 of 6. No formulas in any file.
  8527: {
    title: 'LLOMe · Trpm2+/+', source: 'Fig. 2-S1E · row 531',
    inputs: ['2698.278', '2253.831'], cells: ['B531', 'C531', 'D531'], value: '2476.054',
    note: 'Mean 2476.0545 · stored 2476.054',
    groups: [['Fig. 2-S1', 20, 21], ['Fig. 6e', 8, 8], ['Fig. 7', 7, 12], ['Fig. 1-S1, 6-S1', 10, 10]],
    result: '45 of 51 sets: Rep 3 = mean of 1 and 2',
  },
  // PMC12019401, 41467_2025_59145_MOESM17_ESM.xlsx, sheet Fig.4a, 1,780 metabolites in
  // columns B:CC (80 samples, 20 Ancestral WT in V:AO). Example row 2: Y2 = (X2 + Z2) / 2.
  // WT_72 (Y) = (WT_60 + WT_70) / 2, WT_62 (AA) = (WT_70 + WT_59) / 2 and WT_29 (AO) =
  // (WT_116 + WT_838) / 2 in 1,780 of 1,780 rows, relative error at most 5.1e-15. No other
  // column is a mean of two, and the matrix has rank 77.
  8640: {
    title: 'Ancestral WT_72', source: 'Fig. 4a · row 2',
    inputs: ['10384.96912', '6698.43266'], cells: ['X2', 'Z2', 'Y2'], value: '8541.70089',
    note: 'Same in all 1,780 metabolite rows',
    groups: [],
    partition: {
      label: 'All 20 Ancestral (WT) columns',
      total: 20,
      segments: [{ label: 'Exact mean of two others', count: 3, color: teal }],
      slots: [-1, -1, -1, 0, -1, 0, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, 0],
    },
    result: '3 of 20 columns are means · 1,780 of 1,780',
  },
  // PMC13284908, 43587_2026_1120_MOESM7_ESM.xlsx (Springer CDN), sheet Fig 4f A1:M10, Seahorse
  // OCR at 9 times (1.4 to 69.6 min). Young GFP D = (B + C) / 2, Old GFP G = (E + F) / 2, Old GLS
  // H = (I + J) / 2 and Old GLS AGI M = (K + L) / 2 within 5e-7 (the mean rounded to 6 places)
  // in 9 of 9 rows each, 36 of 36 cells; 18 are the mean exactly. No formulas. Example H2.
  8783: {
    title: 'Old GLS · OCR', source: 'Fig. 4f · 1.4 min',
    inputs: ['4.26823', '5.074899'], cells: ['I2', 'J2', 'H2'], value: '4.671565',
    note: 'Mean 4.6715645 · stored 4.671565',
    groups: [['Young GFP', 9, 9], ['Old GFP', 9, 9], ['Old GLS', 9, 9], ['Old GLS AGI', 9, 9]],
    result: '36 of 36 · one of three = mean of two',
  },
  // PMC13066577, 41467_2026_69730_MOESM7_ESM.xlsx, sheet Supplementary Data 4 B3:J26035 (26,033
  // genes, ZH11, trs3 and trs8 in three replicates each; no formulas). ZH11-3 = (ZH11-1 + ZH11-2) / 2
  // in 26,033 of 26,033 genes, trs3-3 in 25,327 of 25,327 and trs8-3 in 25,104 of 25,104 nonzero
  // rows (706 and 929 all-zero rows excluded), 76,464 in all, max error 1.8e-12. Example row 3.
  8798: {
    title: 'ZH11 · LOC_Os01g40750', source: 'Supp. Data 4 · row 3',
    inputs: ['14.16981', '15.502261'], cells: ['B3', 'C3', 'D3'], value: '14.8360355',
    note: 'Third replicate = mean of the first two',
    groups: [],
    partition: {
      label: 'All 9 expression columns',
      total: 9,
      segments: [{ label: 'Mean of replicates 1 and 2', count: 3, color: teal }],
      slots: [-1, -1, 0, -1, -1, 0, -1, -1, 0],
    },
    result: '76,464 of 76,464 nonzero genes are means',
  },
  // PMC11686370, 12-41467_2024_55261_MOESM8_ESM.xlsx (MOESM8), sheet Figure 3, rows 10–15
  // (six MOIs). Fig. 3c Nontarget B:D and ALCAM-/- E:G, Fig. 3d Nontarget J:L and ALCAM-/- M:O:
  // the third value is the mean of the first two, rounded to the digits printed, in 24 of 24
  // sets. No formulas. Example B13:D13 (MOI 0.01). Pooled t-tests with the third value give
  // P = 0.0028 (3c, 0.005), 0.030 (3c, 0.05) and 0.0036 (3d, 0.5); with two values, 0.064, 0.20, 0.071.
  8791: {
    title: 'Nontarget · MOI 0.01', source: 'Fig. 3c · HAdV-B3',
    inputs: ['50.6923217', '50.069121'], cells: ['B13', 'C13', 'D13'], value: '50.38072',
    note: 'Mean 50.38072135 · stored 50.38072',
    groups: [['3c · Nontarget', 6, 6], ['3c · ALCAM−/−', 6, 6], ['3d · Nontarget', 6, 6], ['3d · ALCAM−/−', 6, 6]],
    result: '24 of 24 third replicates are means',
  },
  // PMC10712305, peerj-11-16601-s001.zip, raw data/20210926-oxy.xlsx, sheet data. Rows 24–33
  // (icotinib, 10 times) hold =AVERAGE(C:D) in B, =AVERAGE(D:E) in F and =AVERAGE(C,E) in G;
  // rows 13–22 (apatinib) hold =AVERAGE(F,G) in B and =AVERAGE(D:E) in F. Control B:G is raw.
  // 5 of 18 rat columns are formulas (50 formula cells). Table 3 AUC(0–t) of icotinib,
  // 647.00 ± 167.50 (n = 6, P = 0.030 against control), is 647.00 ± 236.88 from the three raw rats
  // (P = 0.103). Example B24.
  8628: {
    title: 'Icotinib · 0.083 h', source: 'Table 3 data · row 24',
    inputs: ['38.045', '68.928'], cells: ['C24', 'D24', 'B24'], value: '53.4865',
    note: 'Live formula =AVERAGE(C24:D24)',
    groups: [],
    partition: {
      label: 'All 18 rats in the workbook',
      total: 18,
      segments: [{ label: 'AVERAGE formula', count: 5, color: teal }],
      slots: [
        -1, -1, -1, -1, -1, -1,
        0, -1, -1, -1, 0, -1,
        0, -1, -1, -1, 0, 0,
      ],
    },
    result: '5 of 18 rats are AVERAGE formulas',
  },
  // PMC13009398, 41467_2026_69214_MOESM4_ESM.zip, SourceData_Fig1.xlsx, sheet Fig1c B2:R9 (DMSO
  // body weight, 17 mice, weeks 4–11). G = (E + F) / 2 in 8 of 8 weeks (exact to the tenth of
  // a gram); the other 16 columns are not means of two others. Every mouse gains +4.0 g from
  // week 4 to week 6. Example row 6 (week 8). Fig1b TBT weight: weeks 4, 7, 8, 11–14, 16, 17 share
  // one offset pattern and weeks 5, 6, 9, 10, 15, 18 another.
  8797: {
    title: 'DMSO weight · mouse 6', source: 'Fig. 1c · week 8',
    inputs: ['18', '19.8'], cells: ['E6', 'F6', 'G6'], value: '18.9',
    note: 'Mouse 6 = mean of mice 4 and 5',
    groups: [],
    partition: {
      label: 'All 17 DMSO mice in Fig. 1c',
      total: 17,
      segments: [{ label: 'Mean of two mice', count: 1, color: teal }],
      slots: [-1, -1, -1, -1, -1, 0, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1],
    },
    result: '1 of 17 mice is a mean · 8 of 8 weeks',
  },
  // PMID33664496, 41556_2021_639_MOESM20_ESM.xlsx (static-content.springer.com), sheet Extend Fig1,
  // rows 96–104 (nine cell lines), 10 blocks of eight columns: three Ct, three relative RNA
  // levels, mean, SD. Middle relative RNA = mean of the other two within 1.4e-14 in 57 of 88
  // triplets (NA rows skipped); no formulas in rows 96–104. Example Circ-PTPRZ1 BQ96:BS96 (NHA).
  // Per circRNA: E-cad 1/7, PRKAR1B 5/9, PLN2 0/9, NELL2 4/9, MPPED1 8/9, TENM3 7/9, SEC31A 8/9,
  // MAN2A1 8/9, PTPRZ1 8/9, KHDRBS3 8/9.
  9116: {
    title: 'Circ-PTPRZ1 · NHA', source: 'Ext. Data Fig. 1b',
    inputs: ['0.357396', '0.589221'], cells: ['BQ96', 'BS96', 'BR96'], value: '0.473309',
    note: 'Middle replicate = mean of the ends',
    groups: [],
    partition: {
      label: 'All 88 triplets · 10 circRNAs',
      total: 88,
      segments: [{ label: 'Middle = mean of the other two', count: 57, color: teal }],
      slots: [
        0, -1, -1, -1, -1, -1, -1,
        -1, -1, -1, -1, 0, 0, 0, 0, 0,
        -1, -1, -1, -1, -1, -1, -1, -1, -1,
        -1, -1, -1, -1, -1, 0, 0, 0, 0,
        0, -1, 0, 0, 0, 0, 0, 0, 0,
        0, -1, 0, 0, -1, 0, 0, 0, 0,
        0, -1, 0, 0, 0, 0, 0, 0, 0,
        0, -1, 0, 0, 0, 0, 0, 0, 0,
        0, -1, 0, 0, 0, 0, 0, 0, 0,
        0, -1, 0, 0, 0, 0, 0, 0, 0,
      ],
    },
    result: '57 of 88 triplets: middle = mean of ends',
  },
  // PMC11502734, 41467_2024_53543_MOESM3_ESM.xlsx, sheet Figure4E A1:K730, in situ FTIR of
  // Pb-MEA-CO2 at 10 potentials (B:K, −1.6 to −2.5 V), 726 wavenumbers (rows 5–730). C (−1.7 V)
  // = (B + D) / 2 and E (−1.9 V) = (D + F) / 2 within 5e-6 at 726 of 726 rows each (exact in
  // 640 and 692). No other column is the mean of two others. Example row 5. No formulas.
  8530: {
    title: '−1.7 V · Pb electrode', source: 'Fig. 4E · row 5',
    inputs: ['1.0015', '1.0014'], cells: ['B5', 'D5', 'C5'], value: '1.00145',
    note: 'Mean of −1.6 V and −1.8 V · all 726 points',
    groups: [],
    partition: {
      label: 'All 10 potentials, −1.6 to −2.5 V',
      total: 10,
      segments: [{ label: 'Mean of its neighbours', count: 2, color: teal }],
      slots: [-1, 0, -1, 0, -1, -1, -1, -1, -1, -1],
    },
    result: '2 of 10 spectra are means at 726 of 726',
  },
  // PMC11144254, 41467_2024_49216_MOESM5_ESM.xlsx, sheet Fig. 1, rows 3–603. N (rac-BA) = mean of
  // L and M (S-BA, R-BA) within 0.0005 mdeg and F (rac-MBA) = 1.01 × that mean within 0.0005
  // in 601 of 601 rows each; MBA's own S and R mean matches 0 of 501. Example row 103 (450 nm).
  // Wavelengths in C are 50 nm above K in 501 of 501 paired rows. No formulas. Nine curves in Fig. 1a.
  5172: {
    title: 'BA control · 450 nm', source: 'Fig. 1a · row 103',
    inputs: ['0.24772', '−0.26936'], cells: ['L103', 'M103', 'N103'], value: '−0.0108',
    note: 'Mean −0.01082 · F103 = 1.01 × mean',
    groups: [],
    partition: {
      label: 'All 9 spectra in Fig. 1a',
      total: 9,
      segments: [
        { label: 'Mean of S-BA, R-BA', count: 1, color: teal },
        { label: '1.01 × that mean', count: 1, color: tealMid },
      ],
      slots: [-1, -1, 1, -1, -1, -1, -1, -1, 0],
    },
    result: '601 of 601 rows · two controls, one mean',
  },
  // PMC6981123, 41467_2019_13834_MOESM5_ESM.xlsx, sheets Figure 2c and 2d. Figure 2d D (K+, purple),
  // G (Na+, black) and H (NH4+, orange), rows 4–404 (0 to 400 s): H = (D + G) / 2 within 6e-6 at
  // 401 of 401 seconds (exact at 163). Colors checked against the PDF legend and the plotted
  // curves (261 of 261 seconds, 80 to 340, within 3 px each). Example row 104 (100 s). No other
  // triple of the five series (K, Li, Cs, Na, NH4 in D:H) is a midpoint. No formulas.
  4787: {
    title: 'Ammonium · 100 s', source: 'Fig. 2d · row 104',
    inputs: ['0.23643', '0.32574'], cells: ['D104', 'G104', 'H104'], value: '0.28108',
    note: 'Mean 0.281085 · stored 0.28108',
    groups: [],
    partition: {
      label: 'All 5 external cations, Fig. 2d',
      total: 5,
      segments: [{ label: 'Mean of K and Na', count: 1, color: teal }],
      slots: [-1, -1, -1, -1, 0],
    },
    result: 'Ammonium = mean of K and Na at 401 of 401 s',
  },
  // PMC11035554, 41467_2024_47687_MOESM4_ESM.xlsx, sheets Fig.S7e (glucose tolerance, AF1 peptide
  // H:L, five mice) and Fig.S7f (area under the curve, 1000X). L = (J + K) / 2 exactly at all six
  // times (0 to 120 min, rows 3–8) and in the area (S7f L3 = 33.01875 from 33.27 and 32.7675); it is
  // the only mean of two columns in the sheet. Two-sided pooled t-test of the area, controls B:G
  // against treated: P = 0.00385 with L, 0.00876 without. No formulas. Example row 4 (15 min).
  5217: {
    title: 'Glucose · 15 min', source: 'Fig. S7e · peptide',
    inputs: ['266', '311'], cells: ['J4', 'K4', 'L4'], value: '288.5',
    note: 'Mouse 5 = mean of mice 3 and 4',
    groups: [],
    partition: {
      label: 'All 7 readouts: 6 times and the area',
      total: 7,
      segments: [
        { label: 'Glucose times', count: 6, color: teal },
        { label: 'Area', count: 1, color: tealMid },
      ],
    },
    result: '7 of 7 readouts: mouse 5 = mean of 3 and 4',
  },
  // PMC10861538, 41467_2024_45669_MOESM12_ESM.xlsx, sheet Fig. 1b, four 7-row blocks (TP63 rows
  // 4–10, TEAD4 15–21, HLA-G 26–32, MMP2 37–43; TSC, EVT 1D to 8D). HLA-G E = (C + D) / 2 exactly
  // (residual 0) in 7 of 7 rows; TP63 has one more exact row (E5, EVT 1D), TEAD4 and MMP2 none.
  // F =AVERAGE(B:D) and G =STDEV(B:D) in all 28 rows skip E (B is the row label), so F32 = E32.
  // Example row 32 (EVT 8D).
  5171: {
    title: 'HLA-G · EVT day 8', source: 'Fig. 1b · row 32',
    inputs: ['817.0921235', '998.4977853'], cells: ['C32', 'D32', 'E32'], value: '907.7949544',
    note: 'Average and SD formulas skip Rep 3',
    groups: [],
    partition: {
      label: 'All 28 marker–day rows in Fig. 1b',
      total: 28,
      segments: [
        { label: 'HLA-G · all 7', count: 7, color: teal },
        { label: 'TP63 · EVT 1D', count: 1, color: tealMid },
      ],
      slots: [
        -1, 1, -1, -1, -1, -1, -1,
        -1, -1, -1, -1, -1, -1, -1,
        0, 0, 0, 0, 0, 0, 0,
        -1, -1, -1, -1, -1, -1, -1,
      ],
    },
    result: 'HLA-G: 7 of 7 days · 8 of 28 rows overall',
  },
  // PMC9741591, 41467_2022_35360_MOESM3_ESM.xlsx, sheet Figure 6, Fig. 6e C71:E78 (GUS activity,
  // eight constructs: odd rows proGmNINa, even rows proGmNINa-DM). E = (C + D) / 2 rounded to six
  // places in 8 of 8 rows (|E − mean| ≤ 4.5e-7). F =AVERAGE(C:E) and G =STDEV.P(C:E) use all
  // three. Example row 71.
  4822: {
    title: 'GUS · EV1 + proGmNINa', source: 'Fig. 6e · row 71',
    inputs: ['3.291851701', '3.352109566'], cells: ['C71', 'D71', 'E71'], value: '3.321981',
    note: 'Mean 3.3219806 · stored 3.321981',
    groups: [],
    partition: {
      label: 'All 8 constructs in Fig. 6e',
      total: 8,
      segments: [
        { label: 'proGmNINa', count: 4, color: teal },
        { label: 'proGmNINa-DM', count: 4, color: tealMid },
      ],
      slots: [0, 1, 0, 1, 0, 1, 0, 1],
    },
    result: '8 of 8 constructs: third = mean of two',
  },
  // PMC12246257, 41467_2025_61604_MOESM7_ESM.xlsx, sheet Figure S1-10, panels t (ZIF-8, AA:AO) and
  // u (ZIF-8@PDA, AR:BF), rows 4–292 (289 readings), five triplicate groups each (50% LB control,
  // 50, 100, 150, 200 mg/L). Third or middle column = mean of the other two within 1e-9: u 50 mg/L
  // AW = (AU + AV) / 2 at rows 4–292 (289), t control AC = (AA + AB) / 2 at 39–292 (254), u control
  // AS = (AR + AT) / 2 at 72–292 (221) and u 150 mg/L BB = (BA + BC) / 2 at 57–292 (236). The other
  // six groups have no stretch (two stray rows in t 150 mg/L). No formulas. Example row 4 (0 h).
  5265: {
    title: 'ZIF-8@PDA · 50 mg/L', source: 'Supp. Fig. 9u · 0 h',
    inputs: ['0.1508', '0.1321'], cells: ['AU4', 'AV4', 'AW4'], value: '0.14145',
    note: 'Same at all 289 readings',
    groups: [],
    partition: {
      label: 'All 10 growth-curve groups, panels t and u',
      total: 10,
      segments: [
        { label: 'Control', count: 2, color: teal },
        { label: 'ZIF-8@PDA', count: 2, color: tealMid },
      ],
      slots: [0, -1, -1, -1, -1, 0, 1, -1, 1, -1],
    },
    result: '4 of 10 groups: one curve = mean of two',
  },
  // PMC10556141, 41467_2023_41993_MOESM4_ESM.zip, Source_Data/SourceData_mainfigures.xlsx, sheet
  // Figure 7 (C,D,E), Rad52ΔC block I:N (Fig. 7F; I buffer, J dT80, K Rad52ΔC, L Rad51, M Rad51+ATP,
  // N dT80+Rad52ΔC vs buffer). N = (L + M) / 2 within 8.9e-16 in 6,667 of 6,667 rows (8–6674); N
  // runs on to row 10007 (10,000 values). No other column of B:F or I:N is a mean of two. No formulas.
  // Example row 8.
  5261: {
    title: 'Rad52ΔC · vs buffer', source: 'Fig. 7F · row 8',
    inputs: ['7.66909', '7.62345'], cells: ['L8', 'M8', 'N8'], value: '7.64627',
    note: 'Buffer = mean of Rad51 and Rad51+ATP',
    groups: [],
    partition: {
      label: 'All 6 traces in the Rad52ΔC block',
      total: 6,
      segments: [{ label: 'Mean of the two Rad51 traces', count: 1, color: teal }],
      slots: [-1, -1, -1, -1, -1, 0],
    },
    result: '6,667 of 6,667 rows: buffer = mean of two',
  },
  // PMC11953402, 41467_2025_57329_MOESM3_ESM.xlsx, sheet Fig 3a (in-situ Raman, Co3O4@CP), rows
  // 3–1225 (1,223 shifts, 200 to 800 cm⁻¹), B OCP and C to G at 0.6, 0.8, 1.0, 1.2, 1.4 V. C = (D + E) / 2
  // within 1e-9 (largest 1.4e-14) at 1,216 of 1,223 rows, 529 of 529 in the plotted 300–430 and
  // 620–750 cm⁻¹; the other seven (471.652–476.582 cm⁻¹) differ by 0.5 to 3.0. No other column
  // triple. No formulas. Example row 300 (350.165 cm⁻¹).
  8638: {
    title: 'Co₃O₄@CP · 0.6 V', source: 'Fig. 3a · 350 cm⁻¹',
    inputs: ['58.7404', '62.6582'], cells: ['D300', 'E300', 'C300'], value: '60.6993',
    note: 'Matches all 529 plotted points',
    groups: [],
    partition: {
      label: 'All 6 spectra in Fig. 3a',
      total: 6,
      segments: [{ label: 'Mean of the 0.8 V and 1.0 V spectra', count: 1, color: teal }],
      slots: [-1, 0, -1, -1, -1, -1],
    },
    result: '1,216 of 1,223 points: 0.6 V = mean of two',
  },

  // PMC11437213, 41467_2024_52585_MOESM4_ESM.xlsx, sheet Figure 8f 8g, Fig. 8f H2R-WT C3:E10
  // (eight doses, log −4 to −11). E = (C + D) / 2 within 1.7e-18 in 8 of 8 rows; rows 9 and 10
  // (−10, −11) are identical. The same 8 rows recur in Supplementary Fig.7 rows 39–46 and twice in
  // Supplementary Fig. 15 (rows 83–90, 120–127). Live =AVERAGE formulas fill Figure 6a C13 and C26
  // (=AVERAGE(D13:E13), =AVERAGE(D26:E26)) and Supplementary Fig. 15 E58 and E59. No other formulas.
  8814: {
    title: 'H2R-WT · log −4', source: 'Fig. 8f · row 3',
    inputs: ['−0.01333', '−0.009492'], cells: ['C3', 'D3', 'E3'], value: '−0.011411',
    note: 'Replicate 3 = mean of replicates 1 and 2',
    groups: [],
    partition: {
      label: 'All 8 H2R-WT doses in Fig. 8f',
      total: 8,
      segments: [
        { label: 'Exact midpoint', count: 6, color: teal },
        { label: 'Midpoint, repeated', count: 2, color: tealLight },
      ],
    },
    result: '8 of 8 doses are means · 4 live formulas',
  },
  // PMC12022045, 41467_2025_59309_MOESM7_ESM.zip, Source data values.xlsx, sheet s2m rows 4–9 (six
  // genes). Taz−/− E = (F + G) / 2 = 1 exactly in 6 of 6 rows (F + G = 2.000); YapΔTAD Taz−/−
  // H = (I + J) / 2 within 0.0005, half a unit of its three printed places, in 6 of 6 rows (exact
  // in Csf1 and Itgb2; the other four sit on the half step, and Il34 0.0535 is stored as 0.053).
  // No formulas. Example Ankrd1, row 4.
  8734: {
    title: 'Ankrd1 · Taz−/−', source: 'Supp. Fig. 2m · row 4',
    inputs: ['1.112', '0.888'], cells: ['F4', 'G4', 'E4'], value: '1',
    note: 'First point = mean of the other two',
    groups: [],
    partition: {
      label: 'All 12 gene–genotype groups in Supp. Fig. 2m',
      total: 12,
      segments: [
        { label: 'Exact mean', count: 6, color: teal },
        { label: 'Mean, 3 places', count: 6, color: tealMid },
      ],
    },
    result: '12 of 12 groups: one point = mean of two',
  },
  // PMC11873251, 41467_2025_57467_MOESM4_ESM.xlsx. Sorted triplet residual lo + hi − 2·mid is +0.0042
  // (0.00420 to 0.00430) in Supp. Fig. 7c, 7d and 7e (18 of 18 triplets, rows 2–7), 0.0038 to 0.0041
  // in Supp. Fig. 2a (45 of 45 triplets, rows 3–11 × five groups) and exactly 0.0042 in all 4 triplets
  // of Supp. Fig. 1g; Figure 5b S3:U3 has it once more. So the middle value sits 0.0021 below the mean
  // of the other two. 7e is the only sheet where the middle value is also the middle column. No formulas.
  // Example 7e row 2 (SP-D2P1).
  8522: {
    title: 'TNF-α · SP-D2P1', source: 'Supp. Fig. 7e · row 2',
    inputs: ['170.4072', '203.1722'], cells: ['B2', 'D2', 'C2'], value: '186.7876',
    note: 'Mean 186.7897 · stored 0.0021 lower',
    groups: [['Supp. 7c–e', 18, 18], ['Supp. 2a', 45, 45], ['Supp. 1g', 4, 4]],
    result: '67 of 67 triplets · middle 0.002 below mean',
  },
  // PMC11685451, 41467_2024_54960_MOESM4_ESM.xlsx, sheet Supplementary Figure 2, Fig. 2A rows 8–13
  // (six conditions), C:G runs 1–5, H Mean, I SD. Run 1 = (run 2 + run 3) / 2 and the stored Mean
  // equals run 1 in 6 of 6 rows. (Run 4 + run 5) / 2 is exact in rows 8 and 10 and within 0.005, 0.01,
  // 0.01 and 0.005 in rows 12, 9, 11 and 13. Fig. 2B (rows 21–26) matches in 0 of 6. No formulas.
  // Example row 9 (Syt1 1:200).
  8775: {
    title: 'Syt1 (1:200)', source: 'Supp. Fig. 2A · row 9',
    inputs: ['2.44', '2.2'], cells: ['D9', 'E9', 'C9'], value: '2.32',
    note: 'Run 1 = mean of runs 2–3 = stored Mean',
    groups: [],
    partition: {
      label: 'All 6 conditions in Supp. Fig. 2A',
      total: 6,
      segments: [
        { label: 'Runs 4–5 exact', count: 2, color: teal },
        { label: 'Runs 4–5 ±0.01', count: 4, color: tealMid },
      ],
      slots: [0, 1, 0, 1, 1, 1],
    },
    result: '6 of 6 conditions: run 1 = mean of 2, 3',
  },
  // PMC12696101, 41467_2025_66115_MOESM10_ESM.xlsx, sheet Fig 5, Fig. 5f Control RNAi AJ:AO
  // (six replicates, rows 21–80, 0 to 709.9 s). AL = (AJ + AK) / 2 within 6.9e-18 at 60 of 60 time
  // points (exact at 44). No other column triple of AI:AU matches. No formulas. Example row 21.
  8523: {
    title: 'Control RNAi · 0 s', source: 'Fig. 5f · row 21',
    inputs: ['0.045256048', '0.042285314'], cells: ['AJ21', 'AK21', 'AL21'], value: '0.043770681',
    note: 'Replicate 3 = mean of replicates 1 and 2',
    groups: [],
    partition: {
      label: 'All 60 time points, 0 to 710 s',
      total: 60,
      segments: [
        { label: 'Exact', count: 44, color: teal },
        { label: 'Within 7×10⁻¹⁸', count: 16, color: tealMid },
      ],
      slots: [0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 1, 1, 0, 0, 0, 1, 1, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0],
    },
    result: '60 of 60 time points: replicate 3 = mean',
  },
  // PMC12092653, 41467_2025_59955_MOESM6_ESM.xlsx, sheet Figure S8, D:W (20 curves, tau in ps,
  // rows 5–504). TBME-FB135 K = (MeTHF-FB135 J + TMOS-FB135 D) / 2 within 5e-6 at 496 of 496 lags
  // (exact at 263), MeTHF-FB135 J = (MeTHF-CFH I + TBME-FB135 K) / 2 at 496 of 496 (5e-6), and
  // DMC-FB123 S = (TMOS-FB135 D + DME-FB123 F) / 2 at 414 of 414 (6.4e-6). No formulas.
  // Example row 60 (3.82 ps).
  8531: {
    title: 'TBME-FB135 · 3.8 ps', source: 'Fig. S8 · row 60',
    inputs: ['0.61883', '0.62425'], cells: ['J60', 'D60', 'K60'], value: '0.62154',
    note: 'All 496 lags within 5×10⁻⁶',
    groups: [],
    partition: {
      label: 'All 20 autocorrelation curves in Fig. S8',
      total: 20,
      segments: [{ label: 'Midpoint of two other curves', count: 3, color: teal }],
      slots: [-1, -1, -1, -1, -1, -1, 0, 0, -1, -1, -1, -1, -1, -1, -1, 0, -1, -1, -1, -1],
    },
    result: '3 of 20 curves are midpoints of two others',
  },
  // PMC10770330, 41467_2023_44638_MOESM13_ESM.xlsx, calcium traces (rows 3–149 and 3–150). Supp. Fig. 10
  // (154 worms, six genotypes): AIZ::HisCl1 + His worm 11 CA = (BZ + CB) / 2 and worm 20 CJ = (CH + CI) / 2
  // at 147 of 147 points, AIZ::PHminiSOG no light worm 14 FG = (FF + FH) / 2. Supp. Fig. 15 (209 worms,
  // eight genotypes): avr-15 worms 22 IO and 24 IQ, avr-15; RIM::avr-15 worms 23 JP and 25 JR, 148 of 148
  // points each, to the 6–7 digits stored (≤4e-7). 1,033 points. No other adjacent triple matches.
  // Formulas elsewhere are summary AVERAGEs. Example CA3.
  8525: {
    title: 'Worm 11 · +His', source: 'Supp. Fig. 10 · row 3',
    inputs: ['−0.00148173', '0.0142834'], cells: ['BZ3', 'CB3', 'CA3'], value: '0.00640084',
    note: 'Mean 0.006400835 · stored 0.00640084',
    groups: [['Supp. Fig. 10', 3, 154], ['Supp. Fig. 15', 4, 209]],
    result: '7 of 363 worms are means of two others',
  },
  // PMC12537927, 41467_2025_64302_MOESM4_ESM.xlsx, no formulas. Supp. Fig. 8f (F.Sup. 8f B:E rows 4–9):
  // mouse 3 (Naive) or 4 (HDM) is the mean of the earlier mice in 4 of 4 groups (195,000 and 170,000
  // exact; 3,286,666.667 and 2,336,666.667 to 3 places). Same in 8d (3 of 3 non-zero groups; Il24−/−
  // Naive is all 0) and 8e (4 of 4). Supp. Fig. 8g B:W rows 4–9: 24 readouts, 13 exact, 10 to the printed
  // places and Il24−/− HDM neutrophils 27.64 against a mean of 27.6333 (0.0067 off). Example B4:B6.
  8733: {
    title: 'WT-Naive · BALF', source: 'Supp. Fig. 8f · mouse 3',
    inputs: ['155,000', '235,000'], cells: ['B4', 'B5', 'B6'], value: '195,000',
    note: 'Mouse 3 = mean of mice 1 and 2',
    groups: [],
    partition: {
      label: 'All 24 readouts in Supp. Fig. 8g',
      total: 24,
      segments: [
        { label: 'Exact', count: 13, color: teal },
        { label: 'Rounded', count: 10, color: tealMid },
        { label: '0.007 off', count: 1, color: tealLight },
      ],
      slots: [
        0, 0, 0, 0, 0, 0,
        0, 0, 0, 0, 1, 0,
        1, 1, 1, 1, 1, 1,
        0, 1, 1, 0, 1, 2,
      ],
    },
    result: '24 of 24 readouts within 0.007 of the mean',
  },
  // PMC12227724, 41467_2025_61424_MOESM8_ESM.xlsx, sheet Figure 1, Fig. 1a B:M, rows 3–5388 (5,386
  // readings). M =AVERAGE(K:L) and L =K*1.01 are live formulas in 5,386 of 5,386 rows; J = (H + I) / 2
  // (stored, 1e-12) in 5,386 of 5,386 with I = 1.1, 1.4, 1.2, 0.9 × H exactly in rows 3–1194, 1195–1600,
  // 1601–2012, 2013–5388. B:G are raw. Fig. 1c AL =AK*1.05, AM =AVERAGE(AK:AL) in 260 rows (11,292
  // formulas in all). Figure 2a K = 2 × H within 1e-5 in 2,419 of 2,420 rows. Example row 3.
  8605: {
    title: 'Heat-killed cells · 0 h', source: 'Fig. 1a · row 3',
    inputs: ['0.699151', '0.706142'], cells: ['K3', 'L3', 'M3'], value: '0.702647',
    note: 'Live =AVERAGE(K3:L3) · L3 =K3*1.01',
    groups: [],
    partition: {
      label: 'All 12 replicate columns in Fig. 1a',
      total: 12,
      segments: [
        { label: 'Mean of two others', count: 2, color: teal },
        { label: 'Scaled copy', count: 2, color: tealMid },
      ],
      slots: [-1, -1, -1, -1, -1, -1, -1, 1, 0, -1, 1, 0],
    },
    result: '4 of 12 columns derived · all 5,386 rows',
  },
  // PMC10502109, 41467_2023_41392_MOESM13_ESM.xlsx, sheet Fig. 3a, FBA, pFBA and RELATCH in C:E, I:K,
  // O:Q, U:W, AB:AD and AI:AK. RELATCH = (FBA + pFBA) / 2 within 1e-12 in 333 of 401 triples: aerobic
  // glucose 58 of 75, aerobic xylose 72 of 74, anaerobic glucose 46 of 77, anaerobic xylose 61 of 71
  // (E. coli, 237 of 297), B. subtilis 30 of 30, yeast 66 of 74. Another 63 differ from the mean by a
  // multiple of 0.001 (396 of 401); 5 do neither. No formulas. Example row 2 (R_ICL, aerobic xylose).
  8883: {
    title: 'R_ICL · aerobic xylose', source: 'Fig. 3a · row 2',
    inputs: ['0.1007825', '0.10045'], cells: ['I2', 'J2', 'K2'], value: '0.10061625',
    note: '63 more are the mean plus a round offset',
    groups: [['E. coli', 237, 297], ['B. subtilis', 30, 30], ['Yeast', 66, 74]],
    result: '333 of 401: RELATCH = mean(FBA, pFBA)',
  },
  // PMC12915943, pone.0340801.s001.xlsx, sheet Fig.3 (no formulas). Four blocks of five models
  // (Accuracy B3:F7, Precision B13:F17, Recall B23:F27, F1-score B34:F38), 20 rows of five runs.
  // All 20 rows ascend and Run 1 + Run 5 = Run 2 + Run 4 = 2 × Run 3 (= 2 × Mean) to the three printed
  // places; 11 of 20 are exact equal-step progressions. Example Accuracy CNN, row 4.
  9362: {
    title: 'CNN · accuracy', source: 'Fig. 3 · row 4',
    inputs: ['0.919', '0.935'], cells: ['B4', 'F4', 'D4'], value: '0.927',
    note: 'Runs 2 and 4 also average to run 3',
    groups: [],
    partition: {
      label: 'All 20 rows (5 models × 4 metrics)',
      total: 20,
      segments: [
        { label: 'Even steps', count: 11, color: teal },
        { label: 'Uneven steps', count: 9, color: tealMid },
      ],
      slots: [1, 0, 0, 0, 1, 1, 0, 1, 0, 0, 0, 1, 0, 1, 0, 1, 1, 1, 0, 0],
    },
    result: '20 of 20 rows: run 3 = mean of runs 1, 5',
  },
  // PMC12818665, pone.0339178.s001.csv (150 rows). TNF_alpha_Unstable_Branch (D) = (Forward B +
  // Backward C) / 2 exactly (error 0.0) in 150 of 150 rows. Forward 0.014375–0.014407 nM, backward
  // 0.014375–0.014405 nM; largest gap 1.53e-5, median 8.8e-7. Example CSV line 48 (gamma_T10 = 0.0601).
  9360: {
    title: 'TNF-α · γT10 = 0.06', source: 'Fig. 2 · line 48',
    inputs: ['0.014387404', '0.014388410'], cells: ['B48', 'C48', 'D48'], value: '0.014387907',
    note: 'Largest sweep gap 0.000015 nM',
    groups: [],
    partition: {
      label: 'All 150 points on the unstable branch',
      total: 150,
      segments: [{ label: 'Exact mean of forward and backward', count: 150, color: teal }],
    },
    result: '150 of 150 points: mean of the two sweeps',
  },
  // PMC13108814, pone.0347771.s001.xlsx, sheets Table 1 (C2:E46), Table 2 (C2:E21), Table 3 (C2:E9),
  // no formulas. Value 1 + Value 3 = 2 × Value 2 to 1e-9 in 73 of 73 rows; 64 have three different
  // values and 9 are three equal values. Example Table 1 row 2 (GBF, water activity).
  9364: {
    title: 'GBF · water activity', source: 'Table 1 · row 2',
    inputs: ['0.535', '0.537'], cells: ['C2', 'E2', 'D2'], value: '0.536',
    note: 'Value 2 = mean of values 1 and 3',
    groups: [],
    partition: {
      label: 'All 73 rows in Tables 1–3',
      total: 73,
      segments: [
        { label: 'Three distinct', count: 64, color: teal },
        { label: 'Three equal', count: 9, color: tealLight },
      ],
      slots: [
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0,
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        0, 0, 0, 0, 0, 0, 0,
      ],
    },
    result: '73 of 73 rows: middle = mean of outer two',
  },
  // PMC13016327, pone.0345537.s001.xlsx. Third replicate vs (rep 1 + rep 2) / 2: Tiller Bud Length and
  // Weight rows 29–36 (24 triples D:F, G:I, J:L, all + 0.2; L29:L36 are live =(J+K)/2+0.2), ATPase
  // rows 2–33 (E:G, 32 of 32, exact to 5.2e-14), Hormone C:E and F:H in 12 rows per block: IAA 24 (+0.025),
  // ABA 24 (−0.015), ACC 22 (−0.015; two others differ), Z+ZR 24 (five round offsets). Example ATPase row 2.
  9363: {
    title: 'ATPase · V1 · CK · 0 d', source: '2022 · row 2',
    inputs: ['8.485217', '8.411888'], cells: ['E2', 'F2', 'G2'], value: '8.448552',
    note: 'Tiller L29:L36: live =(J+K)/2+0.2',
    groups: [],
    partition: {
      label: 'All 152 third replicates in four sheets',
      total: 152,
      segments: [
        { label: 'Mean', count: 32, color: teal },
        { label: 'One offset', count: 94, color: tealMid },
        { label: 'Varied', count: 24, color: tealLight },
      ],
      slots: [
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
        -1, -1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
      ],
    },
    result: '150 of 152 third values: mean ± offset',
  },
  // PMC12822970, pone.0339459.s001.zip → S1 File/minimal data set/Fig.8.xlsx, Sheet1, Fig. 8b rows
  // 43–49 (pH 10), 56–62 (pH 7), 69–75 (pH 4); D:H = five parallel results, B = Tenacity, no formulas.
  // All 21 rows ascend with x1 + x5 = x2 + x4 = 2 × x3 to 1e-9; B = x3 in 20 rows (pH 10, 40 min: B 39.248,
  // x3 39.246). Example pH 10, 10 min (row 44).
  9361: {
    title: 'pH 10 · 10 min', source: 'Fig. 8b · row 44',
    inputs: ['33.468', '36.068'], cells: ['D44', 'H44', 'F44'], value: '34.768',
    note: 'Runs 2 and 4 also average to run 3',
    groups: [],
    partition: {
      label: 'All 21 rows (7 times × 3 pH)',
      total: 21,
      segments: [
        { label: 'Run 3 = stored mean', count: 20, color: teal },
        { label: 'Mean 0.002 off', count: 1, color: tealLight },
      ],
      slots: [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    },
    result: '21 of 21 rows: run 3 = mean of runs 1, 5',
  },
  // PMC11563670, jci-134-181314-s017.xlsx, sheet Figure 1, Fig. 1C rows 2–7 (0–120 h), no formulas.
  // Vector E = (F + G) / 2 in 6 of 6 rows; nPD-L1 H = (I + J) / 2 in 4 of 6 (24, 48, 96, 120 h).
  // Example Vector 120 h (row 7): sample SD of E:G 15.0, of F:G alone 21.2.
  8790: {
    title: 'Vector · 120 h', source: 'Fig. 1C · row 7',
    inputs: ['108', '138'], cells: ['F7', 'G7', 'E7'], value: '123',
    note: 'SD 15.0 with it · 21.2 without',
    groups: [],
    partition: {
      label: 'All 12 time points, 0 to 120 h',
      total: 12,
      segments: [
        { label: 'Vector', count: 6, color: teal },
        { label: 'nPD-L1', count: 4, color: tealMid },
      ],
      slots: [0, 0, 0, 0, 0, 0, -1, 1, 1, -1, 1, 1],
    },
    result: '10 of 12 points: rep 1 = mean of 2, 3',
  },
  // PMC12180509, sciadv.adr7960_dataset_s1.zip → adr7960_dataset_s1.xlsx, sheet Figure 7 (no formulas).
  // Type II Fig. 7C F7:H113 (107 time points, 0 to 93.5 s): H (Mouse 2, Slice 1) = (F + G) / 2 within
  // 5.0e-9, and AS:AU (Fig. 7G) repeats the block. The Type I and No-response triples match in 0 rows.
  8554: {
    title: 'Ca²⁺ trace · Type II', source: 'Fig. 7C · 0 s',
    inputs: ['0.0079444', '−0.0198166'], cells: ['F7', 'G7', 'H7'], value: '−0.0059361',
    note: 'Fig. 7G repeats it in AS:AU',
    groups: [],
    partition: {
      label: 'All 107 time points, 0 to 93.5 s',
      total: 107,
      segments: [{ label: 'Mouse 2 = mean of the Mouse 1 slices', count: 107, color: teal }],
    },
    result: '107 of 107: Mouse 2 = mean of Mouse 1',
  },
  // PMC13076227, 41592_2026_3023_MOESM22_ESM.xlsx, sheets 5d and Ext 8d, no formulas. Repeat 3 (D, T)
  // = (repeat 1 + repeat 2) / 2 within 5.6e-16 at 8 angles in Control (B:D) and SeeDB-Live (R:T) of
  // each sheet: 32 of 32. No other adjacent triple matches. Example Control 0°, 5d row 3.
  8524: {
    title: 'Control · 0°', source: 'Fig. 5d · row 3',
    inputs: ['0.0247140', '0.0734556'], cells: ['B3', 'C3', 'D3'], value: '0.0490848',
    note: '16 repeats per angle · only repeat 3',
    groups: [],
    partition: {
      label: 'All 32 angles, Control and SeeDB-Live',
      total: 32,
      segments: [
        { label: 'Fig. 5d', count: 16, color: teal },
        { label: 'Ext. Fig. 8d', count: 16, color: tealMid },
      ],
    },
    result: '32 of 32: repeat 3 = mean of 1 and 2',
  },
  // PMC11850603, 41467_2025_57026_MOESM3_ESM.xlsx, sheet Fig.S9, Fig. S9f X:AI rows 5–2014 (2,010
  // points, no formulas). AH (10.9 GPa×2) = (AG 9.0 GPa×2 + AI 11.9 GPa×5) / 2 within 5.0e-6 at 2,010
  // of 2,010; no other column triple of the 11 spectra matches. Example row 5.
  8784: {
    title: '10.9 GPa×2 · PL', source: 'Fig. S9f · row 5',
    inputs: ['3.70289', '2.79327'], cells: ['AG5', 'AI5', 'AH5'], value: '3.24808',
    note: 'Columns labelled ×2 and ×5 · hardcoded',
    groups: [],
    partition: {
      label: 'All 11 pressure spectra in Fig. S9f',
      total: 11,
      segments: [{ label: 'Mean of the 9.0 and 11.9 GPa spectra', count: 1, color: teal }],
      slots: [-1, -1, -1, -1, -1, -1, -1, -1, -1, 0, -1],
    },
    result: '2,010 of 2,010 points = mean of two',
  },
  // PMC12583774, 41467_2025_64674_MOESM4_ESM.xlsx, sheet supplementary figure 3, C3 rows 7–14 (eight
  // doses). Third entry = mean of the first two in J:L and P:R (within 1.4e-14) and V:X and AB:AD
  // (within 5.0e-8): 32 of 32; D:F is not (0 of 8). Averages, SD and SEM in M:O etc. are live formulas
  // over all three. Example P7:R7 (20 μM, 37.5 μM SAM): SD 6.40 with three, 9.05 with the first two.
  4828: {
    title: 'C3 · 37.5 μM SAM', source: 'Supp. Fig. 3 · row 7',
    inputs: ['81.701', '94.5065'], cells: ['P7', 'Q7', 'R7'], value: '88.10375',
    note: 'SD 6.40 with it · 9.05 without',
    groups: [],
    partition: {
      label: 'All 5 C3 curves · 8 doses each',
      total: 40,
      segments: [
        { label: 'Within 1.4×10⁻¹⁴', count: 16, color: teal },
        { label: 'Within 5×10⁻⁸', count: 16, color: tealMid },
      ],
      slots: [
        -1, -1, -1, -1, -1, -1, -1, -1,
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
      ],
    },
    result: '32 of 40 sets: third entry = mean of two',
  },
  // PMC12638898, 41467_2025_65217_MOESM7_ESM.xlsx, no formulas. Supplementary Figure8 C4:E8 (five
  // LAM concentrations) and Supplementary Figure28 C4:E9 (six silane concentrations): the second
  // replicate (D) is the exact midpoint of the first and third (C, E) in 11 of 11 rows, and F (avg)
  // and G (std) are stored numbers, with G = D − C. Supp. Fig. 28 rows 8 and 9 reach 101.4% and
  // 101.2% in E8 and E9, above a 100% transport rate. Example Supp. Fig. 28 row 8.
  8796: {
    title: 'Transport · 0.5% silane', source: 'Supp. Fig. 28 · row 8',
    inputs: ['95.6', '101.4'], cells: ['C8', 'E8', 'D8'], value: '98.5',
    note: 'Rep 3 reads 101.4% · above 100',
    groups: [],
    partition: {
      label: 'All 11 rows in Supp. Figs. 8 and 28',
      total: 11,
      segments: [
        { label: 'Supp. Fig. 8', count: 5, color: teal },
        { label: 'Supp. Fig. 28', count: 6, color: tealMid },
      ],
    },
    result: '11 of 11 rows: rep 2 = mean of 1, 3',
  },
  // PMC12271380, 41467_2025_61474_MOESM5_ESM.xlsx, sheet Figure 4, Fig. 4i T5:AB34, 270 integer
  // constants, no formulas. 2T = U + V, 2X = W + Y and 2Z = AA + AB exactly in all 30 rows of H2O
  // (T:V), BHB-1 (W:Y) and BHB-2 (Z:AB): 90 of 90 triples. Example H2O row 5.
  4837: {
    title: 'H2O · row 5', source: 'Fig. 4i · T5:V5',
    inputs: ['3,090', '3,758'], cells: ['U5', 'V5', 'T5'], value: '3,424',
    note: 'Rep 1 = mean of reps 2 and 3',
    groups: [],
    partition: {
      label: 'All 90 triples in Fig. 4i',
      total: 90,
      segments: [
        { label: 'H2O', count: 30, color: teal },
        { label: 'BHB-1', count: 30, color: tealMid },
        { label: 'BHB-2', count: 30, color: tealLight },
      ],
    },
    result: '90 of 90 triples: one value is a mean',
  },
  // PMC12675509, 41467_2025_66282_MOESM4_ESM.xlsx, sheet Fig. 1i, TC-1 O3:W8 (six treatments, three
  // siRNAs, no formulas). Replicate 3 = (replicate 1 + 2) / 2 in 18 of 18 triples: sicon O:Q,
  // siHMGCR#1 R:T, siHMGCR#2 U:W (exact to 1e-14; T5 4.205 and W7 37.025 sit on the half step). The
  // B16 triples D:L match in 0 of 18. P3 RSL3 two-sided unpaired t-test against sicon: siHMGCR#1
  // P = 0.00412 with three, 0.0763 with two; siHMGCR#2 0.00338 and 0.0693. Example R7:T7.
  8802: {
    title: 'TC-1 RSL3 · siHMGCR#1', source: 'Fig. 1i · row 7',
    inputs: ['26.54', '34.46'], cells: ['R7', 'S7', 'T7'], value: '30.5',
    note: 'P = 0.004 · 0.076 without it',
    groups: [],
    partition: {
      label: 'All 18 TC-1 triples in Fig. 1i',
      total: 18,
      segments: [
        { label: 'sicon', count: 6, color: teal },
        { label: 'siHMGCR#1', count: 6, color: tealMid },
        { label: 'siHMGCR#2', count: 6, color: tealLight },
      ],
    },
    result: '18 of 18 triples: rep 3 = mean of 1, 2',
  },
  // PMC11515964, pbio.3002838.s015.xlsx, sheet Fig 1D N2:Y8 (no formulas): CMKLR1-βarr1-C9 N:P,
  // CMKLR1-βarr2-C9 Q:S, GPR1-βarr1-C9 T:V and GPR1-βarr2-C9 W:Y, seven doses (log −4 to −10) each.
  // Replicate 3 = (replicate 1 + 2) / 2 within 0.33 (on values to 4.1e6) in 28 of 28 rows (exact in
  // 10). The chemerin curves B:M have three distinct values. A midpoint third value leaves the mean
  // and cuts the SD by 29.3% and the SEM by 42.3% against two readings. Example N2:P2.
  8789: {
    title: 'CMKLR1-βarr1 · C9', source: 'Fig. 1D · log −4',
    inputs: ['3,812,207', '3,863,693'], cells: ['N2', 'O2', 'P2'], value: '3,837,950',
    note: 'Rep 3 = mean · SEM bars 42% smaller',
    groups: [],
    partition: {
      label: 'All 28 C9 rows in Fig. 1D',
      total: 28,
      segments: [
        { label: 'CMKLR1 curves', count: 14, color: teal },
        { label: 'GPR1 curves', count: 14, color: tealMid },
      ],
    },
    result: '28 of 28 rows: rep 3 = mean of 1, 2',
  },
  // PMC13550616, 41467_2026_76544_MOESM8_ESM.xlsx, sheet Figure 7, Fig. 7A rows 3–10 (eight proteins),
  // no formulas. NC knockdown B:D and NC overexpression L:N: rep 3 = 1.00 and rep 1 + rep 2 = 2.00 in
  // 16 of 16 rows, so the third value is also the mean. Example cGAS B3:D3.
  8803: {
    title: 'cGAS · NC', source: 'Fig. 7A · row 3',
    inputs: ['0.97', '1.03'], cells: ['B3', 'C3', 'D3'], value: '1.00',
    note: 'Rep 3 = 1.00 · reps 1 + 2 = 2.00',
    groups: [],
    partition: {
      label: 'All 16 control triples in Fig. 7A',
      total: 16,
      segments: [
        { label: 'Knockdown NC', count: 8, color: teal },
        { label: 'Overexpression NC', count: 8, color: tealMid },
      ],
    },
    result: '16 of 16 controls: rep 3 = 1.00',
  },
  // PMC11374996, 41467_2024_52193_MOESM6_ESM.xlsx, no formulas on these sheets. Figure 4g B15:D21
  // (seven groups): one replicate = the mean of the other two in 7 of 7 (Mock rep 2, the rest rep 3,
  // within 5e-6). Supplementary Figure 8a B2:D6 and 8b G2:I8: 3 of 3 and 7 of 7 non-zero groups within
  // 1e-6; Nontarget and NPC1−/− in 8a are all 0. Unpaired t-test NPC1−/− (51.60498, 49.855, 50.72999)
  // vs Nontarget: P = 8.05e-8 with three, 3.47e-4 with two. Example Figure 4g row 17.
  8634: {
    title: 'NPC1−/− vs Nontarget', source: 'Fig. 4g · row 17',
    inputs: ['51.60498', '49.855'], cells: ['B17', 'C17', 'D17'], value: '50.72999',
    note: 'P = 8.0×10⁻⁸ · 3.5×10⁻⁴ without it',
    groups: [],
    partition: {
      label: 'All 19 groups in Fig. 4g and Supp. 8',
      total: 19,
      segments: [
        { label: 'Fig. 4g', count: 7, color: teal },
        { label: 'Supp. 8a', count: 3, color: tealMid },
        { label: 'Supp. 8b', count: 7, color: tealLight },
      ],
      slots: [0, 0, 0, 0, 0, 0, 0, -1, -1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 2],
    },
    result: '17 of 19 groups hold a mean replicate',
  },
  // PMC12982132, 41592_2026_3006_MOESM15_ESM.xlsx, sheet ExtDataFig3f BB:BG (nLightR2-SmBiT, six
  // replicates, rows 5–64, 0 to 1,018.2 s, no formulas). BE (Rep 4) = (BF + BG) / 2 within 5.0e-7 at
  // 60 of 60 points (exact at 31). ExtDataFig3g P5:P10 equal the BB:BG means of rows 25–64; Welch P of
  // P5:P10 against N5:N8 is 6.02615e-13, 8.22713e-13 without P8. Example row 5.
  4847: {
    title: 'nLightR2 · β-arrestin2', source: 'Ext. Data 3f · 0 s',
    inputs: ['0.991684', '1.001584'], cells: ['BF5', 'BG5', 'BE5'], value: '0.996634',
    note: 'P 6.0×10⁻¹³ with it · 8.2×10⁻¹³ without',
    groups: [],
    partition: {
      label: 'All 60 time points, 0 to 1,018 s',
      total: 60,
      segments: [
        { label: 'Exact', count: 31, color: teal },
        { label: 'Off by 5×10⁻⁷', count: 29, color: tealMid },
      ],
      slots: [0, 1, 1, 1, 1, 1, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0, 1, 0, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 1],
    },
    result: '60 of 60 points: Rep 4 = mean of 5, 6',
  },
  // PMC11602027, pbio.3002491.s014.xlsx, sheet Figure S4G A4:G9 (six strains, no formulas). − MBC
  // replicate 3 (D) = (B + C) / 2 to 1e-14 in 6 of 6 strains; the + MBC triples E:G match in 0 of 6.
  // Example rgf1ΔPH, row 7.
  8801: {
    title: 'rgf1ΔPH · − MBC', source: 'Fig. S4G · row 7',
    inputs: ['2.654867257', '3'], cells: ['B7', 'C7', 'D7'], value: '2.8274336285',
    note: 'Rep 3 = mean of reps 1 and 2',
    groups: [],
    partition: {
      label: 'All 12 strain–condition triples',
      total: 12,
      segments: [{ label: '− MBC', count: 6, color: teal }],
      slots: [0, 0, 0, 0, 0, 0, -1, -1, -1, -1, -1, -1],
    },
    result: '6 of 12 triples · every − MBC strain',
  },
}

function ease(p: number, start: number, duration: number) {
  const t = Math.min(1, Math.max(0, (p - start) / duration))
  return t * t * (3 - 2 * t)
}

// Aggregate tallies are grouped by outcome, not by spreadsheet position.
function Tally({ total, filled, columns, width, height }: {
  total: number; filled: number; columns: number; width: number; height: number
}) {
  const dx = width / columns
  const dy = height / Math.ceil(total / columns)
  const gap = Math.min(4, dx * 0.22)
  const cells = Array.from({ length: total }, (_, i) =>
    `M${(i % columns) * dx} ${Math.floor(i / columns) * dy}h${dx - gap}v${dy - gap}h-${dx - gap}Z`)
  return (
    <>
      <path fill="#e3dfd6" d={cells.join('')} />
      <path fill={teal} d={cells.slice(0, filled).join('')} />
    </>
  )
}

function Groups({ groups, layout, scan, count }: {
  groups: Midpoint['groups']; layout?: 'grid'; scan: number; count: number
}) {
  return (
    <>
      {groups.map(([label, matches, n], i) => {
        if (layout === 'grid') return (
          <g key={label} transform={`translate(${23 + i * 65} 122)`}>
            <Tally total={n} filled={Math.max(0, count - i * n)} columns={10} width={54} height={54} />
            <text x="26" y="69" fontSize="11.5" fill={muted}>{label}</text>
          </g>
        )
        const checked = Math.min(1, Math.max(0, scan * groups.length - i))
        const filled = Math.min(matches, Math.floor(checked * n))
        // Allow space for three-digit counts and wrap tallies at two units per cell.
        const width = Math.min(n >= 100 ? 140 : 148, n * 16)
        const columns = Math.ceil(n / Math.ceil(2 * n / width))
        return (
          <g key={label} transform={`translate(18 ${115 + (i + 0.5) * 83 / groups.length})`}>
            <text textAnchor="start" y="5" fontSize="13" fill={muted}>{label}</text>
            <g transform="translate(104 -6)">
              <Tally total={n} filled={filled} columns={columns} width={width} height={15} />
            </g>
            <text x="324" y="5" fontFamily={mono} fontSize="13" textAnchor="end" fill={filled ? teal : muted}>
              {checked > 0 ? filled : '–'} / {n}
            </text>
          </g>
        )
      })}
    </>
  )
}

function PartitionBar({ partition, scan }: { partition: Partition; scan: number }) {
  const { label, total, segments, slots } = partition
  const ordered: number[] = slots
    ? slots
    : [
        ...segments.flatMap((seg, segIdx) => Array.from({ length: seg.count }, () => segIdx)),
        ...Array.from({ length: Math.max(0, total - segments.reduce((s, x) => s + x.count, 0)) }, () => -1),
      ]
  const matchedTotal = ordered.filter(seg => seg >= 0).length
  const checkedCount = Math.floor(scan * total)
  const matchedSoFar = ordered.slice(0, checkedCount).filter(seg => seg >= 0).length
  const barWidth = 324
  const gap = total <= 10 ? 4 : total <= 40 ? 2.5 : 0.6
  const cellWidth = (barWidth - gap * (total - 1)) / total
  const legendOffsets = segments.reduce<number[]>((acc, _, i) => {
    if (i === 0) return [0]
    const prev = segments[i - 1]
    const prevWidth = 24 + (`${prev.label} (${prev.count})`).length * 6.2
    return [...acc, acc[i - 1] + prevWidth]
  }, [])
  return (
    <g textAnchor="start">
      <text x="18" y="134" fontSize="12.5" fill={muted}>{label}</text>
      <text x="342" y="134" textAnchor="end" fontFamily={mono} fontSize="13.5" fontWeight="650"
        fill={matchedSoFar ? teal : muted}>
        {scan > 0 ? matchedSoFar : '–'} / {total}
      </text>
      <g transform="translate(18 143)">
        {ordered.map((segIdx, i) => {
          const x = i * (cellWidth + gap)
          const active = i < checkedCount && segIdx >= 0
          return (
            <rect key={i} x={x} y="0" width={cellWidth} height="22" rx="2.5"
              fill={active ? segments[segIdx].color : '#e3dfd6'} />
          )
        })}
      </g>
      <g transform="translate(18 184)" fontSize="11.5" fill={muted}>
        {segments.map((seg, i) => (
          <g key={seg.label} transform={`translate(${legendOffsets[i]} 0)`} opacity={matchedSoFar === matchedTotal || scan > 0 ? 1 : 0.7}>
            <rect y="-8.5" width="9" height="9" rx="1.8" fill={seg.color} />
            <text x="13.5" y="0">{seg.label} ({seg.count})</text>
          </g>
        ))}
      </g>
    </g>
  )
}

function MidpointScene({ item, progress }: { item: Midpoint; progress: number }) {
  const { title, source, cells, inputs, value, groups, partition, result } = item
  const travel = ease(progress, 0.06, 0.23)
  const reveal = ease(progress, 0.27, 0.1)
  const scan = ease(progress, 0.36, 0.54)
  const total = partition ? partition.total : groups.reduce((sum, [, , n]) => sum + n, 0)
  const count = Math.floor(scan * total)
  return (
    <g>
      <text x="18" y="24" fontWeight="650" fontSize="15">{title}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <path d="M18 34H342 M18 115H342 M18 198H342" stroke={rule} />
      <path d="M65 88H295 M180 82V94" stroke="#b8afa4" />
      <g textAnchor="middle">
        {inputs.map((input, i) => {
          const x = i ? 295 : 65
          const point = x + (180 - x) * travel
          return (
            <g key={input}>
              <text x={x} y="52" fill={muted}>{cells[i]}</text>
              <text x={x} y="73" fontFamily={mono} fontSize="15">{input}</text>
              <circle cx={x} cy="88" r="3.5" />
              <path d={`M${x} 88H${point}`} stroke={orange} strokeWidth="2" />
              <circle cx={point} cy="88" r="4" fill={orange} />
              {item.errorBar && <text x={i ? 238 : 122} y="106" fill={orange}>{i ? '+' : '−'}{item.errorBar}</text>}
            </g>
          )
        })}
        <text x="180" y="52" fill={teal} fontWeight="600">{item.formula === 'geometric' ? 'Geometric mean' : 'Halfway'} · {cells[2]}</text>
        <text x="180" y="73" fontSize="15" fontWeight="600" fill={teal} fontFamily={mono}>{reveal ? value : '?'}</text>
        <circle cx="180" cy="88" r={5 * reveal} fill={teal} />
        {item.note && <text x="180" y="108" fontSize="13" fill={muted}>{item.note}</text>}
        {partition
          ? <PartitionBar partition={partition} scan={scan} />
          : <Groups groups={groups} layout={item.layout} scan={scan} count={count} />}
      </g>
      <text x="18" y="224" fill={teal} fontSize="14" fontWeight="600">
        {item.layout === 'grid' ? (
          <><tspan fontFamily={mono} fontSize="16">{count} / {total}</tspan><tspan dx="9">{result}</tspan></>
        ) : scan === 1 ? result : 'How often does this repeat?'}
      </text>
    </g>
  )
}

// A row where some replicate cells equal the mean of the cells that remain.
type Imputed = {
  title: string
  source: string
  measured: [cell: string, value: number][]
  copies: string[]
  groups: Midpoint['groups']
  partition?: Partition
  // Decimal places for the printed mean.
  digits?: number
  // Replaces the default "equals the mean of the other n" line.
  detail?: string
  result: string
}

const imputed: Record<number, Imputed> = {
  // PMC11926090, 41467_2025_58090_MOESM6_ESM.xlsx, Fig. 3a row 5 (wheat −N−N).
  // D5 and F5 equal the mean of C5, E5, G5 and H5, as do 55 cells in 31 of the
  // 54 rows of Fig. 3a-c (18, 18, 13) and Fig. S6a-c (4, 1, 1).
  8521: {
    title: 'Wheat −N−N · nirK', source: 'Fig. 3a · row 5',
    measured: [['C5', 8181989.340723133], ['E5', 12810593.007195832], ['G5', 8421700.231959246], ['H5', 7046443.511554447]],
    copies: ['D5', 'F5'],
    groups: [['Fig. 3a · nirK', 9, 9], ['Fig. 3b · nirS', 9, 9], ['Fig. 3c · nosZ', 7, 9], ['Fig. S6a–c', 6, 27]],
    result: '55 cells equal their row mean · 31 of 54 rows',
  },
  // PMC10611727, 41467_2023_42663_MOESM3_ESM.xlsx, sheet Supplementary Data 9. Treated
  // replicates H:L (S. microadriaticum) and T:X (B. minutum), rows 5–68: replicate 5
  // equals the mean of 1–4 within 1e-9 in 61 of 64 and 64 of 64 rows (exceptions rows
  // 17, 40, 52). Untreated B:F and N:R: 0 of 128. Example row 18, L18.
  4798: {
    title: 'Glucose · S. microadriaticum', source: 'Supp. Data 9',
    measured: [['H18', 4.619073691], ['I18', 4.184552074], ['J18', 3.951381221], ['K18', 4.269555343]],
    copies: ['L18'],
    digits: 6,
    groups: [['S. microadr.', 61, 64], ['B. minutum', 64, 64], ['Untreated', 0, 128]],
    result: 'Treated 5th values: 125 of 128 are means',
  },
  // PMC11882788, 41467_2025_57574_MOESM4_ESM.xlsx, sheet Fig.2b rows 3–120, C:G. In 59
  // NCD rows (odd) C = mean(D:G); in 59 WD rows (even) G = mean(C:F), to 5e-15 relative.
  // Example row 59, Mφ10 NCD.
  8516: {
    title: 'Mφ10 · NCD', source: 'Fig. 2b · row 59',
    measured: [['D59', 0.0952394745608064], ['E59', 0.114314097021652], ['F59', 0.106421333996395], ['G59', 0.086352181445897]],
    copies: ['C59'],
    digits: 6,
    groups: [],
    partition: {
      label: 'All 118 rows in Fig. 2b',
      total: 118,
      segments: [
        { label: 'NCD · replicate I', count: 59, color: teal },
        { label: 'WD · replicate V', count: 59, color: tealMid },
      ],
      slots: Array.from({ length: 118 }, (_, i) => i % 2),
    },
    result: '118 of 118 rows: one of five is the mean',
  },
  // PMC12815649, 41380_2025_3150_MOESM3_ESM.xlsx, sheet Figure 5H-K. Live formulas replace four
  // mouse rows: Fig. 5I (n = 12) F7 =AVERAGE(F5:F6) and F11 =AVERAGE(F7:F10), which includes F7;
  // Fig. 5J (n = 13) J13 =AVERAGE(J10:J12), shown here; Fig. 5K (n = 11) N14 =AVERAGE(N12:N13).
  // Paired t-test on Fig. 5J: P = 0.0442 with Mouse 10, 0.0819 without it (n = 12).
  8633: {
    title: 'Mouse 10 · Sulp+Quin', source: 'Fig. 5J · post',
    measured: [['J10', -2.7798252415576], ['J11', -2.41528212148091], ['J12', -1.587427149]],
    copies: ['J13'],
    digits: 4,
    groups: [['Fig. 5I', 2, 12], ['Fig. 5J', 1, 13], ['Fig. 5K', 1, 11]],
    result: '4 of 36 mice: 5J P = 0.044, 0.082 without',
  },
  // PMC11496682, 41467_2024_53118_MOESM4_ESM.xlsx, sheet 1 for Fig-1. Fig. 1b B3:S25 (23 weeks,
  // example week 22, row 25): H = mean(B:G) and Q = mean(K:P) in 23 of 23 weeks each, with
  // I = 1.03 H, J = 0.97 H, R = 1.04 Q and S = 0.96 Q. Fig. 1e B29:S34 H and Q = mean in 12 of 12.
  8604: {
    title: 'HFD;vehicle · week 22', source: 'Fig. 1b · row 25',
    measured: [['B25', 52.1], ['C25', 51.4], ['D25', 54.3], ['E25', 54.9], ['F25', 49.8], ['G25', 51.8]],
    copies: ['H25'],
    digits: 4,
    detail: 'H25 = mean of B–G · I25, J25 = 1.03×, 0.97× H25',
    groups: [['Vehicle · 1b', 23, 23], ['AA005 · 1b', 23, 23], ['Fat pads · 1e', 12, 12]],
    result: '58 of 58 rows: mouse 7 = mean of mice 1–6',
  },
  // PMC13645721, 41467_2026_78253_MOESM6_ESM.xlsx, sheet Fig. 3 B3:I53 (Fig. 3c, six traits ×
  // six lines, Tests 1–8, no formulas). Total starch rows 12–17, amylose 30–35 and protein 39–44:
  // Test 8 (I) = mean of Tests 1–5 (B:F) within 4e-9 in 18 of 18 rows, and (G + H) / 2 = the same
  // mean within 2e-9 (starch, protein) or 0.002 (amylose, Tests 6 and 7 at 2 decimals). The other 18 rows
  // (chalkiness, gel consistency, taste) differ from that mean by 0.096 or more. Example row 12 (NIL(KY131)).
  // P for starch NIL(DHX2) vs NIL(DHX2)-PCF3-OX is 0.047 with n = 8 and 0.195 with Tests 1–5.
  8810: {
    title: 'Starch · NIL(KY131)', source: 'Fig. 3c · row 12',
    measured: [['B12', 72.6181], ['C12', 73.07926], ['D12', 74.47602], ['E12', 72.93517], ['F12', 73.66]],
    copies: ['I12'],
    digits: 5,
    detail: 'Test 8 (I12) = mean of B–F · so is (G12 + H12) / 2',
    groups: [],
    partition: {
      label: 'All 36 line–trait rows in Fig. 3c',
      total: 36,
      segments: [
        { label: 'Total starch', count: 6, color: teal },
        { label: 'Amylose', count: 6, color: tealMid },
        { label: 'Protein', count: 6, color: tealLight },
      ],
      slots: [
        -1, -1, -1, -1, -1, -1,
        0, 0, 0, 0, 0, 0,
        -1, -1, -1, -1, -1, -1,
        1, 1, 1, 1, 1, 1,
        2, 2, 2, 2, 2, 2,
        -1, -1, -1, -1, -1, -1,
      ],
    },
    result: '18 of 36 rows: Test 8 = mean of Tests 1–5',
  },
  // PMC10977981, jci-134-166731-s136.xlsx, sheet Fig. 7D, CebpaΔHep O:T (n = 6 mice), 14 liver
  // mRNAs: Cebpa and Spp1 (rows 4–5) and Col1a1 to Ccl2 (rows 20–31). O = mean of P:T within 6e-7 in
  // 13 of 14 genes (Cebpa, Spp1, Timp1, Il1b and Ccl2 to 4.4e-8 or better); Col1a1 O20 = 3.1 against a
  // mean of 3.09. The other three groups (C:H, I:N, U:Z) have 0 of 42. No formulas. Serum OPN (row 15)
  // has six distinct values. Example Timp1, row 22.
  8533: {
    title: 'Timp1 · CebpaΔHep', source: 'Fig. 7D · row 22',
    measured: [['P22', 4.923388626], ['Q22', 2.724315452], ['R22', 2.847550207], ['S22', 5.052994651], ['T22', 8.309839069]],
    copies: ['O22'],
    digits: 9,
    groups: [],
    partition: {
      label: 'All 14 liver genes in CebpaΔHep',
      total: 14,
      segments: [
        { label: 'Within 6×10⁻⁷', count: 13, color: teal },
        { label: 'Col1a1, 0.01 off', count: 1, color: tealLight },
      ],
      slots: [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    },
    result: 'Mouse 1 = mean of mice 2–6 in 14 of 14 genes',
  },
  // PMC11695607, 41467_2024_55452_MOESM4_ESM.zip, Source Data-SI-Fig.-18.xlsx, sheet SI-Fig.18
  // A1:G7, six doses (0 to 100 µM), readings 1–4 in B:E, Mean F and SD G. B = mean of C:E to five
  // places at 6 of 6 doses; F repeats B and G equals the SD of all four (0.06737 against 0.08252 for
  // three at 0 µM). No formulas. No other reading is the mean of the rest. Example row 3 (20 µM).
  5286: {
    title: 'Viability · 20 µM', source: 'SI Fig. 18 · row 3',
    measured: [['C3', 1.05474], ['D3', 0.87258], ['E3', 0.93063]],
    copies: ['B3'],
    digits: 5,
    detail: 'B3 = mean of C3:E3 · F3 repeats B3',
    groups: [],
    partition: {
      label: 'All 6 doses, 0 to 100 µM',
      total: 6,
      segments: [{ label: 'Reading 1 = mean of 2–4', count: 6, color: teal }],
    },
    result: '6 of 6 doses: reading 1 = mean of 2–4',
  },
  // PMC11615375, 41467_2024_54963_MOESM4_ESM.xlsx, sheet Fig 3i B4:L12, eight treatments at pH 7.4
  // (C:G) and 6.5 (H:L), five values each. G (L) = mean of C:F (H:K) within 5e-5 in 15 of 16 groups
  // (largest 1.3e-5); T-AsiG-CPL at pH 7.4 is 80.5291 against a mean of 84.18894 (E12 is 80.53). No
  // other position in any group is the mean of the rest. No formulas. Example CPL pH 7.4, row 6.
  5288: {
    title: 'CPL · pH 7.4', source: 'Fig. 3i · row 6',
    measured: [['C6', 118.9417989], ['D6', 98.27160494], ['E6', 97.77777778], ['F6', 102.5044092]],
    copies: ['G6'],
    digits: 4,
    groups: [],
    partition: {
      label: 'All 16 treatment and pH groups',
      total: 16,
      segments: [
        { label: 'pH 7.4', count: 7, color: teal },
        { label: 'pH 6.5', count: 8, color: tealMid },
      ],
      slots: [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, -1, 1],
    },
    result: '15 of 16 groups: 5th = mean of first 4',
  },
  // PMC12053578, 41467_2025_59490_MOESM4_ESM.xlsx, sheet Figure2, Fig. 2k H64:T73 (no formulas).
  // siGzmB replicates 1–6 in O:T, nine gemcitabine doses in rows 65–73: Rep 6 (T) = mean of O:S to
  // 5 decimals (within 4e-6) in 8 of 9 doses; at 125 ng/mL (row 71) T71 47.72414 is the mean minus
  // 10.00000 (57.72414). The paired siCT Rep 6 differs from its mean by −1.21 to +13.30. Example row 65.
  8548: {
    title: 'siGzmB · 1.95 ng/mL', source: 'Fig. 2k · row 65',
    measured: [['O65', 83.79083], ['P65', 88.94452], ['Q65', 115.6365], ['R65', 96.91797], ['S65', 97.46876]],
    copies: ['T65'],
    digits: 5,
    detail: 'Rep 6 (T65) = mean of Reps 1–5',
    groups: [],
    partition: {
      label: 'All 9 gemcitabine doses in siGzmB',
      total: 9,
      segments: [
        { label: 'Rep 6 = mean', count: 8, color: teal },
        { label: 'Mean − 10', count: 1, color: tealMid },
      ],
      slots: [0, 0, 0, 0, 0, 0, 1, 0, 0],
    },
    result: '9 of 9 doses: Rep 6 comes from Reps 1–5',
  },
  // PMC12582565, elife-89596-fig2-data1.xlsx. Sheet Figure 2 Supplement Fig 1 Y5:Y13 (Kif5b KO #6,
  // hardcoded) = mean of U:X (four cells) in 9 of 9 angle bins to 1.8e-15, and AF =AVERAGE(S:AD)
  // counts it. Sheet Fig 2 Supplement Fig 4 AI4:AI12 (Cell #7, no formulas) = mean of AF:AH (Cells
  // 4–6) in 9 of 9 bins within 4e-6. Example Y5 (0–10°).
  8555: {
    title: 'Kif5b KO #6 · 0–10°', source: 'Supp. Fig. 1 · row 5',
    measured: [['U5', 8.929503916449086], ['V5', 12.349772067965189], ['W5', 11.370539104024298], ['X5', 10.281385281385282]],
    copies: ['Y5'],
    digits: 6,
    detail: 'Y5 (“Kif5b KO #6”) = mean of U5–X5',
    groups: [],
    partition: {
      label: 'All 18 angle bins in two supplements',
      total: 18,
      segments: [
        { label: 'Supp. Fig. 1', count: 9, color: teal },
        { label: 'Supp. Fig. 4', count: 9, color: tealMid },
      ],
    },
    result: '18 of 18 bins: one cell is a mean',
  },
}

// A replicate row derived from another by a stated rule, not by averaging.
type Derived = {
  title: string
  source: string
  rows: [label: string, rule: string, value: string][]
  partition: Partition
  detail?: string
  result: string
}

const deriveds: Record<number, Derived> = {
  // PMC11871322, 41467_2025_56950_MOESM13_ESM.zip, Source data 2- Supplementary Information.xlsx
  // (static-content.springer.com), sheet Supplementary Figure 16. Site 179-180 (rows 20–22, C:AH,
  // 32 columns): row 21 = 0.9 × row 20 + 19/450 within 5.4e-15 in 32 of 32; row 22 holds 32 live
  // formulas =C20+F18*0.5 to =AH20+AK18*0.5, adding half the stdev (row 18, library 112-113) of a
  // column three to the right. Site 236 (rows 39–41, C:V, 20 columns): L41:V41 are 11 live formulas
  // =L39-(AB6/2) to =V39-(AL6/2) (row 6, library 89-90), and row 40 is not 0.9 × row 39 + 19/450 in
  // any column. Mean and stdev rows are AVERAGE and STDEV.S throughout. Example column C.
  8491: {
    title: 'Site 179–180 · column C', source: 'Supp. Fig. 16F',
    rows: [
      ['Rep 1 · C20', 'measured', '1.753478'],
      ['Rep 2 · C21', '0.9 × C20 + 19/450', '1.620353'],
      ['Rep 3 · C22', '=C20+F18*0.5', '1.819616'],
    ],
    detail: 'F18 is the standard deviation of library 112-113',
    partition: {
      label: 'All 96 replicate cells at 179–180',
      total: 96,
      segments: [
        { label: 'Scaled Rep 2', count: 32, color: teal },
        { label: 'Formula Rep 3', count: 32, color: tealMid },
      ],
      slots: Array.from({ length: 96 }, (_, i) => [-1, 0, 1][i % 3]),
    },
    result: '64 of 96 cells derived · 11 more at 236',
  },
}

function DerivedScene({ item, progress }: { item: Derived; progress: number }) {
  const { title, source, rows, partition, result } = item
  const scan = ease(progress, 0.36, 0.54)
  return (
    <g>
      <text x="18" y="24" fontWeight="650" fontSize="15">{title}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <path d="M18 34H342 M18 115H342 M18 198H342" stroke={rule} />
      {rows.map(([label, how, value], i) => {
        const y = 57 + i * 24
        const show = i ? ease(progress, 0.06 + (i - 1) * 0.14, 0.14) : 1
        return (
          <g key={label}>
            <text x="18" y={y} fill={muted}>{label}</text>
            <text x="112" y={y} fill={i ? orange : muted} fontWeight={i ? 600 : 400} opacity={show}>{how}</text>
            <text x="342" y={y} textAnchor="end" fontFamily={mono} fontSize="15" fontWeight={i ? 600 : 400}
              fill={i ? teal : undefined} opacity={0.15 + 0.85 * show}>{value}</text>
          </g>
        )
      })}
      <PartitionBar partition={partition} scan={scan} />
      <text x="18" y="224" fill={teal} fontSize="14" fontWeight="600">
        {scan === 1 ? result : 'How often does this repeat?'}
      </text>
    </g>
  )
}

const grouped = (n: number, digits = 2) => n.toFixed(digits).replace(/\B(?=(\d{3})+(?!\d))(?<!\.\d*)/g, ',')

function ImputedScene({ item, progress }: { item: Imputed; progress: number }) {
  const { title, source, measured, copies, groups, partition, result } = item
  const travel = ease(progress, 0.06, 0.23)
  const reveal = ease(progress, 0.27, 0.1)
  const scan = ease(progress, 0.36, 0.54)
  const values = measured.map(([, value]) => value)
  const mean = values.reduce((sum, value) => sum + value, 0) / values.length
  const low = Math.min(...values)
  const at = (value: number) => 40 + 280 * (value - low) / (Math.max(...values) - low)
  const center = at(mean)
  return (
    <g>
      <text x="18" y="24" fontWeight="650" fontSize="15">{title}</text>
      <text x="342" y="24" textAnchor="end" fill={muted}>{source}</text>
      <path d="M18 34H342 M18 115H342 M18 198H342" stroke={rule} />
      <path d="M40 88H320" stroke="#b8afa4" />
      <g textAnchor="middle">
        <text x="180" y="52" fill={teal} fontWeight="600">Mean of {measured.map(([cell]) => cell).join(', ')}</text>
        <text x="180" y="73" fontSize="15" fontWeight="600" fill={teal} fontFamily={mono}>{reveal ? grouped(mean, item.digits) : '?'}</text>
        {measured.map(([cell, value]) => {
          const x = at(value)
          const point = x + (center - x) * travel
          return (
            <g key={cell}>
              <circle cx={x} cy="88" r="3.5" />
              <path d={`M${x} 88H${point}`} stroke={orange} strokeWidth="2" />
              <circle cx={point} cy="88" r="4" fill={orange} />
            </g>
          )
        })}
        <circle cx={center} cy="88" r={5 * reveal} fill={teal} />
        <circle cx={center} cy="88" r={9 * reveal} fill="none" stroke={teal} strokeWidth="1.5" />
        <text x="180" y="108" fontSize="13" fill={muted}>
          {item.detail ?? `${copies.join(' and ')} ${copies.length > 1 ? 'equal' : 'equals'} the mean of the other ${measured.length}`}
        </text>
        {partition
          ? <PartitionBar partition={partition} scan={scan} />
          : <Groups groups={groups} scan={scan} count={0} />}
      </g>
      <text x="18" y="224" fill={teal} fontSize="14" fontWeight="600">
        {scan === 1 ? result : 'How often does this repeat?'}
      </text>
    </g>
  )
}

function averagePlot([first, second, third]: number[][], height: number) {
  const mean = first.map((n, i) => (n + second[i]) / 2)
  const low = Math.min(...first, ...second, ...third)
  const span = Math.max(...first, ...second, ...third) - low
  return [first, second, mean, third].map(values =>
    values.map((n, i) => `${(320 * i / (values.length - 1)).toFixed(2)},${(height * (1 - (n - low) / span)).toFixed(2)}`).join(' '))
}

const signals = [
  { name: 'Red', paths: averagePlot(sensor, 43) },
  { name: 'Far-red', paths: averagePlot(sensor.slice(3), 43) },
]
const mosquito = [{ name: 'Mosquito survival', paths: averagePlot(survival, 106) }]

function AverageTraces({ id, progress }: { id: number; progress: number }) {
  const clip = useId()
  const dual = id === 3454
  const plots = dual ? signals : mosquito
  const total = dual ? sensor[0].length : survival[0].length
  const calculate = ease(progress, 0.05, 0.35)
  const scan = ease(progress, 0.4, 0.5)
  const count = Math.floor(total * scan)
  const tolerance = dual ? '0.00003 in both colors' : '0.000006 percentage points'
  const label = dual ? 'Red and far-red signals, Extended Data 5d' : 'Mosquito survival, Figure S4b'
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={`${label}. Reading 3 is within ${tolerance} of the average of 1 and 2 at all ${total} times.`}
      fill="#21172a" fontFamily="DM Sans, sans-serif" fontSize="14">
      <defs>
        <clipPath id={clip}><rect x="-2" width={324 * calculate} y="-3" height="113" /></clipPath>
        <clipPath id={clip + 'scan'}><rect x="-2" width={324 * scan} y="-3" height="113" /></clipPath>
      </defs>
      <path d="M18 20h19" stroke={orange} strokeWidth="3" />
      <text x="44" y="25">Mean of 1 and 2</text>
      <path d="M196 20h19" stroke={teal} strokeWidth="3" />
      <text x="222" y="25">Reading 3</text>
      {plots.map(({ name, paths }, i) => (
        <g key={name} transform={`translate(20 ${55 + i * 69})`}>
          <text y="-6" fontWeight="600">{name}</text>
          <text x="320" y="-6" textAnchor="end" fill={muted}>{i === 0 && (dual ? 'Ext. Fig. 5d' : 'Fig. S4b')}</text>
          {paths.map((points, j) => (
            <polyline key={j} points={points} fill="none" strokeLinejoin="round" strokeLinecap="round"
              stroke={j < 2 ? '#a69d9c' : j === 2 ? orange : teal} strokeWidth={[1, 1, 4, 2][j]}
              clipPath={j < 2 ? undefined : `url(#${clip}${j === 3 ? 'scan' : ''})`}
              opacity={j < 2 ? 1 - 0.58 * calculate : 1} />
          ))}
        </g>
      ))}
      <path d="M18 178H342" stroke={rule} />
      <text x="18" y="201" fontWeight="650" fill={teal}>{count} / {total} time points match</text>
      <text x="18" y="222" fill={muted}>Within {tolerance}</text>
    </svg>
  )
}

type Comparison = {
  title: string
  headers: [string, string, string]
  rows: [string, string, string][]
  result: string
}

const comparisons: Record<number, Comparison> = {
  // PMC10834982, 41467_2024_45084_MOESM4_ESM.xlsx, sheet Fig. 5. WT PBS SD 5i D46:D58 =
  // 5k D69:D81 and NcDase-/- PBS SD 5i F46:F58 = 5k J69:J81 (13 of 13 each) while only
  // 3 of 13 means in each pair agree. Rows shown: 1.3, 18.6, 58 and 104 min.
  5444: {
    title: 'Fig. 5i vs 5k · WT PBS, mean ± SD',
    headers: ['5i · TAMs', 'SD', '5k · BMDMs'],
    rows: [
      ['36 ± 3.3', 'identical', '46 ± 3.3'],
      ['38 ± 4.4', 'identical', '41.9 ± 4.4'],
      ['60 ± 5', 'identical', '69.4 ± 5'],
      ['13 ± 4.7', 'identical', '11 ± 4.7'],
    ],
    result: 'SDs match at 13 of 13 times in both groups',
  },
  // PMC12003737, 41467_2025_57238_MOESM4_ESM.xlsx, sheet Figure 1, R878H/+ into Igf1+/+,
  // C12:J17. G = mean(C:F) = mean(H:J) at every visit, to 3.4e-8. Rows 12, 14, 16, 17.
  5148: {
    title: 'Fig. 1B · R878H/+, weeks 8, 16, 24, 28',
    headers: ['Mean C:F', 'G', 'Mean H:J'],
    rows: [
      ['52.7384272', '52.7384272', '52.7384272'],
      ['59.2510683', '59.2510683', '59.2510683'],
      ['62.6366238', '62.6366238', '62.6366238'],
      ['62.7144016', '62.7144016', '62.7144016'],
    ],
    result: 'G equals both means at all 6 visits',
  },
  // PMC7611962, Remote Fig 2 Extended Data 4, F3:G13. Display rounded to 2 places.
  1347: {
    title: 'Fig. 2G · Cell counts, rounded',
    headers: ['CA1 (F)', 'Formula', 'ACC (G)'],
    rows: [
      ['67,325.85', 'F3 ÷ 3', '22,441.95'],
      ['57,664.36', 'F4 ÷ 3', '19,221.45'],
      ['59,150.98', 'F5 ÷ 3', '19,716.99'],
      ['89,319.48', 'F6 ÷ 3', '29,773.16'],
    ],
    result: 'All 9 ACC values equal the CA1 count ÷ 3',
  },
  // PMC6277446, Figure 4D C:AG, rows 32–41, selected days.
  3916: {
    title: 'Fig. 4d · Tumor volumes, columns C and AG',
    headers: ['Vehicle', 'Shift', 'Lovastatin'],
    rows: [
      ['300.124', '+5', '305.124'],
      ['500.124', '+5', '505.124'],
      ['1487.397', '−95', '1392.397'],
      ['1851.397', '−195', '1656.397'],
    ],
    result: 'Six shifts recur in 79 of 100 pairs',
  },
  // PMC9588060, Fig.5c C3/E3/F5 vs Fig.4e N17/E14 and Fig.1d G7.
  4130: {
    title: 'Fig. 5c · Collagen in control samples',
    headers: ['Control', 'Also in', 'Treatment'],
    rows: [
      ['13.221%', 'Fig. 4e', 'Ate-Grab'],
      ['8.647%', 'Fig. 4e', 'VEGF-Grab'],
      ['58.375%', 'Fig. 1d', 'Gemcitabine'],
    ],
    result: '62 distinct values in Fig. 5c recur elsewhere',
  },
}

function TableScene({ item, progress }: { item: Comparison; progress: number }) {
  const centers = [68, 166, 276]
  return (
    <>
      <text x="18" y="25" fontWeight="650">{item.title}</text>
      <rect x="18" y="40" width="324" height="28" fill="#eee9df" />
      <g textAnchor="middle">
        {item.headers.map((label, i) => <text key={label} x={centers[i]} y="59" fill={muted}>{label}</text>)}
        {item.rows.map(([first, action, last], i) => {
          const start = 0.04 + i * 0.68 / item.rows.length
          const travel = ease(progress, start, 0.15)
          const match = ease(progress, start + 0.12, 0.1)
          const y = 68 + (i + 0.5) * 128 / item.rows.length + 5
          return (
            <g key={first}>
              <rect x="18" width={324 * travel} y={y - 18} height="26" fill="#ffdbbd" opacity={1 - match} />
              <text x={centers[0]} y={y} fontFamily={mono}>{first}</text>
              <text x={centers[1]} y={y} fill={muted} opacity={1 - travel}>?</text>
              <text x={centers[1]} y={y} fill={orange} fontWeight="600" opacity={travel}>{action}</text>
              <text x={centers[2]} y={y} fontFamily={mono} fill={match ? teal : '#21172a'}>{last}</text>
              <path d={`M221 ${y + 6}h110`} stroke={teal} pathLength="1" strokeDasharray="1" strokeDashoffset={1 - match} />
            </g>
          )
        })}
      </g>
      <path d="M18 197H342" stroke={rule} />
      <text x="18" y="222" fill={teal} fontWeight="600" opacity={ease(progress, 0.78, 0.12)}>{item.result}</text>
    </>
  )
}

// PMC6728375, Fig. 6a, HYA 100 μM. PDF p. 9 vs Figure 6 B15:E15 and B15:I15.
const errors = [13.6649, 7.4961, 13.6898]
function ErrorBars({ progress }: { progress: number }) {
  const match = ease(progress, 0.69, 0.16)
  return (
    <>
      <text x="18" y="25" fontWeight="650">Fig. 6a · Standard error at 100 μM HYA</text>
      <path d="M18 38H342 M18 194H342" stroke={rule} />
      {[0, 1].map(i => (
        <path key={i} d={`M${196 + (i ? 1 : -1) * errors[0] * 5} 65v112`}
          stroke={teal} strokeDasharray="3 3" opacity={match} />
      ))}
      {['Published', '8 columns', '4 columns'].map((label, i) => {
        const draw = i === 0 ? 1 : ease(progress, i === 1 ? 0.1 : 0.4, 0.28)
        const span = errors[i] * 5 * draw
        const color = i === 1 ? orange : teal
        return (
          <g key={label} transform={`translate(0 ${65 + i * 49})`}>
            <text x="18" y="5">{label}</text>
            <path d="M119 0H273" stroke={rule} />
            <path d={`M${196 - span} -8v16m0 -8h${2 * span}m0 -8v16`} stroke={color} strokeWidth="2.5" />
            <circle cx="196" r="4.5" fill={color} />
            <text x="342" y="5" textAnchor="end" fill={color} fontFamily={mono} fontWeight="600" opacity={draw}>{errors[i].toFixed(2)}</text>
          </g>
        )
      })}
      <text x="18" y="221" fill={teal} fontWeight="600" opacity={match}>4 columns fit all 10 bars tested in 6a and 6b</text>
    </>
  )
}

// PMC7052193, Figures 1b (Sal A) and 1c, rows 4–11. Each offset is
// the third entry minus the mean of the first two, in worksheet order.
const offsets = [0.568, 0.246, 0.788, 0.326, 0.149, 0.568, 0.952, 0.538]
function Offsets({ progress }: { progress: number }) {
  return (
    <>
      <text x="18" y="25" fontWeight="650">Reading 3 minus the mean of 1 and 2</text>
      <path d="M18 38H342 M18 195H342" stroke={rule} />
      <text x="18" y="61">Fig. 1b</text>
      <text x="18" y="79" fill={muted}>Sal A</text>
      <text x="18" y="147">Fig. 1c</text>
      <text x="18" y="165" fill={muted}>3 series</text>
      {offsets.map((offset, i) => {
        const x = 86 + i * 33
        const draw = ease(progress, 0.04 + i * 0.08, 0.16)
        const height = offset * 55
        return (
          <g key={i}>
            <rect x={x} y={106 - height} width="22" height={height} fill={orange} />
            {[0, 1, 2].map(k => (
              <rect key={k} x={x + 8 * k} y="130" width="6" height={height * draw} fill={teal} />
            ))}
            <text x={x + 11} y="122" textAnchor="middle" fontSize="12" fontFamily={mono}>{offset.toFixed(3).slice(1)}</text>
          </g>
        )
      })}
      <text x="18" y="221" fill={teal} fontWeight="600" opacity={ease(progress, 0.78, 0.12)}>The same 8 adjustments in the same order</text>
    </>
  )
}

export function Averages({ id, progress }: { id: number; progress: number }) {
  if (id === 3454 || id === 3854) return <AverageTraces id={id} progress={progress} />
  const midpoint = midpoints[id]
  const comparison = comparisons[id]
  const copied = imputed[id]
  const derived = deriveds[id]
  const label = midpoint
    ? [
        midpoint.title, midpoint.source,
        `${midpoint.inputs.join(' and ')} ${midpoint.formula === 'geometric' ? 'have geometric mean' : 'average to'} ${midpoint.value}, matching ${midpoint.cells[2]}`,
        midpoint.note,
        ...(midpoint.partition
          ? [
              `${midpoint.partition.label}: ${midpoint.partition.segments.map(s => `${s.label} ${s.count}`).join(', ')} of ${midpoint.partition.total}`,
            ]
          : midpoint.groups.map(([name, matching, n]) => `${name} ${matching} of ${n}`)),
        midpoint.result,
      ].filter(Boolean).join('. ') + '.'
    : copied
      ? [
          copied.title, copied.source,
          `${copied.copies.join(' and ')} ${copied.copies.length > 1 ? 'equal' : 'equals'} the mean of ${copied.measured.map(([cell]) => cell).join(', ')}, ${grouped(copied.measured.reduce((sum, [, value]) => sum + value, 0) / copied.measured.length, copied.digits)}`,
          ...(copied.partition
            ? [`${copied.partition.label}: ${copied.partition.segments.map(s => `${s.label} ${s.count}`).join(', ')} of ${copied.partition.total}`]
            : copied.groups.map(([name, matching, n]) => `${name} ${matching} of ${n}`)),
          ...(copied.detail ? [copied.detail] : []),
          copied.result,
        ].join('. ') + '.'
    : derived
      ? [
          derived.title, derived.source,
          ...derived.rows.map(([name, how, value]) => `${name} ${how} ${value}`),
          `${derived.partition.label}: ${derived.partition.segments.map(s => `${s.label} ${s.count}`).join(', ')} of ${derived.partition.total}`,
          ...(derived.detail ? [derived.detail] : []),
          derived.result,
        ].join('. ') + '.'
    : comparison
      ? `${comparison.title}. ${comparison.result}.`
      : id === 3297
        ? 'The published standard error of 13.66 is close to 13.69 using four columns. Eight columns give 7.50.'
        : 'All three Figure 1c series repeat the eight adjustments to the third reading in Figure 1b.'
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img" aria-label={label}
      fill="#21172a" fontFamily="DM Sans, sans-serif" fontSize="14">
      {midpoint && <MidpointScene item={midpoint} progress={progress} />}
      {copied && <ImputedScene item={copied} progress={progress} />}
      {derived && <DerivedScene item={derived} progress={progress} />}
      {comparison && <TableScene item={comparison} progress={progress} />}
      {id === 3297 && <ErrorBars progress={progress} />}
      {id === 3808 && <Offsets progress={progress} />}
    </svg>
  )
}
