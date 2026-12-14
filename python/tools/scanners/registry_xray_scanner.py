"""Run with .venv/bin/python -m tools.scanners.registry_xray_scanner ACTION.

collect caches the two live corpora. nct and pdf write candidate evidence.
publish consumes a reviewed subset in reviewed.json, never auto-promoting
a lexical mismatch or a PDF layout anomaly as a verified finding.
"""
import argparse
import asyncio
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import re
import time

import pymupdf as fitz
import httpx
from lxml import etree, html
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rapidfuzz import fuzz, process

from tools import db, ingest

OUT = db.ROOT_DIR / "data/sweeps/registry_xray"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
CT = "https://clinicaltrials.gov/api/v2/studies/"
RCT = 'OPEN_ACCESS:y AND SRC:PMC AND PUB_TYPE:"Randomized Controlled Trial" AND NCT0*'
PDF = ('OPEN_ACCESS:y AND ("western blot" OR "immunohistochemistry" OR '
       '"transwell" OR "flow cytometry") AND PUB_YEAR:[2019 TO 2026]')
NCT = re.compile(r'NCT[0-9]{8}(?![0-9])', re.I)


def save(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2))


def load(name):
    return json.loads((OUT / name).read_text())


async def get(client, url, *, params=None, limit=None):
    for attempt in range(4):
        delay = 2 ** attempt
        try:
            async with client.stream('GET', url, params=params) as r:
                r.raise_for_status()
                if limit and int(r.headers.get('content-length', 0)) > limit:
                    raise ValueError("oversize")
                body = bytearray()
                async for block in r.aiter_bytes():
                    body.extend(block)
                    if limit and len(body) > limit:
                        raise ValueError("oversize")
                return bytes(body)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
            if exc.response.status_code == 429:
                hint = exc.response.headers.get("retry-after", "")
                delay = max(30 * (attempt + 1), int(hint) if hint.isdigit() else 0)
                print("Rate limited", url, "waiting", delay, flush=True)
        except httpx.TransportError:
            if attempt == 3:
                raise
        await asyncio.sleep(delay)


async def search(client, kind):
    query = RCT if kind == 'nct' else PDF
    papers = {}
    cursor = '*'
    queries = []
    for page in range(3 if kind == 'nct' else 1):
        while True:
            params = dict(query=query, format='json', pageSize=250, cursorMark=cursor,
                          resultType='core' if kind == 'nct' else 'lite')
            data = json.loads(await get(client, EPMC, params=params))
            queries.append(dict(**params, hits=data['hitCount']))
            print(kind, page, queries[-1], flush=True)
            if query == RCT and not data['hitCount']:
                query = RCT.replace('SRC:PMC', 'IN_PMC:y')
                continue
            break
        for p in data['resultList']['result']:
            pmc = p.get('pmcid')
            if not pmc or p.get('isOpenAccess') != 'Y':
                continue
            entry = dict(pmcid=pmc, doi=p.get('doi'), title=p['title'],
                         journal=p.get('journalTitle') or p.get('journalInfo', {}).get('journal', {}).get('medlineAbbreviation'),
                         year=int(p['pubYear']), published=p.get('firstPublicationDate'))
            if kind == 'nct':
                types = p.get('pubTypeList', {}).get('pubType', [])
                if 'randomized controlled trial' not in [t.lower() for t in types]:
                    continue
                entry.update(abstract=html.fromstring(p.get('abstractText') or '<p/>').text_content(),
                             authors=p.get('authorString'), types=types,
                             mesh=[m['descriptorName'] for m in p.get('meshHeadingList', {}).get('meshHeading', [])])
            papers[pmc] = entry
        print(kind, len(papers), flush=True)
        if len(papers) >= 500 or not data.get('nextCursorMark'):
            break
        cursor = data['nextCursorMark']
    save(kind + '_discovery.json', queries)
    return list(papers.values())[:550]


