# Where the audit time pays off

**Start with seeded workbook checks, exact source splices, C1 vector offsets and C3 variance bounds.** The first two workbook papers yielded eight confirmed High/Critical findings, including all three Critical findings. Three selected table papers yielded another eight High findings. Only four of those 16 were the original alerts. The other 12 emerged in follow-up. Confirmation refers to the discrepancy and severity, never intent.

Freeze the comparison at completed sweeps 1–4, audit runs 1–22 and findings 1–111. Later concurrent work is excluded. Six initial papers predate these sweeps. The comparison is descriptive, with selective review, different corpora and no random negative sample. It cannot estimate prevalence, sensitivity, or the probability that the next alert will confirm.

## Measured funnel

| Sweep | Papers | Items | Seconds | ms/paper | Raw | Retained | Retained/100 | Papers flagged → audited | Direct H/C | All H/C in audited papers |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 Registry | 500 | 545 pairs | 162.575 | 325.150 | 20 | 1 | 0.2000 | 1 → 0 | 0 observed | unknown |
| 2 X-ray | 192 | 3,371 placements | 96.766 | 503.987 | 5 | 0 | 0 | 0 → 0 | 0 | — |
| 3 Workbooks | 350 | 350 books | 42.150 | 120.428 | 11,845 | 3 | 0.8571 | 2 → 2 | 2 | 8 |
| 4 TabHash | 1,178 | 4,671 grids | 52.239 | 44.346 | 1,683 | 13 | 1.1036 | 10 → 3 | 2 | 8 |

The four runs sum to 353.730 s across 2,220 paper visits, **2,197 distinct PMCIDs**, 13,553 heterogeneous raw events and 17 retained alerts on 13 papers. Eight alerts on five papers map to seven reviewed findings. Nine alerts on eight other papers have unknown outcomes. Retained alerts per 100 papers follow the database helper. Unique flagged-paper percentages are 0.2000%, 0%, 0.5714% and 0.8489%. Never pool unlike item types or sum stage rows with totals.

**Attribution.** The database has no hit-to-finding key. I matched immutable paper ID, table or sheet, group and specific claim, then checked the review verdict and final severity. The scanner status field alone still says `new`. Count distinct finding IDs where verdict is `confirmed` and final severity is `high` or `critical`. Two alerts for one finding earn one credit. Five alerts map to those four findings.

| Sweep hit IDs | Matched findings | Review result |
|---|---|---|
| 2, 3 | 51, Fig. 4b columns A and B | One Critical |
| 4 | 93, Supplementary Fig. 9b3 splice | High |
| 5 | 35, Table 1 three concentration offsets | High |
| 6 | 33, Table 2 correlation matrix | Downgraded Low. Finding 34 was a separate High |
| 7 | 65, Table 2 pooled LDL-c | High |
| 8, 9 | 66, 67, paired changes in Tables 4 and 5 | Both confirmed Medium |
| 1, 10–17 | No matched review in scope | Pending or unexamined |

## Audit effort and yield

| Paper | Source | Audit s | Review s | Findings | Confirmed any | Confirmed High/Critical IDs |
|---|---|---:|---:|---:|---:|---|
| PMC6954236 | initial | 656 | 448 | 5 | 3 | 27, 29 |
| PMC7657933 | initial | 455 | 373 | 6 | 0 | — |
| PMC7262788 | initial | 403 | 349 | 6 | 4 | — |
| PMC8046670 | initial | 639 | 360 | 5 | 1 | — |
| DV_10.7910_DVN_QI26JU | initial | 423 | 217 | 5 | 1 | — |
| PMC7264390 | initial | 425 | 347 | 5 | 1 | 16 |
| PMC13816937 | xlsx | 306 | 198 | 11 | 6 | 51, 52, 53, 55 |
| PMC13771035 | xlsx | 461 | 232 | 19 | 11 | 93, 94, 95, 96 |
| PMC13764880 | tables | 337 | 209 | 28 | 16 | 65, 68, 69 |
| PMC8172219 | tables | 193 | 143 | 11 | 10 | 35, 37, 39, 40 |
| PMC9314552 | tables | 243 | 193 | 10 | 6 | 34 |

