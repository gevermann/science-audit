import type { ImageCompareData } from '../ImageComparator'

export const pairedCropsCatalog: Record<number, string> = {
  3945: 'PMC1892035',
  4070: 'PMC2249593',
  3857: 'PMC8476597',
  4014: 'PMC10638610',
  4015: 'PMC9530618',
  3980: 'PMC2249593',
  3999: 'PMC9830434',
  3969: 'PMC6393543',
  3963: 'PMC6405932',
  4000: 'PMC5833790',
  3901: 'PMC5948206',
  3900: 'PMC5948206',
  3998: 'PMC8209273',
  3997: 'PMC8209273',
  3996: 'PMC8209273',
  3968: 'PMC10778290',
  3777: 'PMC7732843',
  3778: 'PMC6441020',
  3779: 'PMC6794326',
  4051: 'PMC5118546',
  3323: 'PMC4860133',
  3342: 'PMC6568171',
  3382: 'PMC5862886',
  2191: 'PMC5405470',
  3272: 'PMC5803194',
  3226: 'PMC5871851',
  1147: 'PMC5504657',
  2944: 'PMC7381747',
  3355: 'PMC4159424',
  3897: 'PMC5852001',
  3812: 'PMC7790819',
  3811: 'PMC7790819',
  3898: 'PMC6433912',
  3946: 'PMC6217061',
  3899: 'PMC4632307',
  3949: 'PMC6115437',
  3948: 'PMC6115437',
  3947: 'PMC6115437',
  3964: 'PMC6956817',
  3967: 'PMC3879186',
  3966: 'PMC5833726',
  4034: 'PMC11994402',
  3984: 'PMC5520712',
  3902: 'PMC5948206',
  4035: 'PMC12375214',
  4764: 'PMC10696058',
  8683: 'PMC11039765',
  4903: 'PMC2193540',
  4943: 'PMC4354030',
  8739: 'PMC6600635',
  8871: 'PMC4335710',
  8881: 'PMC6086839',
  5268: 'PMC10589970',
  9055: 'PMC7543092',
  9054: 'PMC8280107',
  7224: 'PMC6434841',
  7216: 'PMC5567631',
  7504: 'PMC4694886',
  7230: 'PMC4694886',
  7547: 'PMC6117363',
  9077: 'PMC7399486',
  8936: 'PMC4891133',
  8603: 'PMC7072626',
  8923: 'PMC5626684',
  8908: 'PMC7140129',
  5057: 'PMC4694850',
  4738: 'PMC4130162',
  6008: 'PMC4745744',
  6563: 'PMC5226580',
  4776: 'PMC8927409',
  5062: 'PMC8609020',
  9142: 'PMC11837638',
  4719: 'PMC12068296',
  5267: 'PMC5833797',
  8780: 'PMC8866405',
}