async def collect(kind):
    start = time.monotonic()
    folder = OUT / kind
    folder.mkdir(exist_ok=True, parents=True)
    ext = 'xml' if kind == 'nct' else 'pdf'
    slots = asyncio.Semaphore(10 if kind == 'pdf' else 14)
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        papers = await search(client, kind)
        save(kind + '_papers.json', papers)

        async def download(p):
            pmc = p['pmcid']
            async with slots:
                try:
                    files = etree.fromstring(await get(client, ingest.PMC_S3_BASE,
                                                       params={'list-type': 2, 'prefix': pmc + '.'}))
                    keys = [k.text for k in files.findall('.//{*}Key')
                            if re.fullmatch(rf'({pmc}\.\d+)/\1\.{ext}', k.text)]
                    if not keys:
                        raise ValueError("no object")
                    key = max(keys, key=lambda k: int(k.split('.')[1].split('/')[0]))
                    payload = await get(client, ingest.PMC_S3_BASE + '/' + key,
                                        limit=15_000_000 if kind == 'pdf' else None)
                    (folder / f'{pmc}.{ext}').write_bytes(payload)
                    p.update(key=key, size=len(payload))
                except (ValueError, httpx.HTTPError, etree.XMLSyntaxError) as e:
                    p.update(error=str(e))
        await asyncio.gather(*(download(p) for p in papers))
    save(kind + '_papers.json', papers)
    metrics = dict(discovered=len(papers), downloaded=sum('key' in p for p in papers),
                   collection_sec=time.monotonic()-start)
    save(kind + '_collection.json', metrics)
    print(kind, metrics, flush=True)


async def collect_all():
    await asyncio.gather(collect('nct'), collect('pdf'))


def region(rect):
    return [round(x, 3) for x in rect]


def inspect_image(doc, xref):
    raw = doc.xref_stream_raw(xref)
    obj = doc.extract_image(xref)
    if not obj:
        return None
    with Image.open(io.BytesIO(obj['image'])) as image:
        image.thumbnail((512, 512))
        gray = image.convert('L')
        pixels = np.asarray(gray)
        if gray.entropy() < 4 or pixels.std() < 12 or (pixels > 245).mean() > .75:
            return None
        return dict(sha256=hashlib.sha256(raw).hexdigest(), entropy=round(gray.entropy(), 3),
                    pixel_sha256=hashlib.sha256(doc.xref_stream(xref)).hexdigest())


def white_boxes(page):
    for drawing in page.get_drawings():
        fill = drawing['fill']
        if not fill or min(fill) < .95 or drawing['fill_opacity'] < .99 or len(drawing['items']) != 1:
            continue
        item = drawing['items'][0]
        if item[0] == 're' and item[1].width >= 3 and item[1].height >= 2:
            yield item[1], drawing['seqno']


def hidden_text(traces, box, seq):
    spans = []
    for span in traces:
        if span['seqno'] >= seq or span['type'] == 3 or not span['opacity'] or not box.intersects(span['bbox']):
            continue
        text = ''.join(chr(c) for c, _, _, bbox in span['chars']
                       if (box & fitz.Rect(bbox)).get_area() > .8 * fitz.Rect(bbox).get_area()).strip()
        if text:
            spans.append(dict(text=text, seq=span['seqno'], span=region(span['bbox'])))
    return spans


def raw_region(doc, obj, rect):
    # Map the covered rectangle through the inverse image placement matrix.
    matrix = fitz.Matrix(*obj['transform'])
    uv = (rect * ~matrix) & fitz.Rect(0, 0, 1, 1)
    with Image.open(io.BytesIO(doc.extract_image(obj['xref'])['image'])) as src:
        crop = src.crop(tuple((uv * fitz.Matrix(src.width, src.height)).irect))
        return crop.convert("RGB")