The auditors filed 111 findings with verification scripts and outputs. Reviews confirmed 59, downgraded 50, dismissed one and left #86 for human review. Of 33 initial High/Critical findings, 19 survived at those levels (16 High and 3 Critical). Seven papers account for all 19. The other four have no confirmed High/Critical finding in this snapshot.

| Cohort | Papers | Filed | Confirmed any | H/C | Auditor + reviewer s | H/C per agent-hour | H/C per hour including sweep |
|---|---:|---:|---:|---:|---:|---:|---:|
| Initial | 6 | 32 | 10 | 3 | 3,001 + 2,094 | 2.12 | — |
| Workbook | 2 | 30 | 17 | 8 | 767 + 430 | 24.06 | 23.24 |
| Table | 3 | 49 | 32 | 8 | 773 + 545 | 21.85 | 21.02 |

The workbook sweep leads on observed direct yield at 21.07 sweep seconds per direct H/C versus 26.12 for tables. Charging both follow-up roles gives 619.57 versus 685.12 seconds per direct H/C. Counting *all* discoveries on the selected papers gives 154.89 versus 171.28 seconds each. The fastest individual case was PMC8172219 at 336 agent-seconds for four High findings. One paper per winning mechanism is too little for a stable ranking. Selection and reviewer effort can dominate these ratios.

Agent time sums 4,541 auditor and 3,069 reviewer seconds, 21.51× the summed sweep durations. These intervals overlap. The initial batch spanned 1,139 wall seconds and the selected batch 717. The combined-effort ratios add sweep wall time and agent time as a scheduling proxy. They omit ingestion outside timers, development and untimed screening decisions. No CPU-hour, token or dollar cost was recorded.

## Timed stages and bottlenecks

Historical timers include the work within their respective scanner boundaries. Retrieval times bundle discovery, listing, filtering, transfer and related checks. No separate listing, download, decompression or exact API wait timer exists. Do not assign invented historical seconds to them.

| Run | Retrieval inputs → accepted | Retrieval s | Analysis s | Other s | Ceiling from eliminating retrieval alone |
|---|---|---:|---:|---:|---:|
| Registry | 500 → 500 XML | 30.465463 | 132.109506 | — | 1.231× |
| X-ray | 250 → 192 PDFs | 18.095476 | 78.670046 | — | 1.230× |
| Workbooks | 408 listed → 367 eligible → 350 | 6.490419 | 35.616653 | 0.042865 summary | 1.182× |
| TabHash | 1,185 → 1,178 XML | 24.880079 | 27.359107 | — | 1.909× |

Ceilings are total / (total − retrieval), assuming zero cache read cost. Actual replays below use existing local assets, the project virtual environment, in-memory output and monotonic timers. Several jobs ran concurrently on a busy machine. Treat elapsed times as observations, especially across different worker counts. A replay tests preservation of the recorded candidate set, not the validity of the original claims.

### Registry and PDF

* **Registry is the longest sweep.** Of 541 IDs, 540 returned 200 and one 404. There were 485 own-study pairs on 464 papers and 21 individual checks. The registry log records twelve 30-second and one 60-second rate-limit waits. Their 420 requested sleep-seconds overlap. The actual 132.110 s analysis includes parsing and HTTP. Of 18 enrollment leads, one low overlap and one possible typo, only the one-digit typo survived screening.
* **Measured registry reuse.** Reconstruct the paper map and read the final registry snapshot. Extract claims from XML, or load saved claims and recompute ownership and flags for all 545 pairs. Assert full equality against the 20 saved candidates. Five-pass medians were 3.486517 and 0.206568 s, **16.878×** for reusing claims. Historical analysis / local XML replay = 37.892×, including avoided online checks. The local path cannot validate freshness or reproduce service delays.
* **PDF is slowest per paper.** The 192 files totaled 1,439,650,449 bytes, with another 58 excluded by size. Across 3,138 pages, 1,227 white rectangles and 588 photo placements, four cross-paper groups were publisher graphics and one repeat was a continued figure. No confirmed lead. Treat oversize documents as missing coverage.
* Four-worker replay reproduced the 192 full records in 179.190 s. Of 697.240 summed worker-seconds, image inspection took 329.021 across 1,679 calls, placement discovery 311.652, drawings 23.722, bounding-box logs 21.581 and text traces 4.250. The first two consumed **91.89%**. Three raw-region probes and zero page pixmap calls rule out page rendering as the main cost here. A large-image warning warrants decoded-pixel limits and an explicit skip record. Reading the stored records and rerunning grouping yielded the same five candidates in 0.015750 s median of five. This only prices regrouping existing features. It cannot answer new vector or OCR queries.

