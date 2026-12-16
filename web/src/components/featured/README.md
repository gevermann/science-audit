# Creating an animated featured finding

Choose one comparison the reader can verify by eye. Sketch its **last frame first**. A reader who sees only that frame should be able to point to the two things being compared, see the result and understand any exception. Then work backward to the minimum set of movements that explain how the audit got there.

## Pick and verify the evidence

1. Open the full finding and its paper. Prefer a consequential result where the discrepancy is legible on a phone. Look for a check a reader can repeat, such as regenerating a column, aligning two traces or reconstructing one spreadsheet cell. Use the paper's influence to break ties.
2. Read the verification method, the reviewer's counterchecks, the figure caption and any notices. A shared control, rounding rule or documented simulation can change the meaning of an apparent match. Describe the discrepancy without attributing intent.
3. Download the original workbook or figure linked from the audit. Match its SHA-256 against the source digest in the verification script. Verify the **whole** claim independently, including row order, units, blanks and precision. Only then select representative rows for display. Record the finding ID, source, sheet and ranges in the component. Keep raw files outside the repository.

For example, retrieve the record for [finding 3944](https://audit.science/finding/3944) with a read-only request. Inspect the script before using any of its code.

```sh
curl -fsS https://audit.science/rpc/findings.get \
  -H 'Content-Type: application/json' -d '{"id":3944}' |
  jq '{paper: .paper.pmcid, finding: (.finding | {
    effective_verdict, effective_severity, evidence_json, verification_script, verification_output
  })}'
```

This check regenerates the seed example. Save it as a temporary Python file and run it with `uv run --with openpyxl python check.py`. Seed the generator once, then draw in order. Reseeding inside the loop repeats the first number.

```python
import hashlib, io, random, urllib.request
from openpyxl import load_workbook

url = "https://pmc-oa-opendata.s3.amazonaws.com/PMC11775347.1/41467_2025_56566_MOESM5_ESM.xlsx"
with urllib.request.urlopen(url, timeout=60) as response:
    data = response.read()
assert hashlib.sha256(data).hexdigest() == "03d32e3defe922cc9d4d26c635912dc94f96b97ef054fefffd0f316f05c9a57b"
sheet = load_workbook(io.BytesIO(data), read_only=True)["Fig. 3"]
rng = random.Random(42)
for cycle, (index, value) in enumerate(sheet["V3:W102"], start=1):
    assert index.value == cycle
    draw = rng.uniform(23.7, 25.5)
    precision = 5 if cycle <= 99 else 3
    assert value.value == round(draw, precision)
    if cycle == 100:
        assert value.value != round(draw, 5)
    if cycle in (1, 2, 3, 99, 100):
        print(cycle, f"{value.value:.{precision}f}", f"{draw:.5f}")
assert cycle == 100
```

The last line reads `100 25.249 25.24940`. The published value agrees to three decimal places. Keep the matching prefix green, the extra `40` gray and the ≈ sign visible. For another dataset, verify rounding numerically before highlighting digits. Rounding can carry into an earlier digit, so slicing a string alone cannot establish agreement.

## Storyboard the comparison

| Example | Opening | What moves | Held result |
| --- | --- | --- | --- |
| [Seed](Seed.tsx) · [3944](https://audit.science/finding/3944) | Python call above the published readings, with an empty output column | Follow the first three draws into their rows. Compress the middle using actual samples and a 100-mark counter. Slow down for rows 99 and 100. | Both columns remain visible. The caption distinguishes 99 matches at five decimals from one at three. |
| [Curves](Curves.tsx) · [3477](https://audit.science/finding/3477) | Two labeled source traces, plotted separately on the same wavelength scale | Align the axes, then sweep through the pairs. Use both stroke colors so one line cannot hide the other. | All 365 pairs coincide. These traces come from the spreadsheet. The published Figure 4b shows different curves. |
| [Formula](Formula.tsx) · [1043](https://audit.science/finding/1043) | Three cells from the aged-mouse sheet and one target value | Move the inputs into the fraction. Reveal the calculated value beside the target. | Both read 1,411.37. The animation shows one example of step one. The caption explains that the full reconstruction of 6,396 values takes two steps. |

Keep the reference values still. Move the generated value, the comparison trace or the calculation into place so readers can follow it without losing their reference. Give the eye one task at a time. If the middle is repetitive, show a few real examples, preserve the count, and spend the remaining time on the exception. Write a short title and a sentence that explains what the paper reports and what the check found.

## Implement a scene

Add a named export matching its filename in this directory. A scene is a pure function of `progress` from 0 through 1. This lets replay, frame inspection and reduced motion all use the same code. For example, this scaffold moves a calculated value into place.

```tsx
export function Example({ progress }: { progress: number }) {
  const t = Math.max(0, Math.min(1, (progress - 0.25) / 0.4))
  const travel = t * t * (3 - 2 * t)
  return (
    <svg viewBox="0 0 360 240" width="100%" display="block" role="img"
      aria-label="The calculated and published values both equal 1,411.37.">
      <text x="20" y="36">Published</text>
      <text x="200" y="36">Calculated</text>
      <g fontFamily="IBM Plex Mono, monospace" fontSize="16">
        <text x="20" y="70">1,411.37</text>
        <text x="200" y={150 - travel * 80} fill="#007267">1,411.37</text>
      </g>
    </svg>
  )
}
```

- Use the existing ivory panel and leave about 20 SVG units at the edges. Set labels in DM Sans and aligned numbers in IBM Plex Mono. Start around 14 units for body text. Use dark ink for source values, orange for the operation, teal for agreement and muted gray for extra precision. Pair color with text, a count or a symbol.
- Give each phase a bounded interval. The scaffold starts at 25%, eases into place over 40% and holds from 65%. Keep final labels readable at `progress=1`. Compute fixed paths and samples outside the component. Use React `useId()` for SVG clip paths. Avoid timers, independent animation loops, random draws during render and network requests inside scenes.
- Replace one of the three entries in [FeaturedFindings.tsx](FeaturedFindings.tsx). Import the scene and set its finding ID, exact PMCID, expected issue type, title, summary and `Scene: memo(Example)`. The order controls playback. The parent gets the journal, year and status from the API, handles links and hides unavailable, mismatched, corrected, retracted, flagged or no-longer-eligible records. Keep those checks intact. The current selection requires a cross-model verified high or critical finding that matches the selected issue type and has a recorded outcome change. Only eligible cards get the “Changes outcome” tag.

  For the eye-tracking example in [Fixations](Fixations.tsx), rerun the script for [finding 4042](https://audit.science/finding/4042). In each phase, after both fits, collect the rows from `zip(y, X0 @ c0, X @ co)` in workbook order. Store the observed counts and the two fitted counts rounded to three decimal places in [FixationData](FixationData.ts). Check that the displayed percentages agree with the full-precision fits. The dots move between predictions while the reported counts stay fixed.
- [usePlayback](usePlayback.ts) plays the featured scenes in sequence. Each scene runs for 5.4 seconds when at least 65% visible. Hover or keyboard focus replays a finished scene. Reduced motion holds the final frame.
- To add a list explainer, register the finding ID and PMCID in [ListScene.tsx](ListScene.tsx). Use a standalone scene or add verified inputs to the appropriate family in [Averages](Averages.tsx), [Series](Series.tsx) or [Streams](Streams.tsx). For paired crops, add only the two source labels to [PairedCrops](PairedCrops.tsx) and verify whether the two published crops are aligned before enabling a fade. Keep the original crops unmarked. The feed uses the current comparison URLs and notice status from the API. A missing scene falls back to the existing proof image or a text-only row. Rankings change, so never attach evidence by list position.

## Match the list animation to the headline

Read the headline with the final frame beside it. A reader should be able to tell which experiments are being compared, what repeats, and how often. If the animation answers a different question, change the animation. In [Gut.tsx](Gut.tsx), the two experiments share 129 measurements across 18 groups. Comparing one group’s graph heights would illustrate a separate issue.

- Begin with one check someone can follow at reading speed. Then widen the view to the whole result. For a midpoint, bring the two readings together, reveal the reported value and tally the matches by treatment or panel. Keep unmatched controls visible. State tolerances for approximate matches.
- Choose the visual from the data. Draw full traces for repeated time series. Use unconnected points for unrelated observations. Preserve the same scale within each comparison. When several pairs repeat, show the pairs together. A representative example needs a clear scope and the full count.
- In [SourceRows.ts](SourceRows.ts), store a shared sequence once only after comparing the original cells in both sources, including blanks and row order. Keep the source ranges with the data. For calculated comparisons, retain the independently reported values and test the residuals at source precision.
- Leave image interpretation to the reader. Label the experimental conditions and figures. Omit instructions about where to look, judgments about apparent similarities and speculative feature descriptions. Keep both crops visible at rest.
- Check the held frame in context on a narrow screen and compare it with neighboring entries. Add tests for denominators, exceptions and both ends of a sequence. Reuse the playback controls and visual language. Use a dedicated component when a shared layout would lose the main point.

## Check the frames and the page

From `web/`, generate a static contact sheet with the [frame tool](../../../scripts/featured-frames.mjs). It imports the actual TSX component through Vite and renders it at the requested fractions. It needs no server or database. Omit the fractions for six default frames.

```sh
pnpm install --frozen-lockfile
node scripts/featured-frames.mjs Seed 0 0.12 0.50 0.81 0.90 1 > /tmp/seed.html
node scripts/featured-frames.mjs Curves > /tmp/curves.html
node scripts/featured-frames.mjs Staining > /tmp/staining.html
node scripts/featured-frames.mjs Fixations > /tmp/fixations.html
FINDING_ID=3855 node scripts/featured-frames.mjs Streams > /tmp/neurons.html
FINDING_ID=3261 node scripts/featured-frames.mjs Series > /tmp/cell-growth.html
FINDING_ID=3462 node scripts/featured-frames.mjs Averages > /tmp/drug-combinations.html
node scripts/featured-frames.mjs Gut > /tmp/gut.html
pnpm build
node --test tests/*.test.mjs
```

Open the generated HTML. Inspect the first and last frames and the moments just before and after each handoff. Look for overlapping text, clipped lines, implausible jumps, mismatched counts and misleading precision. Compare the held result with the source check.

Finally test the homepage at 1280 and 390 pixels wide. Watch the full sequence, replay by hover and keyboard, scroll quickly past a panel, then enable reduced motion. Check that each card opens the intended finding, that the caption agrees with the full evidence and that an unavailable or corrected record disappears without blocking the other cards.

## Export an animation to MP4

Run the [video exporter](../../../scripts/export-video.mjs) from `web/` after `pnpm install --frozen-lockfile`. It uses Chromium, FFmpeg with libx264, the public finding API and the same fonts as the site. Override `CHROMIUM` (default `/usr/bin/chromium`), `FFMPEG` (default `ffmpeg`) or `PUBLIC_BASE_URL` if needed.

```sh
# Optional if FFmpeg is missing
export FFMPEG="$(uv run --with imageio-ffmpeg python -c 'import imageio_ffmpeg as ff; print(ff.get_ffmpeg_exe())')"

# Review final frames first. Omit IDs to export the entire curated set.
node scripts/export-video.mjs --preview --out /tmp/audit-clips
node scripts/export-video.mjs --mode isolated --out /tmp/audit-clips 3761 1043
node scripts/export-video.mjs --mode integrated --out /tmp/audit-clips 3761
```

| Mode | Dimensions | Use |
| --- | --- | --- |
| `isolated` (default) | 1080 × 1350 | Standalone social clip with the masthead, severity, outcome, takeaway, full paper title, journal, year and finding URL. |
| `integrated` | 1080 × 720 | Scene alone for a layout that already provides the study and finding context. |

Both modes drive the same SVG through ten seconds at 30 fps. Each file name includes the mode. The exporter only writes local files. To add a clip, register the verified finding ID, PMCID, filename slug, scene, headline and takeaway in [Video.tsx](../../../scripts/Video.tsx). Use `Scene: 'pair'` for an aligned comparison registered in [PairedCrops](PairedCrops.tsx). Check the actual crops and the transition. Never mark up the images.

The exporter reads current labels and paper metadata on each run. It stops on a changed paper identity, missing verification, retraction, expression of concern or unreviewed correction. Only add a correction note after checking the published notice and confirming the API marks the correction as a separate issue. Review the full title and takeaway at phone width, including the longest lines. Check the encoded video at the opening, during the animation and at the final hold before sharing.