def inspect_pdf(paper):
    pmc = paper['pmcid']
    placements, boxes, errors = [], [], []
    counts = Counter()
    cache = {}
    fitz.TOOLS.mupdf_display_errors(False)
    with fitz.open(OUT / 'pdf' / (pmc + '.pdf')) as doc:
        for page in doc:
            counts['pages'] += 1
            refs = {row[0] for row in page.get_images(full=True)}
            infos = page.get_image_info(xrefs=True)
            log = page.get_bboxlog()
            order = [(i, fitz.Rect(r)) for i, (kind, r) in enumerate(log) if kind == 'fill-image']
            whites = list(white_boxes(page))
            counts['white_rectangles'] += len(whites)
            traces = page.get_texttrace() if whites else []
            counts['image_placements'] += len(infos)
            for idx, info in enumerate(infos):
                ref = info['xref']
                rect = fitz.Rect(info['bbox'])
                if ref not in refs or not ref or min(info['width'], info['height']) < 120:
                    continue
                if min(rect.width, rect.height) < 28 or rect.y1 < 55 or rect.y0 > page.cropbox.height - 55:
                    continue
                if ref not in cache:
                    try:
                        cache[ref] = inspect_image(doc, ref)
                    except (OSError, ValueError, RuntimeError) as exc:
                        errors.append([ref, str(exc)])
                        cache[ref] = None
                if not cache[ref]:
                    continue
                obj = dict(pmcid=pmc, page=page.number+1, xref=ref, bbox=region(rect),
                           transform=list(info['transform']), size=[info['width'], info['height']], **cache[ref])
                placements.append(obj)
                if not whites:
                    continue
                if len(order) != len(infos) or not order[idx][1].intersects(rect):
                    counts['uncertain_draw_order'] += 1
                    continue
                seq = order[idx][0]
                for white, top in whites:
                    covered = rect & white
                    if top <= seq or covered.is_empty or covered.get_area() < white.get_area() * .95:
                        continue
                    ratio = covered.get_area() / rect.get_area()
                    if not .0002 <= ratio < .90:
                        continue
                    spans = hidden_text(traces, covered, top)
                    if not spans and (ratio < .001 or min(covered.width, covered.height) < 3):
                        continue
                    crop = raw_region(doc, obj, covered)
                    values = np.asarray(crop.convert('L'))
                    if not spans and ((values < 220).mean() < .25 or values.std() < 12):
                        continue
                    pix = page.get_pixmap(matrix=fitz.Matrix(3, 3), clip=covered, colorspace=fitz.csGRAY)
                    if not pix.width or (np.frombuffer(pix.samples, np.uint8) >= 240).mean() < .7:
                        continue
                    boxes.append(dict(kind='occlusion', image=obj, image_seq=seq, box_seq=top,
                                      box=region(white), hidden=spans, area_fraction=ratio,
                                      raw_dark_fraction=float((values < 220).mean())))
    counts['photo_placements'] = len(placements)
    return dict(pmcid=pmc, counts=dict(counts), placements=placements, boxes=boxes, errors=errors)


def reuse_candidate(group, cross, journals):
    # Keep raw counts, but exclude recurring publisher furniture from promotion.
    first = group[0]['bbox']
    template = (cross and len({journals[o['pmcid']] for o in group}) == 1
                and all(o['page'] == 1 and max(fitz.Rect(o['bbox']).width, fitz.Rect(o['bbox']).height) < 90
                        and all(abs(a-b) < 2 for a, b in zip(first, o['bbox'])) for o in group))
    return dict(kind='cross_paper' if cross else 'reuse', images=group, journal_template=template)