### Workbooks

The eight-worker sweep handled 361,427,606 bytes, 3,860 sheets, 37,862 numeric columns, 27,005,233 numeric cells and 77,738 formulas. There were 19,251 seed-tested columns in 287 books and 11,238 digit tests in 254. Four prefix fits did not imply four full matches. Two PRNG alerts both survived. Of 8,187 duplicate-block events only one advanced. The 3,468 style fractures, 89 order changes, 88 anti-repeat flags, one text marker, zero live random and ten provenance collisions advanced none. Keep uncorroborated style and frequency signals out of the primary review queue.

A six-worker targeted timing pass wrapping `analyze_columns` and `block_matches` matched every saved workbook result after JSON normalization. It took 164.461 s wall under load. Of 977.591 summed worker-seconds inside per-book calls, 234.911 were column work and 61.826 were matching 16,189 runs across 215 books. The remaining 680.854 include file verification, ZIP/XML, sheet construction, text, metadata and orchestration. They do not isolate unzip time. Retaining just column and block work gives an **optimistic 3.294×** worker-time ratio, 977.591 / 296.737, before cache reads. A full persistent cache has yet to be timed.

### Tables

One instrumented pass checked the SHA-256 of every XML and reproduced the exact 1,683 candidate IDs. Two memory replays reused the same parsed paper, table objects and measurement dictionaries. All detector tests still ran and JSON serialization stayed in memory. Fresh 23.666544 s / warm mean 13.986978 s = **1.692×** (warm 13.486180, 14.487777). Timing includes instrumentation. The original scanner already shares grids within a pass.

| First-pass function group | Seconds | Work | Raw → retained → direct H/C |
|---|---:|---|---|
| Parse and measure | 8.688 + 1.618 | 4,671 grids, 40,363 measurements | — |
| C1 index and search | 1.163 | 7,910 windows on 316 papers, 10,359 vectors on 939 | Exact 90 → 2 → 0 observed, vector 1,586 → 4 → 1 |
| C2 dispersion | 1.408 | 456 tests, 228 series on 122 papers | 0 → 0 → 0 |
| C3 variance and change | 0.518 | 2,514 variance tests on 117 papers, 75 triangle tests on four | Variance 4 → 4 → 1, triangle 2 → 2 → 0 |
| C3 correlation | 0.092 | 29 PSD tests on 28 papers | 1 → 1 → 0 |
| C4 baseline | 9.984 | 112 candidate tables, 19 tests on 19 papers | 0 → 0 → 0 |

C4 alone took 42.2% of this pass. Defer its simulations to a separate queue while preserving coverage. C3 variance/change had the highest direct yield per timed table test group. C1 vector had only eight cross-paper raw hits and 1,578 within-paper hits. Its directly confirmed offsets were within one paper. No cross-paper method here has demonstrated confirmed High/Critical yield yet.

### Other deterministic verifiers

I replayed the four standalone checks on the 11 current local directories, preferring the populated paper directory, then the original sweep dossier. This measures current coverage. Historical dossiers varied and lacked per-verifier clocks. Ten had parsed JATS and figure folders. One pass of statcheck checked 36 statistics and flagged five in 1.512 s. The table check scanned 30 grids and flagged two cells in 0.262 s. Image forensics scanned 65 figures and returned seven matches in 69.334 s with two OpenCV threads and overlay writes disabled. No retained-alert stage or direct H/C mapping is recorded for these replays.

Tabular audit attempted 20 files in 166.076 s. Twelve files had at least one duplicate row, repeated block, duplicate numeric column or spreadsheet error flag. Seven failed decoding. All seven .tab files start with the Stata header, while the generic verifier treats them as delimited text. Dispatch on the file signature before extension. Preserve the parser error as missing coverage. The separate Dataverse audit did examine the Stata data. One sparse worksheet expanded to 146,905 × 932 in a saved report. Use sparse extraction and avoid re-opening each workbook twice for formulas and cached values and again for a dataframe.

## Shared extraction design