// The two sources are the same unannotated crops shown on the detail page.
// Only fade between views that have already been aligned for comparison.
const pairs: Record<number, [string, string, boolean]> = {
  3945: ['2 · Benign (BPH)', '2 · Cancer (PCA)', true],
  4070: ['7A · uPA control', '7A · uPA TRAIL', false],
  3857: ['3J · Cre−, sham', '4C · Cre+, ADR', false],
  4014: ['3a · WT, AA', '4a · AA/Lip-1', false],
  4015: ['9B · Human DD', '6B · Mouse Nox4TG618', false],
  3980: ['1B · Curcumin', '2 · Curcumin + TRAIL', false],
  3999: ['3D · Control', '5A · NT + PCSK9i', false],
  3969: ['2b · A172 DMSO', '6e · A172 AF38+SB21', false],
  3963: ['1C · 0 Gy', '1C · 6 Gy', false],
  4000: ['5a · Sham KO', '5a · Sham WT + DMSO', false],
  3901: ['3c · SGC7901 migration', '6d · MKN45 invasion', true],
  3900: ['2c · PTBP3', '3c · Vector control', true],
  3998: ['9C · Wild type', '3D · Nlrp3−/− + ADA', false],
  3997: ['8B · ADA + SCRsh', '5G · Wild type + ADA', false],
  3996: ['8B · ADA + SCRsh', '1H · STZ + ADA', false],
  3968: ['2E(ii) · HGC27–ESM1', '5G · AGS', true],
  3777: ['2c · Liproxstatin-1', '3d · Clophosome', true],
  3778: ['3f · Vehicle', '4f · Aging control', true],
  3779: ['1b · With TLR7', '6c · Without TLR7', false],
  4051: ['5a · ITA', '7a · EPA', false],
  3323: ['4b · Three months', '5b · Five weeks', true],
  3342: ['2K · M2-EXO', '5E · miR-cn EXO', true],
  3382: ['2c · 20 ms', '3a · 5 ms', true],
  2191: ['Control', 'Treatment', true],
  3272: ['2k · Week 15', '4g · Week 9', false],
  3226: ['2d · Recovery', '3g · Control', true],
  1147: ['Block miR-210-3p', 'Raise miR-141-3p', true],
  2944: ['Pancreatic cells', 'Breast cells', true],
  3355: ['1f · Three months', '4c · Six months', false],
  3897: ['2d · miR-NC', '6c · miR-30a-5p + E2F7', false],
  3812: ['4C · Snai1 shRNA', '6A · p53 shRNA', true],
  3811: ['4C · UUO + vector', '6A · UUO + p53 plasmid', true],
  3898: ['5b · si-HIF-1α', '6a · si-TUG1', true],
  3946: ['1B · shRNA-V', '2F · Bevacizumab', false],
  3899: ['2c · CTSD+/−', '5h · SV2 CTSD+/−', true],
  3949: ['3a · Rabbit NC', '3a · Rabbit ATG7', false],
  3948: ['1d · Human sinus', '3a · Rabbit NC', false],
  3947: ['1d · Human AF', '3a · Rabbit control', false],
  3964: ['2B · DMSO / PBDE-47', '4B · Ad-Fis1 / PBDE-47', false],
  3967: ['1C · High CD98hc', '4C · silCD98hc', false],
  3966: ['3b · Lv-NC control', '6b · miR-455-3p mimic', false],
  4034: ['6H · CLP', '10F · CLP + PD', false],
  3984: ['2c · SW480', '5b · SW620', false],
  3902: ['3c · SGC7901 invasion', '6d · SGC7901 migration', true],
  4035: ['1C · IR 48 h', '7F · IR 6 h + DFO', false],
  4764: ['4a · FAD2', '8a · SAD', false],
  8683: ['4e · NT / ROS', '4e · Exo-Gel / SOD', false],
  4903: ['3C · GATA-2', '4D · GATA-1', false],
  4943: ['8a · K PBS', '7c · Gd@C82(OH)22', false],
  8739: ['2C · 2 h', '2C · 4 h', false],
  8871: ['2a · Melan-a', '2a · SMP3', true],
  8881: ['2d · P40 wild-type', '3c · P120 Elp6-HA', false],
  5268: ['2B · Lung TRIM28', '6B · Liver RNF2', false],
  9055: ['4F · RAW 264.7', 'S2C · Cx3cr1+/+', false],
  9054: ['1B · Ctrl', '1B · F-cKO', false],
  7224: ['2d · EV invasion', '2e · MCUR1 mig.', false],
  7216: ['2D · H1975', '4F · H1975', false],
  7504: ['3g · +B+MMP13i', '5e · TCCSUP alone', false],
  7230: ['3g · TCCSUP+B', '5e · +rhIL-8', false],
  7547: ['4D · Ki-67 (2018)', '4D · PEG10 (2020)', false],
  9077: ['1C · HA-RhoA', '4C · HA-GEF-H1', false],
  8936: ['1B · SW1736 Inv.', '4D · KAT-18 Mig.', false],
  8603: ['1B · shWRNIP1', '10A · WS GFP-RNH1', false],
  8923: ['2C · ATR-Dimer', '3D · CLL + AP205', false],
  8908: ['2d · ACHN NC', '3d · si-lncRNA', false],
  5057: ['3C · SK-MES-1', '3B · H1299 (2016)', false],
  4738: ['4A · dZIP13-RNAi', '4S1C · Control', false],
  6008: ['9A · LV-miR-497', '5B · LV-miR-NC', false],
  6563: ['3G · MCF7', '3G · MDA-MB-231', false],
  4776: ['1e · Adult cKO', '4b · Day 14 cKO', false],
  5062: ['2A · Arl4c-CM', '4L · +siYap+CTGF', false],
  9142: ['1C · 14D untreat.', '7B · PECE+APL', false],
  4719: ['3A · CPBP in vitro', '4C · PBS lung', false],
  5267: ['5d · WNT5A Inv.', '5c · MTSS1 Inv.', true],
  8780: ['2p · Het+HFD', '8h · AAV8-shK2', false],
}

function ease(p: number, a: number, b: number) {
  const t = Math.max(0, Math.min(1, (p - a) / (b - a)))
  return t * t * (3 - 2 * t)
}

export function PairedCrops({ id, progress, pair, onError }: {
  id: number
  progress: number
  pair: ImageCompareData
  onError: () => void
}) {
  const [a, b, aligned] = pairs[id]
  const join = ease(progress, 0.1, 0.3) - ease(progress, 0.75, 0.94)
  const reveal = ease(progress, 0.38, 0.66)
  const emphasis = join * (1 - 2 * reveal)
  const split = aligned ? 0 : 52 * emphasis

  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label={pair.panel_a_label + ' and ' + pair.panel_b_label}
      fontFamily="DM Sans, sans-serif" fill="#21172a" fontSize="14" fontWeight="600">
      {[a, b].map((label, i) => {
        const overlay = aligned ? join : 0
        const width = 160 + 164 * overlay + (i ? -split : split)
        const x = 14 + (i ? 172 * (1 - overlay) + split : 0) + 4 * overlay
        const focus = i ? -emphasis : emphasis
        return (
          <g key={label}>
            <text x={i ? 266 : 94} y="25" textAnchor="middle" fill={focus > 0.45 ? '#b13216' : '#21172a'}>{label}</text>
            <image href={i ? pair.panel_b_url : pair.panel_a_url}
              x={x} y="40" width={width} height="186" preserveAspectRatio="xMidYMid meet"
              opacity={aligned && i ? 1 - join * (1 - reveal) : 1}
              onError={onError} />
          </g>
        )
      })}
    </svg>
  )
}