def xray_pdf():
    start = time.monotonic()
    papers = [p for p in load('pdf_papers.json') if 'key' in p]
    counts = Counter()
    groups = defaultdict(list)
    candidates, records, failures = [], [], {}
    with ProcessPoolExecutor(max_workers=4) as pool:
        jobs = {p['pmcid']: pool.submit(inspect_pdf, p) for p in papers}
        for pmc, job in jobs.items():
            try:
                result = job.result()
            except Exception as exc:
                failures[pmc] = repr(exc)
                print(pmc, exc)
                continue
            records.append(result)
            counts.update(result['counts'])
            candidates.extend(result['boxes'])
            for obj in result['placements']:
                group = groups[obj['pixel_sha256']]
                if not any(other['pmcid'] == pmc and other['page'] == obj['page'] and
                           (fitz.Rect(other['bbox']) & fitz.Rect(obj['bbox'])).get_area()
                           > .9 * fitz.Rect(obj['bbox']).get_area() for other in group):
                    group.append(obj)
            if len(records) % 25 == 0:
                print(len(records), counts, len(candidates), flush=True)
    journals = {p['pmcid']: p['journal'] for p in papers}
    for group in groups.values():
        if len(group) > 1:
            cross = len({o['pmcid'] for o in group}) > 1
            candidates.append(reuse_candidate(group, cross, journals))
    save('pdf_scan.json', records)
    metrics = dict(**counts, failures=failures,
                   oversize=sum(p.get('error') == 'oversize' for p in load('pdf_papers.json')), image_errors=sum(len(r['errors']) for r in records),
                   candidate_types=dict(Counter(c['kind'] for c in candidates)))
    finish('pdf', start, len(records), counts['image_placements'], candidates, metrics)


def finish(kind, start, papers, items, candidates, metrics):
    save(kind + '_candidates.json', candidates)
    collection = load(kind + '_collection.json')
    metrics.update(collection, analysis_sec=time.monotonic() - start)
    stats = dict(papers_scanned=papers, items_scanned=items, raw_hits=len(candidates),
                 duration_sec=metrics['analysis_sec'] + metrics['collection_sec'], metrics=metrics)
    save(kind + '_stats.json', stats)
    print(stats, flush=True)


def clean(node):
    return ' '.join(''.join(node.itertext()).split())


def registrations(p):
    root = etree.parse(OUT / 'nct' / (p['pmcid'] + '.xml'),
                       etree.XMLParser(resolve_entities=False, no_network=True))
    ids = {s.upper() for s in NCT.findall(etree.tostring(root, encoding='unicode') + ' ' + p['abstract'])}
    quotes = defaultdict(list)
    claims = []
    for para in root.xpath('//p | //abstract[not(.//p)]'):
        ancestors = list(para.iterancestors())
        abstract = any(n.tag == 'abstract' for n in ancestors)
        headings = [clean(t) for n in reversed(ancestors) for t in n.findall('title') if n.tag in ('sec', 'abstract')]
        section = ' / '.join(headings)
        methods = re.search(r'method|design|protocol|registration|ethic|participant|randomi[sz]ation|study population|recruitment', section, re.I)
        excluded = re.search('discussion|background|introduction|review of', section, re.I)
        text = clean(para)
        if abstract or methods or re.search('result|recruit|enroll', section, re.I):
            for match in re.finditer(r'(?:(?:randomi[sz]ed|enrolled|recruited|included)\s+(?:a total of\s+)?|(?:a total of|overall,?)\s+)([\d,]+)\s+(?:eligible\s+)?(?:patients|adults|men|women|children|participants|subjects|individuals)|\b([\d,]+)\s+(?:patients|participants|subjects|individuals)\s+(?:were\s+)?(?:enrolled|randomi[zs]ed|recruited)', text, re.I):
                value = match[1] or match[2]
                if value.replace(',', '').isdigit():
                    claims.append(dict(n=int(value.replace(',', '')), quote=text[max(0, match.start()-65):match.end()+60], section=section))
        for match in NCT.finditer(text):
            nct = match.group().upper()
            ids.add(nct)
            around = text[max(0, match.start()-175):match.end()+100]
            registration = re.search(r'registered|registration|clinical\s*trials?\s*\.\s*gov|trial number|trial identifier', section + ' ' + around, re.I)
            own = bool((abstract or methods) and not excluded and registration)
            quotes[nct].append(dict(section=('Abstract / ' if abstract else '')+section, quote=around, own=own))
    return [dict(pmcid=p['pmcid'], nct=n, quotes=sorted(quotes[n], key=lambda q: not q['own']),
                 claims=claims) for n in sorted(ids)]