**Keep the current bundle as a directory of available features. Require complete data for a negative result.** I read the v1 bundles via `tools.corpus_prep.load_bundle` for each original sweep population in PMCID order. One serial pass per modality included decoding and counting. The stored extraction timers sum worker durations from another build, with different load and no serialization. They are not paired wall-time speedups.

| Population | Bundle read s | Sum of recorded extraction s | Coverage check |
|---|---:|---:|---|
| 1,178 JATS | 0.406403 | 70.960 | SHA matches. 4,674 tables include three empty grids, leaving the 4,671 scanned |
| 350 XLSX | 1.826364 | 378.884 | SHA matches. 21,150 stored columns and 5,681,490 / 27,005,233 numeric cells |
| 192 PDF | 0.052387 | 744.894 | Source path matches. 2,510 distinct-per-file XObjects, zero documents marked for OCR |

**Blocking coverage gap.** The 200-column and 2,000-value limits truncate 113/350 workbooks. Only 21.04% of numeric cells are stored. PMC13771035 has 200/737 columns and no cached SI-Fig. 9b1–9b3 numeric series for #93. PMC13816937 has 200/913 columns and includes Fig.4b (#51) but lacks Fig.S8g and Fig.S29a (#52–53). A complete workbook detector must request full columns up front. A truncated input is ineligible until those data are available.

1. **Inventory and identity.** Cache Europe PMC search pages, query and cursor, then a paginated S3 object inventory by PMCID and version. Record DOI, PMCID, article version, object key, size, ETag, source timestamp, SHA-256 and extraction status. Deduplicate raw bytes by digest. The registry and table cohorts shared 22 byte-identical XML articles. Registry and workbooks shared one further PMCID, with different asset types. The main payoff is repeated passes and audit reuse. Keep immutable versions and publish a manifest atomically after checksum and count checks.
2. **JATS.** Parse once with external entities disabled. Retain source spans, section paths, captions, linked figures and supplements, raw labels, merged-cell coordinates, header hierarchy, footnotes, units, original decimal strings, rounding intervals, sample-size scope, SD/SE ambiguity and arm/time labels. Index author and reference relationships. Store each ID occurrence with quote and role (own, cited, unclear), including trial, accession, ethics and funding mentions. These features feed table tests, statcheck, registry matching and cross-paper exclusions.
3. **Workbooks and documents.** Stream ZIP members once with expansion limits. Emit full sparse column chunks keyed by digest, sheet relationship, column and row range. Store row numbers, raw and float values, blanks, formula text and cached value separately, number format, font, style, hidden state, shared strings and calculation order. Never execute formulas. Store ordered run hashes, row boundaries and a versioned seed index separately. Include DOCX revision sets, core properties and PDF XMP in a restricted provenance index. Only expose pseudonymized collision counts in broad review queues.
4. **PDF.** Keep per-document raw and decoded object digests, dimensions, masks and entropy. Record each placement with page, crop, transform, active clipping, paint order, nearby labels and figure ID. Store actual paths, stroke widths, colors, native glyph boxes and axis ticks for plot pages. Primitive counts alone cannot reconstruct a survival curve. Extract once per object, retain every placement. Render only requested evidence regions. OCR only raster-only regions lacking usable native text, keyed by clip, resolution and engine version. Keep caps on decoded pixels.
5. **Reference snapshots.** Index trial versions by registry, ID and effective date. Keep current and as-of records, fetch timestamps, amendments and explicit unavailable states. Deduplicate refreshes and honor backoff. Store public repository study/sample/run relationships, taxonomy labels, digest type and file sizes. A versioned RefSeq accession-to-organism metadata table is sufficient for identifier checks. The proposed repository check uses metadata only. Separate institutional aliases, paper versions, common datasets, corrections, author overlaps and publisher-template frequencies from evidence.
6. **Shared interface and validation.** Resolve an asset by SHA-256 plus extractor version, schema and settings. Include snapshot and detector versions in downstream keys. Return a typed feature reference or a reason for missing, truncated, failed or unsupported data. Write compact manifests and memory-mappable numeric chunks. Store hit-to-finding links with evidence anchors and distinguish direct matches from discoveries during follow-up. Record per-stage wall time, summed worker time, queue time, retries, bytes, coverage, cache hits and review effort separately.