def study_fields(data):
    section = data['protocolSection']
    ident = section['identificationModule']
    status = section.get('statusModule', {})
    return dict(nctId=ident['nctId'], briefTitle=ident.get('briefTitle'), officialTitle=ident.get('officialTitle'),
                conditions=section.get('conditionsModule', {}).get('conditions', []),
                interventions=[i['name'] for i in section.get('armsInterventionsModule', {}).get('interventions', [])],
                leadSponsor=section.get('sponsorCollaboratorsModule', {}).get('leadSponsor', {}).get('name'),
                officials=[i.get('name') for i in section.get('contactsLocationsModule', {}).get('overallOfficials', [])],
                enrollment=section.get('designModule', {}).get('enrollmentInfo', {}),
                status=status.get('overallStatus'), start=status.get('startDateStruct', {}),
                firstSubmitDate=status.get('studyFirstSubmitDate'),
                lastUpdate=status.get('lastUpdateSubmitDate'))


def variants(nct):
    digits = nct[3:]
    neighbors = {digits[:i] + d + digits[i+1:] for i in range(8) for d in '0123456789'}
    neighbors.update(digits[:i] + digits[i:i+2][::-1] + digits[i+2:] for i in range(7))
    return sorted('NCT' + s for s in neighbors if s != digits)


async def lookup(ids, *, individual=False):
    # Use API v2 query.id batches to avoid rate limiting. Only individual
    # lookup can establish a 404. Re-fetch each candidate individually.
    found = {}
    if not individual:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
            async def batch(chunk):
                data = json.loads(await get(client, CT.rstrip('/'), params={
                    "query.id": ",".join(chunk), "pageSize": 100,
                    "fields": "NCTId,BriefTitle,OfficialTitle,Condition,InterventionName,LeadSponsorName,OverallOfficialName,EnrollmentInfo,OverallStatus,StartDateStruct,StudyFirstSubmitDate,LastUpdateSubmitDate"}))
                for study in data["studies"]:
                    record = study_fields(study)
                    if record["nctId"] in chunk:
                        found[record["nctId"]] = dict(http=200, record=record, via="query.id")
            for offset in range(0, len(ids), 100):
                await asyncio.gather(*(batch(ids[i:i+50]) for i in range(offset, min(offset+100, len(ids)), 50)))
                print("Registry records", len(found), flush=True)
                await asyncio.sleep(1)
        ids = [n for n in ids if n not in found]
    if not ids:
        return found
    slots = asyncio.Semaphore(16)
    async with httpx.AsyncClient(timeout=40, follow_redirects=True) as client:
        async def fetch(nct):
            async with slots:
                try:
                    try:
                        return dict(http=200, record=study_fields(json.loads(await get(client, CT+nct))))
                    except httpx.HTTPStatusError as e:
                        if e.response.status_code != 404:
                            raise
                    neighbors = variants(nct)
                    data = json.loads(await get(client, CT.rstrip('/'), params={
                        'query.id': ','.join(neighbors), 'pageSize': 100}))
                    return dict(http=404, checked=len(neighbors),
                                neighbors=[study_fields(d) for d in data['studies']])
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    return dict(error=str(exc))
        found.update(zip(ids, await asyncio.gather(*(fetch(n) for n in ids))))
        return found


STOP = set("""study studies effect effects treatment clinical trial trials efficacy safety intervention
randomized controlled randomised pilot phase double blind parallel multicenter multicentre group
versus participants compared comparison outcomes standard care control patient patients adults among
with from this after that were their placebo prospective open label single based impact protocol
evaluation evaluate therapy disease women children healthy using assessing randomized analysis
following people associated effectiveness results design first primary secondary during received
randomly assigned between weeks months hospital university medical center research institute""".split())


def tokens(value):
    return sorted(set(re.findall('[a-z0-9]{4,}', value.lower())) - STOP)