For k consumers, compare independent cost kE + ΣD with shared cost E + W + kR + ΣD, where E is extraction, W persistence, R read and D detector work. Reuse wins when (k−1)E > W + kR. No universal speedup follows from the four receipts. Require equal candidate IDs on the historical inputs, recovered #51–53 and #93, identical review anchors and explicit missing-data counts before replacing an extractor. Then alternate fresh and cached passes at equal worker counts and report median and p95 by document size.

## Seven proposed detectors

These are design proposals. Scores out of 100 give my proposed build order. Timing figures are warm per-eligible-paper engineering budgets excluding extraction, index build and review. Flag rates are untested planning hypotheses, never observed confirmation rates. Start with split-series reuse and the two clinical checks. For the pilot, sample eligible negatives and every promoted case, hold out linked papers together and blind reviewers to scores. Track direct confirmed H/C per 1,000 eligible papers and per reviewer-hour alongside missing coverage.

### 1. Split-series workbook reuse

Find a new panel assembled from segments of at least two earlier panels across papers, including a source split across different workbooks. The existing block scanner resets per book.

Index rolling hashes of ordered value pairs, retaining file, sheet, cell addresses and row gaps. Drop common axes and frequent controls. Extend rare matches against original values. Require two disjoint exact spans of at least 20 diverse rows covering at least 80% of the target and conflicting sample descriptions.

**Review.** Provide both source ranges, boundary and a row diff. Exclude shared controls, explicit reuse, versions, calibration grids, mirrored repositories and common datasets. Never infer copy direction from publication date alone.

**Pilot.** Split a copy of the confirmed #93 fixture across mock documents. Test identical axes with independent values, declared controls and a one-row gap.

Inputs include OOXML numeric columns, panel labels, paper relationships, series postings. Priority 96/100 · 9 ms · Untested pilot hypothesis, 1–6 per 1,000 eligible papers flagged · medium false-positive risk.

### 2. Primary endpoint version audit

Compare a claimed prespecified primary endpoint with dated versions of the same trial. Require a different endpoint or time window first documented after the reported analysis or unblinding, plus omission of the earlier primary outcome.

Join own-study NCT mentions to arm, population, endpoint, time unit and analysis date. Compare original, last pre-analysis and publication-time records. Abstain on incomplete histories or ambiguous chronology.

**Review.** Show quoted claim, dated diff and protocol links. Check amendments, co-primary endpoints, late uploads, secondary analyses and translation. Registration timing alone proves nothing.

**Pilot.** Seed a post-analysis switch and a documented pre-analysis amendment. Hold out entire trial families.

Inputs include JATS claims, trial history, protocol versions. Priority 94/100 · 4 ms · Untested pilot hypothesis, 1–5 per 1,000 eligible papers flagged · medium false-positive risk.

### 3. Kaplan–Meier risk ledger

Pair each unweighted survival staircase with its risk row. For a closed cohort, test whether the greatest plausible survival ratio across a time interval is below the smallest plausible remaining-risk ratio.

With starting risk n0 and ending risk n1, deaths alone give S1/S0 = n1/n0. Removing some subjects through censoring instead of death can only increase survival. Search over tick calibration, stroke width, ties and immediately-before/after conventions. Require positive denominators and a violation under every alignment.

**Review.** Overlay curve, ticks, risks and the bound. Exclude delayed entry, weights, landmarks, competing-risk incidence, smoothed estimates and ambiguous arm colors. Check caption and original PDF.

**Pilot.** Test known event and censor histories, injected extra drops, simultaneous events and alternate tick conventions.

Inputs include PDF paths and spans, risk tables, JATS methods. Priority 91/100 · 12 ms · Untested pilot hypothesis, 1–4 per 1,000 eligible papers flagged · medium false-positive risk.

### 4. Panel reuse across unrelated cohorts

Retrieve cropped or mirrored panel matches across papers that share neither exact embedded object hashes nor a disclosed image source.

Extract textured regions once. Retrieve 20 nearest neighbors per panel, fit a geometric transform on local features, then require distributed inliers and held-out texture agreement exceeding shifted controls. Require incompatible cohort labels and exclude related versions.

**Review.** Show matched areas, transform, residual and both captions. Suppress publisher art, scale bars, common atlases, shared controls, reprints and split-page continuation. Human review sees the uncropped pages.

**Pilot.** Test cropped and recolored positives against all five rejected PDF candidates plus unrelated same-template figures. Split by publisher.

Inputs include PDF placements, panel descriptors, caption links, paper relationships. Priority 86/100 · 35 ms · Untested pilot hypothesis, 0.5–5 per 1,000 eligible papers flagged · medium false-positive risk.

### 5. Accession ownership conflict

Reconcile an explicit new-data claim with public repository metadata. Seek a conflicting organism or collection claim corroborated by an unrelated older deposit with the same file digest and byte count.

Expand series, study, sample and run relations from a pinned metadata export. Compare like file types only, collapse mirrors and aliases. Require independent identifiers, explicit original collection and comparable digest semantics. No sequence processing.

**Review.** Show claims, releases, accession lineage and file metadata. Check ID typos, mixed samples, shared controls, reference files, embargo timing and declared reanalysis. A checksum match alone is insufficient.

**Pilot.** Use mirrored submissions and public reanalyses as negatives. Inject relabeled metadata with a duplicated digest and verify missing fields cause abstention.

Inputs include JATS availability spans, GEO and SRA metadata, file digest index, taxonomy labels. Priority 83/100 · 3 ms · Untested pilot hypothesis, 0.5–3 per 1,000 eligible papers flagged · medium false-positive risk.

### 6. Approval scope collision graph

Find the same rare committee-scoped approval identifier attached to incompatible declared approving bodies or mutually exclusive project descriptions.

Preserve raw ID, leading zeros, issuer and year. Normalize Unicode and punctuation conservatively. Group by issuer family and full identifier, compare site, period and title across unrelated cohorts. Require a second independent discrepancy before review.

**Review.** Show both passages, issuer resolution and exclusions. Suppress short local numbers, shared review boards, umbrella permits, multicenter studies, follow-ups and translations. If scope cannot be established, abstain.

**Pilot.** Test known multicenter protocols and reassigned local numbers against planted incompatible scopes. Hold out institutions.

Inputs include JATS ethics spans, institution aliases, protocol graph. Priority 73/100 · 2 ms · Untested pilot hypothesis, 0.2–2 per 1,000 eligible papers flagged · high false-positive risk.

### 7. Rare revision and XMP lineage

Find unrelated submissions with a shared rare revision history and a corroborating document lineage identifier. Extend beyond the workbook creator field.

Extract w:rsidRoot and the full revision set from original DOCX, plus XMP DocumentID, OriginalDocumentID and DerivedFrom when present. Require matching root, at least three additional rare shared revision IDs and a shared lineage token across two author-source packages.

**Review.** Show pseudonymized token frequencies, artifact versions and independent content conflicts. Filter templates, production systems, translators, preprints and shared author groups. Restrict this signal to internal triage.

**Pilot.** Use derivative versions, institutional templates and regenerated PDFs as controls. Plant matched revision sets with different lineage and require rejection.

Inputs include DOCX revision metadata, PDF XMP, template frequencies, paper relationships. Priority 67/100 · 2 ms · Untested pilot hypothesis, 0.1–1 per 1,000 eligible papers flagged · high false-positive risk.

## Reconciliation and database receipt

Read the registry/X-ray receipt for hit IDs and both statistics files for measurements. Compare workbook receipt checksums against manifest and results, and the table receipt against sweep metrics. Check all retained IDs against scanner hits. Join the 22 completed roles by paper and sum finish minus start per role. Verify one review per finding through #111. Screening and agent clocks use different units of effort.

Logged benchmark IDs 7–55 with the systems-roi v1 note. They comprise four sweep totals, nine receipt stages, eleven paired audits, two role totals and 23 replay measurements. Proposed ideas from ideation-systems-roi have IDs 8–14. All fields were read back after insertion.

Use only `end_to_end` for sweep rankings. Acquisition rows use attempted papers and accepted files, with zero detection events. Analysis rows use scanned papers and the scanner's native unit. The workbook summary adds ten provenance collisions. Replay rows provide separate measured clocks for functions or shared groups. They inherit historical retention only when outputs matched. Timings for detectors inside one shared function are intentionally grouped. The helper computes ms/paper and 100 × verified / papers, rounded to three and four decimals. For audit roles, verified means initial H/C at filing or confirmed at any severity after review. Per-paper paired rows use confirmed at any severity. Multiple findings can yield rates above 100. Confirmation always counts distinct confirmed High/Critical findings. Zeros on extraction or unreviewed stages mean no documented conversion. Never add overlapping replay, paired and role rows.