def overlap(p, record):
    def compare(a, b):
        left, right = tokens(a), tokens(b)
        matches = [w for w in left if process.extractOne(w, right, scorer=fuzz.ratio, score_cutoff=86)]
        return matches
    title = ' '.join(filter(None, [record['briefTitle'], record['officialTitle']]))
    topic = ' '.join(record['conditions'] + record['interventions'])
    return dict(title=compare(p['title'], title+' '+topic),
                topic=compare(topic, ' '.join([p['title'], p['abstract'], *p['mesh']])),
                detail=compare(title, p['abstract']),
                team=compare(' '.join(filter(None, [record['leadSponsor'], *record['officials']])), p['authors'] or ''))


def reconcile(p, item, response):
    if 'error' in response:
        return []
    if response['http'] == 404:
        item['neighbor_matches'] = {r['nctId']: overlap(p, r) for r in response['neighbors']}
        return ['possible_typo' if response['neighbors'] else 'possible_phantom']
    record = response['record']
    shared = item['overlap'] = overlap(p, record)
    flags = []
    if not shared['title'] and len(shared['topic']) <= 1 and len(shared['detail']) <= 2:
        flags.append('low_overlap')
    enroll = record['enrollment']
    if record['status'] == 'COMPLETED' and enroll.get('type') == 'ACTUAL' and enroll.get('count'):
        if any(c['n'] > 3 * enroll['count'] for c in item['claims']):
            flags.append('enrollment')
    date = p.get('published')
    if date and record['start'].get('type') == 'ACTUAL' and record['start'].get('date', '') > date:
        flags.append('post_publication_start')
    if date and (record['firstSubmitDate'] or '') > date:
        flags.append('post_publication_submission')
    return flags


async def nct_reconciler():
    start = time.monotonic()
    papers = {p['pmcid']: p for p in load('nct_papers.json') if 'key' in p}
    items = [i for p in papers.values() for i in registrations(p)]
    ids = sorted({i['nct'] for i in items})
    print(len(items), len(ids), flush=True)
    records = await lookup(ids)
    save('ctgov.json', records)
    verify = {i['nct'] for i in items if records[i['nct']].get('via')
              and reconcile(papers[i['pmcid']], i, records[i['nct']])}
    for n, result in (await lookup(sorted(verify), individual=True)).items():
        if 'error' not in result:
            records[n] = result
        else:
            records[n]['recheck_error'] = result['error']
    save('ctgov.json', records)
    candidates = []
    for item in items:
        response = records[item['nct']]
        item['own'] = any(q['own'] for q in item['quotes'])
        item['flags'] = reconcile(papers[item['pmcid']], item, response)
        if item['flags'] and item['own']:
            candidates.append(item)
    save('nct_scan.json', items)
    metrics = dict(unique_ncts=len(ids), papers_with_nct=len({i['pmcid'] for i in items}),
                   eligible_pairs=sum(i['own'] for i in items),
                   responses=dict(Counter(str(r.get('http', 'error')) for r in records.values())),
                   candidate_types=dict(Counter(f for i in candidates for f in i['flags'])))
    finish('nct', start, len(papers), len(items), candidates, metrics)


def overlay(candidate, index):
    folder = OUT / 'overlays'
    folder.mkdir(exist_ok=True)
    objects = candidate['images'] if 'images' in candidate else [candidate['image']]
    rows = []
    for obj in objects:
        pmc, page_num, ref = obj['pmcid'], obj['page'], obj['xref']
        with fitz.open(OUT / 'pdf' / f'{pmc}.pdf') as doc:
            rect = fitz.Rect(obj['bbox'])
            zoom = min(6, 1450 / max(rect.width, rect.height))
            pix = doc[page_num-1].get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect)
            published = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            raw = Image.open(io.BytesIO(doc.extract_image(ref)['image'])).convert('RGB')
        for panel in (published, raw):
            panel.thumbnail((1380, 1500), Image.Resampling.LANCZOS)
        row = Image.new('RGB', (2840, 115 + max(published.height, raw.height)), '#eef1f4')
        draw = ImageDraw.Draw(row)
        for x, panel, label in [(20, published, "Published crop"), (1440, raw, "Unmasked raw /XObject")]:
            draw.text((x, 14), label, fill='#152439', font=ImageFont.load_default(size=34))
            draw.text((x, 59), f'{pmc}    page {page_num}    xref {ref}', fill='#345472',
                      font=ImageFont.load_default(size=24))
            row.paste(panel, (x, 95))
        rows.append(row)
    result = Image.new('RGB', (2840, sum(row.height for row in rows)))
    y = 0
    for row in rows:
        result.paste(row, (0, y))
        y += row.height
    path = folder / f'{index:04d}-{objects[0]["pmcid"]}.png'
    result.save(path)
    return str(path.relative_to(db.ROOT_DIR))


def publish():
    """Review format: {nct: [{index, pmcid, detector, summary, score}], pdf: [...]}."""
    if (OUT / 'receipt.json').exists():
        raise RuntimeError('Already logged. Archive previous sweep before publishing again.')
    review = load('reviewed.json')
    studies = load('ctgov.json')
    db.init_db()
    receipt = {}
    promote = {}
    for kind, scanner in [('nct', 'nct_reconciler'), ('pdf', 'xray_pdf')]:
        candidates = load(kind + '_candidates.json')
        papers = {p['pmcid']: p for p in load(kind + '_papers.json')}
        stats = load(kind + '_stats.json')
        stats['metrics']['discovery'] = load(kind + '_discovery.json')
        stats['metrics']['item_unit'] = 'paper-NCT pair' if kind == 'nct' else 'image placement'
        hits = []
        for decision in review[kind]:
            idx, pmc = decision['index'], decision['pmcid']
            evidence = candidates[idx].copy()
            if kind == 'nct':
                if pmc != evidence['pmcid'] or not evidence['own']:
                    raise ValueError('Unmatched registration')
                response = studies[evidence['nct']]
                if 'error' in response or 'recheck_error' in response:
                    raise ValueError('Registry lookup incomplete')
                evidence.update(registry=response, api=CT+evidence['nct'])
            else:
                if evidence.get('journal_template'):
                    raise ValueError('Recurring publisher graphic')
                if pmc not in {o['pmcid'] for o in evidence.get('images', [evidence.get('image')])}:
                    raise ValueError('Unmatched image')
                evidence.update(overlay=overlay(evidence, idx))
            evidence.update(source=ingest.PMC_S3_BASE+'/'+papers[pmc]['key'], review=decision)
            hits.append(dict(scanner_name=scanner, detector_type=decision['detector'], paper_id=pmc,
                             score=decision['score'], summary=decision['summary'], evidence=evidence,
                             **{k: papers[pmc][k] for k in ('doi', 'title', 'journal', 'year')}))
            promote[pmc] = max(promote.get(pmc, 0), decision['score'])
        sweep = db.log_sweep_run(scanner_name=scanner,
                                 corpus_description=stats['metrics']['discovery'][-1]['query'],
                                 high_precision_hits=len(hits), **stats)
        receipt[scanner] = dict(sweep_id=sweep, hits=[db.add_scanner_hit(sweep_id=sweep, **hit) for hit in hits])
        save('receipt.json', receipt)
    ingest.DATA_DIR = OUT / 'promoted'
    receipt['queued'] = []
    for pmc in sorted(promote, key=promote.get, reverse=True)[:3]:
        with db.db_session() as conn:
            existing = conn.execute('SELECT status FROM papers WHERE id=?', (pmc,)).fetchone()
        if existing:
            receipt.setdefault('already_ingested', {})[pmc] = existing['status']
        else:
            record = ingest.fetch_pmc_paper(pmc)
            receipt['queued'].append(record['id'])
        save('receipt.json', receipt)
    save('receipt.json', receipt)
    print(receipt)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['collect', 'nct', 'pdf', 'publish'])
    action = parser.parse_args().action
    if action == 'collect':
        asyncio.run(collect_all())
    elif action == 'nct':
        asyncio.run(nct_reconciler())
    elif action == 'pdf':
        xray_pdf()
    else:
        publish()
