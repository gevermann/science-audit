"""Tabular consistency sweep. Run with python -B -m tools.scanners.tabhash_impossibility_scanner.
Default writes candidates only. Review candidates before --log (see --help).
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import gzip
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
import re
import sys
import time

import httpx
from lxml import etree as ET
import numpy as np
from scipy import special
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / 'data/sweeps/tabhash'
NAME = 'tabhash_impossibility_scanner'
EPMC = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
S3 = 'https://pmc-oa-opendata.s3.amazonaws.com'
TOPICS = {
    'trials': ('2026', '"randomized controlled trial"'),
    'oncology': ('2024', 'cancer OR carcinoma OR oncology'),
    'psychology': ('2025', 'psychology OR anxiety OR depression'),
    'cardiology': ('2023', 'cardiac OR coronary OR cardiology'),
    'pharmacology': ('2022', 'pharmacology OR pharmacokinetics OR pharmacodynamics OR "rats"'),
}
EXCLUDE = re.compile(r'\breview\b|meta[- ]?analy|\bprotocol\b|correction:|retract|editorial|commentary|case report|pooled analysis', re.I)


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False))


async def request(client, url, **kw):
    for attempt in range(3):
        try:
            response = await client.get(url, **kw)
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            if attempt == 2 or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (400, 403, 404)):
                raise
            await asyncio.sleep(2**attempt)


async def harvest():
    OUT.mkdir(parents=True, exist_ok=True)
    cache = OUT / 'xml'
    cache.mkdir(exist_ok=True)
    start = time.monotonic()
    queries, papers, failures = {}, {}, {}
    async with httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=28),
                                 follow_redirects=True) as client:
        async def search(topic):
            end, terms = TOPICS[topic]
            fields = ' OR '.join(f'TITLE_ABS:{term}' for term in terms.split(' OR '))
            query = (f'OPEN_ACCESS:Y AND IN_PMC:Y AND FIRST_PDATE:[2018-01-01 TO {end}-12-31] '
                     f'AND ({fields}) AND TABLE:"mean" AND TABLE:"SD" '
                     'NOT (PUB_TYPE:"Review" OR PUB_TYPE:"Meta-Analysis" OR TITLE:protocol)')
            queries[topic] = query
            res = await request(client, EPMC, params=dict(query=query, format='json', pageSize=240))
            rows = res.json()['resultList']['result']
            print(topic, len(rows), flush=True)
            return rows

        results = await asyncio.gather(*(search(topic) for topic in TOPICS), return_exceptions=True)
        for topic, rows in zip(TOPICS, results):
            if isinstance(rows, Exception):
                failures[topic] = str(rows)
                continue
            for row in rows:
                pid = row.get('pmcid', '')
                if (re.fullmatch(r'PMC\d+', pid) and row.get('isOpenAccess') == 'Y'
                        and not EXCLUDE.search(str(row.get('title')) + ' ' + str(row.get('pubType')))):
                    papers.setdefault(pid, dict(row, topic=topic))
        print('Selected', len(papers), failures, flush=True)
        semaphore = asyncio.Semaphore(28)

        async def fetch(pid):
            async with semaphore:
                path = cache / f'{pid}.xml.gz'
                try:
                    listing = await request(client, S3, params={'list-type': '2', 'prefix': pid + '.'})
                    keys = ET.fromstring(listing.content).findall('.//{*}Key')
                    versions = [int(m[1]) for key in keys if (m := re.fullmatch(
                        rf'{pid}\.(\d+)/{pid}\.\1\.xml', key.text))]
                    if not versions:
                        raise ValueError('no JATS version')
                    ver = f'{pid}.{max(versions)}'
                    url = f'{S3}/{ver}/{ver}.xml'
                    data = (await request(client, url)).content
                    doc = ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))
                    if doc.get('article-type') not in ('research-article', 'brief-report', 'clinical-trial'):
                        raise ValueError('article-type ' + str(doc.get('article-type')))
                    path.write_bytes(gzip.compress(data, compresslevel=1))
                    papers[pid].update(xml=url, sha256=hashlib.sha256(data).hexdigest())
                except (httpx.HTTPError, ValueError, ET.XMLSyntaxError) as exc:
                    failures[pid] = str(exc)
        for i, task in enumerate(asyncio.as_completed(map(fetch, papers)), 1):
            await task
            if i % 200 == 0:
                print(i, 'processed, skipped', len(failures), flush=True)
    manifest = dict(queries=queries, selected=len(papers), failures=failures,
                    papers={p:r for p,r in papers.items() if 'xml' in r},
                    duration_sec=time.monotonic()-start)
    save('manifest.json', manifest)
    print(len(manifest['papers']), 'harvested in', manifest['duration_sec'], flush=True)
    return manifest


NUM = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)'
PLAIN = re.compile(rf'({NUM})\s*[%*†‡]*')
PAIR = re.compile(rf'({NUM})\s*(?:±\s*({NUM})|\(\s*({NUM})\s*\))\s*[*†‡]*')
SD = re.compile(r'\bs\.?d\.?s?\b|standard deviations?', re.I)
SEM = re.compile(r'\bs\.?e\.?m?\.?\b|standard errors?', re.I)
SIZE = re.compile(r'\bn\s*[=:]\s*(\d+)\b', re.I)
TOTAL = re.compile(r'\b(total|overall|all (?:subjects|participants|patients)|pooled(?! (?:placebo|controls?|active))|whole (?:sample|cohort))\b', re.I)
POOLED = re.compile(r'pooled (?:error|sd|se|variance|standard|mse)|\bmse\b|least[- ]squares?|ls[- ]?means?|estimated marginal|adjusted means?', re.I)


def clean(node):
    if node is None:
        return ''
    # Preserve inline typography while separating block elements.
    parts = []
    def visit(el):
        if el.tag in ('p', 'break'):
            parts.append(' ')
        if el.text:
            parts.append(el.text)
        for child in el:
            if child.tag != 'xref' and not (child.tag == 'sup' and
                    re.fullmatch(r'[a-z*†‡, ]+', ''.join(child.itertext()))):
                visit(child)
            if child.tail:
                parts.append(child.tail)
    visit(node)
    return ' '.join(''.join(parts).replace('−', '-').replace('–', '-').split())


def grid(table):
    """Expand merged headers/labels. A spanned measurement has just one origin."""
    rows, head, spans = [], 0, {}
    for tr in table.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr'):
        i, j = len(rows), 0
        line = {}
        if tr.getparent().tag == 'thead' or (i == head and tr.find('th') is not None and tr.find('td') is None):
            head += 1
        for cell in tr.xpath('./td|./th'):
            while (i, j) in spans:
                j += 1
            val = clean(cell)
            h, w = (min(200, int(a)) if a.isdecimal() else 1
                    for a in (cell.get('rowspan', '1'), cell.get('colspan', '1')))
            line[j] = val
            for y in range(i, i + max(h, 1)):
                for x in range(j, j + max(w, 1)):
                    spans[y, x] = val if i < head or x == j and (j == 0 or not (PAIR.fullmatch(val) or PLAIN.fullmatch(val))) else ''
            j += max(w, 1)
        rows.append(line)
    width = max((j + 1 for i, j in spans), default=0)
    matrix = [[line.get(j, spans.get((i, j), '')) for j in range(width)]
              for i, line in enumerate(rows)]
    if head == 0 and matrix and not any(PAIR.fullmatch(c) or PLAIN.fullmatch(c) for c in matrix[0]):
        head = 1
        if len(matrix)>1 and any(SIZE.search(c) for c in matrix[1]) and not any(PAIR.fullmatch(c) for c in matrix[1]):
            head += 1
    headers = [' '.join(dict.fromkeys(r[j] for r in matrix[:head] if r[j])) for j in range(width)]
    return headers, matrix[head:]


@dataclass
class Table:
    pid: str
    key: str
    label: str
    note: str
    headers: list[str]
    rows: list[list[str]]

    @property
    def context(self):
        return self.note + ' ' + ' '.join(self.headers)

    def axes(self):
        for i, row in enumerate(self.rows):
            yield 'row', i, row, self.headers
        for j, col in enumerate(zip(*self.rows)):
            yield 'column', j, col, [r[0] for r in self.rows]


@dataclass
class Paper:
    authors: set
    refs: str
    ids: set
    title: str
    trial: bool
    design_excluded: bool


def parse(pid, meta, counts):
    xml = gzip.decompress((OUT / 'xml' / f'{pid}.xml.gz').read_bytes())
    if hashlib.sha256(xml).hexdigest() != meta['sha256']:
        raise ValueError('cache checksum mismatch ' + pid)
    root = ET.fromstring(xml, ET.XMLParser(resolve_entities=False, no_network=True, remove_comments=True))
    for el in root.iter('*'):
        if isinstance(el.tag, str):
            el.tag = ET.QName(el).localname
    front = root.find('./front/article-meta')
    title = clean(front.find('title-group/article-title'))
    names = {clean(n).casefold() for n in front.findall('.//contrib[@contrib-type="author"]//surname')}
    ids = {clean(el).casefold() for el in front.findall('article-id')
           if el.get('pub-id-type') in ('pmid', 'doi', 'pmcid')}
    ids.update([pid.lower(), str(meta.get('pmid') or ''), str(meta.get('doi') or '').lower()])
    refs = ' '.join(' '.join(el.itertext()) for el in root.findall('.//ref')).casefold()
    abstract = title + ' ' + clean(front.find('abstract'))
    text = abstract + ' ' + clean(root.find('body'))
    trial = bool(re.search(r'\brandomi[sz](?:ed|ation)\b', abstract, re.I)
                 and re.search(r'\btrial\b|randomly (?:assigned|allocated)', abstract, re.I))
    excluded = bool(re.search(r'stratif\w*|minimi[sz]ation|match(?:ed|ing)|cluster[- ]random|cross[- ]?over|quasi[- ]random', text, re.I))
    paper = Paper(names - {''}, refs, ids - {''}, title, trial, excluded)
    tables = []
    for i, wrap in enumerate(root.iter('table-wrap'), 1):
        counts['wraps'] += 1
        note = ' '.join(clean(wrap.find(tag)) for tag in ('caption', 'table-wrap-foot'))
        for j, node in enumerate(wrap.findall('.//table'), 1):
            if next(node.iterancestors('table-wrap')) != wrap:
                continue
            headers, rows = grid(node)
            if rows and headers:
                key = f'{pid}/{wrap.get("id") or i}/{i}.{j}'
                tables.append(Table(pid, key, clean(wrap.find('label')), note, headers, rows))
    return paper, tables


def size(s):
    values = set(map(int, SIZE.findall(s)))
    return values.pop() if len(values) == 1 else None


def pair(cell, allow_parens=False):
    m = PAIR.fullmatch(cell)
    if m and (m[2] or allow_parens) and float(m[2] or m[3]) >= 0:
        return m[1], m[2] or m[3]


def radius(s):
    return Decimal(1).scaleb(Decimal(s).as_tuple().exponent) / 2


def interval(s, nonnegative=False):
    x, e = Decimal(s), radius(s)
    return (max(Decimal(0), x-e) if nonnegative else x-e), x+e


def gap(a, b):
    return max(Decimal(0), a[0]-b[1], b[0]-a[1])


def variance_proof(total, groups):
    """Lower bound subset SS plus minimum unavoidable between-group SS.
    For one subset the complement mean is forced by the grand mean.
    Cross-multiply by N-n to avoid division at the interval boundary.
    """
    N, M, S = total
    if not groups or N < 3 or not all(2 <= g[0] < N for g in groups):
        return
    if len(groups) > 1 and sum(g[0] for g in groups) != N:
        return
    factor = N-groups[0][0] if len(groups) == 1 else 1
    between = sum(n * gap(interval(m), interval(M))**2 for n,m,s in groups)
    if len(groups) == 1:
        between *= N
    proof = {}
    for sample in (1, 0):
        for sem in (False, True):
            def weight(n):
                return (n-sample) * (n if sem else 1)
            cap = factor * weight(N) * interval(S, True)[1]**2
            floor = between + factor * sum(weight(n) * interval(s, True)[0]**2 for n,m,s in groups)
            if floor <= cap:
                return
            key = ('sample' if sample else 'population') + (' SEM' if sem else ' SD')
            proof[key] = dict(required_ss_min_scaled=str(floor), available_ss_max_scaled=str(cap))
    return dict(total=total, groups=groups, scale=factor, bounds=proof)


def triangle_proof(triple):
    (a,b,c) = [interval(s, True) for s in triple]
    if gap(a,b) > c[1] or c[0] > a[1]+b[1]:
        return dict(spreads=triple, min_difference=str(gap(a,b)), max_sum=str(a[1]+b[1]),
                    change_interval=list(map(str, c)))


TIMES = [re.compile(p, re.I) for p in (r'\b(?:pre|before|baseline|initial)', r'\b(?:post|after|follow[- ]?up|final)', r'change|difference|Δ')]


def algebra(t, cells, counts, emit):
    if POOLED.search(t.context):
        return
    for axis, i, line, labels in t.axes():
        prefix = line[0] if axis == 'row' else t.headers[i]
        if re.search(r'median|iqr|percentage|%|range\b', prefix, re.I) and '±' not in ''.join(line):
            continue
        if axis == 'column' and i == 0:
            continue
        ncol = next((k for k,h in enumerate(t.headers) if h.lower() in ('n','sample size')), None)
        values = {}
        for j, label in enumerate(labels):
            xy = cells.get((i,j) if axis == 'row' else (j,i))
            if xy:
                n = size(label)
                if axis == 'column' and ncol is not None and t.rows[j][ncol].isdigit():
                    n = int(t.rows[j][ncol])
                values[j] = (n, *xy)
        if len(values) < 2:
            continue
        loc = dict(axis=axis, index=i, variable=prefix, source_line=line)
        totals = [j for j in values if TOTAL.search(labels[j]) and values[j][0]
                  and not re.search(r'\b(?:score|index|points?)\b', labels[j], re.I)]
        if len(totals) == 1:
            k = totals[0]
            total = values[k]
            rest = [j for j in values if values[j][0] and 2 <= values[j][0] < total[0]]
            tests = [[j] for j in rest]
            if len(rest) > 1 and sum(values[j][0] for j in rest) == total[0]:
                tests.append(rest)
            for js in tests:
                counts['C3_variance_tests'] += 1
                proof = variance_proof(total, [values[j] for j in js])
                if proof:
                    emit('C3_variance', t, **loc, labels=[labels[j] for j in [k]+js], **proof)
                    break
        for k in values:
            if not TIMES[2].search(labels[k]) or re.search(r'%|relative|ratio', labels[k], re.I):
                continue
            # A shared arm size can be printed in the stub or merged header.
            common = size(prefix) or size(t.note)
            n = values[k][0] or common
            if not n or n < 2:
                continue
            peers = [j for j in values if (values[j][0] or common)==n and not TIMES[2].search(labels[j])]
            pre = [j for j in peers if TIMES[0].search(labels[j])]
            post = [j for j in peers if TIMES[1].search(labels[j])]
            if len(pre) != 1:
                continue
            if not post:
                # Use a dated endpoint only if the reported change identifies it.
                a, d = interval(values[pre[0]][1]), interval(values[k][1])
                for j in peers:
                    if j==pre[0] or not re.search(r'\d+\s*(?:weeks?|months?|days?)\b',labels[j],re.I):
                        continue
                    b = interval(values[j][1])
                    if not gap((b[0]-a[1],b[1]-a[0]),d):
                        post.append(j)
            if len(post) != 1 or post==pre:
                continue
            js = pre + post + [k]
            counts['C3_triangle_tests'] += 1
            proof = triangle_proof([values[j][2] for j in js])
            if proof:
                emit('C3_triangle', t, **loc, reported_arm_n=n, labels=[labels[j] for j in js],
                     means=[values[j][1] for j in js], **proof)



def precise(s):
    return '.' in s and len(s.split('.')[1]) >= 2 or len(Decimal(s).normalize().as_tuple().digits) >= 3


def turns(v):
    return any(a < b for a,b in zip(v, v[1:])) and any(a > b for a,b in zip(v, v[1:]))


def unrelated(a, b):
    if not a.authors or not b.authors or a.authors & b.authors:
        return False
    for source, target in [(a,b),(b,a)]:
        if not source.refs or target.title.casefold().rstrip('.') in source.refs:
            return False
        if any(x in source.refs for x in target.ids):
            return False
    return True


def conversion(slope, intercept):
    scales = (10, 100, 1000, 1e6, 60, 24, 12, 7, 365, 2.54, 2.20462, 25.4,
              18.018, 38.67, 88.57, 17.104, 133.322, 7.50062, 4.184, 1.8)
    if any(math.isclose(slope, s, rel_tol=.005) for k in scales for s in (k,1/k)):
        return True
    return math.isclose(slope, 1, rel_tol=.005) and abs(abs(intercept)-273.15) < .05


class TabHash:
    def __init__(self):
        self.tuples = defaultdict(list)
        self.vectors = defaultdict(list)

    def index(self, t, cells, counts):
        for axis, i, line, labels in t.axes():
            loc = dict(table=t.key, axis=axis, index=i)
            window = []
            streams = defaultdict(list)
            for j, val in enumerate(line):
                xy = cells.get((i,j) if axis == 'row' else (j,i))
                if xy:
                    for stream, s in zip(('mean', 'spread'), xy):
                        streams[stream].append((j,s))
                elif (num := PLAIN.fullmatch(val)):
                    streams['numeric'].append((j,num[1]))
                if not xy or '±' not in val or not all(map(precise, xy)):
                    window.clear()
                    continue
                window = window[-3:] + [tuple(map(Decimal, xy))]
                if len(window) == 4 and len(set(window)) == 4 and turns([m for m,s in window]):
                    self.tuples[tuple(window)].append(dict(loc, start=j-3))
                    counts['C1_tuple_windows'] += 1
            for stream, points in streams.items():
                if len(points) < 6:
                    continue
                indices, strings = zip(*points)
                x = list(map(float, strings))
                if not turns(x) or len(set(x)) < max(6, .8*len(x)):
                    continue
                v = np.asarray(x)
                v -= v.mean()
                norm = np.linalg.norm(v)
                if not norm or np.max(np.abs(v)) > .85*norm:
                    continue
                # A few nearly constant clusters can give a spurious near-unit cosine.
                if 1 + np.count_nonzero(np.diff(np.sort(v)) > .03*np.ptp(v)) < 4 and len(x) < 16:
                    continue
                self.vectors[len(x)].append((v/norm, dict(loc, stream=stream, indices=indices, values=strings)))
                counts['C1_vectors'] += 1

    def search(self, papers, tables, counts, emit):
        def eligible(left, right):
            a,b = tables[left['table']], tables[right['table']]
            if a.pid != b.pid:
                return unrelated(papers[a.pid], papers[b.pid])
            return a.key != b.key or (left['axis'] == right['axis'] and left['index'] != right['index'])

        for seq, locs in self.tuples.items():
            for left, right in combinations(locs, 2):
                if eligible(left,right):
                    emit('C1_exact', tables[left['table']], left=left, right=right,
                         ordered_pairs=[[str(x),str(y)] for x,y in seq])
        for k, items in self.vectors.items():
            if len(items) < 2:
                continue
            X = np.stack([v for v,loc in items])
            # Squared chord distance is 2(1-cos). Search both orientations.
            tree = cKDTree(X)
            for sign in (1,-1):
                for i, neighbors in enumerate(tree.query_ball_point(sign*X, math.sqrt(.001))):
                    for j in neighbors:
                        if i >= j:
                            continue
                        left, right = items[i][1], items[j][1]
                        cosine = float(X[i] @ X[j])
                        if abs(cosine) <= .9995 or not eligible(left, right):
                            continue
                        x,y = [np.array(loc['values'], dtype=float) for loc in (left,right)]
                        slope = float(cosine*y.std()/x.std())
                        intercept = float(y.mean() - slope*x.mean())
                        if conversion(slope, intercept):
                            counts['C1_unit_exclusions'] += 1
                            continue
                        emit('C1_vector', tables[left['table']], left=left, right=right,
                             k=k, cosine=cosine, slope=slope, intercept=intercept,
                             residuals=(y - slope*x - intercept).tolist())


def psd_proof(matrix):
    R = np.array(matrix, dtype=float)
    lam, vecs = np.linalg.eigh(R)
    if lam[0] >= -.02:
        return
    epsilon = max(radius(matrix[i][j]) for i,j in combinations(range(len(R)),2))
    # Rational witness. Multiply the inequality by ||w||² before checking it.
    w = [round(float(x)*10**9) for x in vecs[:,0]]
    norm2 = sum(x*x for x in w)
    q = sum(w[i]*w[j]*Decimal(s) for i,row in enumerate(matrix) for j,s in enumerate(row))
    bound = q + epsilon * (sum(map(abs,w))**2 - norm2)
    if bound < Decimal('-.02')*norm2:
        return dict(matrix=matrix, w=w, norm_squared=norm2, quadratic=str(q),
                    epsilon=str(epsilon), upper_numerator=str(bound), upper=float(bound/norm2))


def correlations(t, counts, emit):
    if not re.search(r'correlat|pearson|spearman', t.context, re.I) or re.search(
            r'pairwise|polychoric|tetrachoric|partial correlations?|different (?:sample sizes|samples)', t.context, re.I):
        return
    missing = {'', '-', '—', '–', '−'}
    def coefficient(s):
        s = re.sub(r'^-\s+', '-', s)
        m = PLAIN.fullmatch(s)
        if m and '%' not in s and abs(float(m[1])) <= 1:
            return m[1]
    # Locate a diagonal of ones/dashes and require the entire symmetric block.
    rows = t.rows
    width = len(t.headers)
    used = set()
    for start in range(len(rows)-3):
        for offset in range(1,width-3):
            if (start,offset) in used:
                continue
            mat = []
            for i in range(min(len(rows)-start, width-offset)):
                diag = rows[start+i][offset+i]
                if diag not in missing and float(coefficient(diag) or 0) != 1:
                    break
                current = []
                for j in range(i):
                    a,b = rows[start+i][offset+j], rows[start+j][offset+i]
                    x,y = coefficient(a), coefficient(b)
                    if (not x and not y or not x and a not in missing or not y and b not in missing
                            or x and y and Decimal(x) != Decimal(y)):
                        break
                    current.append(x or y)
                if len(current) != i:
                    break
                for j,val in enumerate(current):
                    mat[j].append(val)
                mat.append(current+['1'])
            if len(mat) < 4:
                continue
            labels = [r[0] for r in rows[start:start+len(mat)]]
            if len(set(labels)) != len(labels):
                continue
            if any(h.lower() == 'n' and len({r[j] for r in rows[start:start+len(mat)]})>1
                   for j,h in enumerate(t.headers[:offset])):
                continue
            if not any(rows[start+i][offset+i] for i in range(len(mat))) and not all(
                    str(i+1) == t.headers[offset+i] or labels[i] == t.headers[offset+i]
                    for i in range(len(mat))):
                continue
            used.update((start+i,offset+i) for i in range(len(mat)))
            counts['C3_psd_tests'] += 1
            proof = psd_proof(mat)
            if proof:
                emit('C3_psd', t, row=start, column=offset, labels=labels, **proof)



def mc_tail(seed, sampler, observed, maximum, alpha, batch=1024):
    """Fixed budget with early futility only. An early exit cannot trigger a hit."""
    rng = np.random.default_rng(seed)
    draws = hits = 0
    while draws < maximum:
        k = min(batch, maximum-draws)
        hits += int(np.count_nonzero(sampler(rng,k) <= observed))
        draws += k
        if (hits+1)/(maximum+1) >= alpha:
            break
    return dict(draws=draws, extreme=hits, seed=seed, p_lower_bound=(hits+1)/(maximum+1),
                p=(hits+1)/(draws+1) if draws == maximum else None)


def sd_test(t, cells, counts, emit):
    if POOLED.search(t.context) or not (SD.search(t.context) or SEM.search(t.context)):
        return
    groups = defaultdict(list)
    common = size(t.note)
    for (i,j),(mu,s) in cells.items():
        if not float(mu) or float(s) <= 0 or TOTAL.search(t.headers[j]):
            continue
        local = t.headers[j] + ' ' + t.rows[i][0]
        n = size(local) if SIZE.search(local) else common
        if n and 3 <= n <= 12:
            groups[n].append([i,j,mu,s])
    for n, points in groups.items():
        m = len(points)
        if m < 10:
            continue
        counts['C2_series'] += 1
        means, spreads = np.array([p[2:] for p in points], dtype=float).T
        observed = dict(log_sd=float(np.var(np.log(spreads), ddof=1)),
                        log_cv=float(np.var(np.log(spreads/abs(means)), ddof=1)))
        # Constant n makes SEM -> SD a common shift in log space. Simulate
        # the log-scale noise under normal and light-tailed uniform parents.
        def gaussian(rng, k):
            return np.var(.5*np.log(rng.chisquare(n-1, size=(k,m))), axis=1, ddof=1)

        def uniform(rng, k):
            sample = rng.uniform(-1,1,(k,m,n))
            return np.var(.5*np.log(sample.var(axis=2, ddof=1)), axis=1, ddof=1)

        for metric, value in observed.items():
            counts['C2_tests'] += 1
            results = {}
            for name, sampler, seed in [('uniform',uniform,100+n), ('chi',gaussian,200+n)]:
                results[name] = mc_tail(seed, sampler, value, 1000000, 1e-5,
                                        min(1024,max(1,500000//(m*n))))
            if all(r['p_lower_bound'] < 1e-5 for r in results.values()):
                emit('C2_'+metric, t, n=n, m=m, cells=points, observed=observed,
                     p=max(r['p'] for r in results.values()), simulations=results,
                     normal_log_sd_variance=float(special.polygamma(1,(n-1)/2)/4),
                     assumption='Independent conditions, common scale or CV, fixed means for CV')


def plausible(label, values, ns):
    """Conservative screening ranges, with additional checks for familiar units."""
    ranges = [(r'\bage\b.*(?:years?|yrs?)', .5, 35),
              (r'height.*\bcm\b', 1, 35), (r'weight.*\bkg\b', 1, 65),
              (r'\bbmi\b|body mass index', .5, 18),
              (r'systolic|diastolic|\b[sd]bp\b', 2, 50),
              (r'heart rate|pulse rate', 2, 45)]
    if re.search(r'median|\biqr\b|range\b|percentage|n\s*\(%|p[- ]?value|ratio of', label, re.I):
        return False
    for s, n in zip(values, ns):
        mean, sd = map(float,s)
        if not mean or not .015 <= sd/abs(mean) <= 1.5 or sd <= float(radius(s[1])):
            return False
        for pattern, lo, hi in ranges:
            if re.search(pattern, label, re.I):
                if not lo <= sd <= hi or (sd < 2*lo and lo <= sd*math.sqrt(n) <= hi):
                    return False
    return True


def stouffer(means, spreads, ns):
    """One-way pooled F reduces to a squared pooled t statistic for two arms."""
    N = ns.sum()
    center = (means*ns).sum(axis=-1,keepdims=True)/N
    between = ((means-center)**2*ns).sum(axis=-1)/(len(ns)-1)
    within = ((ns-1)*spreads**2).sum(axis=-1)/(N-len(ns))
    p = special.fdtrc(len(ns)-1, N-len(ns), between/np.maximum(within,1e-100))
    return -special.ndtri(np.clip(p,1e-14,1-1e-14)).sum(axis=-1)/math.sqrt(means.shape[-2])


def baseline(t, paper, cells, counts, emit):
    if not (paper.trial and not paper.design_excluded and
            re.fullmatch(r'(?:table\s*)?0*1[.:]?', t.label, re.I)
            and re.search(r'baseline|characteristics|demographic', t.note, re.I)):
        return
    counts['C4_trial_tables'] += 1
    context = t.context+' '+' '.join(r[0] for r in t.rows)
    if not SD.search(context) or SEM.search(context) or POOLED.search(context):
        return
    arms = {j:size(h) for j,h in enumerate(t.headers)
            if not TOTAL.search(h) and (size(h) or 0) >= 3}
    if len(arms)<2:
        return
    ns = np.array(list(arms.values()))
    data = []
    for i,row in enumerate(t.rows):
        values = [cells.get((i,j)) for j in arms]
        if all(values) and plausible(row[0], values, ns):
            data.append((i, row[0], values))
    m = len(data)
    if m < 6:
        return
    counts['C4_tests'] += 1
    pairs = [d[2] for d in data]
    means, sds = np.moveaxis(np.array(pairs,dtype=float),2,0)
    steps = np.array([[float(2*radius(x)) for x,s in line] for line in pairs])
    sd_steps = np.array([[float(2*radius(s)) for x,s in line] for line in pairs])
    sigma = np.sqrt(((ns-1)*sds**2).sum(axis=1, keepdims=True)/(ns.sum()-len(ns)))
    mu = (means*ns).sum(axis=1,keepdims=True)/ns.sum()
    z = float(stouffer(means,sds,ns))
    # Calibrate discreteness (including tied means) by rounding simulated
    # independent normal-group summaries back to the actual reporting grid.
    def null(rng,k):
        shape = (k,m,len(ns))
        x = mu + rng.normal(size=shape)*sigma/np.sqrt(ns)
        s = sigma*np.sqrt(rng.chisquare(ns-1,size=shape)/(ns-1))
        return stouffer(np.rint(x/steps)*steps, np.rint(s/sd_steps)*sd_steps, ns)
    # Two-sided empirical tails need not be symmetric after rounding.
    results = [mc_tail(450, lambda rng,k: sign*null(rng,k), sign*z, 4000000, 5e-7)
               for sign in (1,-1)]
    if min(r['p_lower_bound'] for r in results) < 5e-7:
        emit('C4_baseline', t, p=2*min(r['p'] for r in results if r['p'] is not None),
             z=z, simulations=results, arms=arms, covariates=data,
             assumption='Independent covariates, equal variance normal arms, rounded means and SDs')



def measurements(t):
    cells = {}
    for i, row in enumerate(t.rows):
        for j,cell in enumerate(row):
            if '±' not in cell and '(' not in cell:
                continue
            local = t.headers[j]+' '+row[0]
            parens = bool((SD.search(local) or SEM.search(local) or SD.search(t.note) or SEM.search(t.note))
                          and not re.search(r'\biqr\b|median|\bn\s*\(\s*%', local, re.I))
            xy = pair(cell,parens)
            if not xy:
                continue
            if '±' not in cell and '.' not in xy[0] and not (SD.search(local) or SEM.search(local)):
                continue
            cells[i,j] = xy
    return cells


def scan(manifest):
    start = time.monotonic()
    papers, tables, candidates = {}, {}, []
    counts = Counter(dict.fromkeys(('C1_tuple_windows', 'C1_vectors', 'C2_series', 'C2_tests',
                                   'C3_triangle_tests', 'C3_psd_tests', 'C3_variance_tests', 'C4_tests'), 0))
    index = TabHash()

    def emit(detector,t,**evidence):
        evidence.update(table=t.key, caption=t.note, headers=t.headers, label=t.label)
        candidates.append(dict(detector=detector, pid=t.pid, evidence=evidence))

    for pid,meta in manifest['papers'].items():
        paper, parsed = parse(pid,meta,counts)
        papers[pid] = paper
        if parsed:
            counts['papers_with_tables'] += 1
        for t in parsed:
            tables[t.key] = t
            cells = measurements(t)
            counts['measurements'] += len(cells)
            index.index(t,cells,counts)
            algebra(t,cells,counts,emit)
            correlations(t,counts,emit)
            sd_test(t,cells,counts,emit)
            baseline(t,paper,cells,counts,emit)
    index.search(papers,tables,counts,emit)
    for hit in candidates:
        evidence = hit['evidence']
        if 'right' in evidence:
            scope = 'within' if tables[evidence['right']['table']].pid == hit['pid'] else 'cross'
            counts[hit['detector']+'_'+scope] += 1
        for side in ['left','right']:
            if side in evidence:
                loc = evidence[side]
                table = tables[loc['table']]
                loc.update(headers=table.headers, note=table.note, label=table.label,
                           row_labels=[r[0] for r in table.rows])
        hit['id'] = hashlib.sha256(json.dumps(hit, sort_keys=True).encode()).hexdigest()[:16]
    save('candidates.json', candidates)
    duration = time.monotonic()-start
    report = dict(papers_scanned=len(papers), items_scanned=len(tables), raw_hits=len(candidates),
                  duration_sec=manifest['duration_sec']+duration,
                  metrics=dict(counts=counts, topics=Counter(m['topic'] for m in manifest['papers'].values()),
                               selected=manifest['selected'], skipped=len(manifest['failures']),
                               raw=Counter(hit['detector'] for hit in candidates),
                               harvest_sec=manifest['duration_sec'], scan_sec=duration))
    save('report.json',report)
    print(json.dumps(report,indent=2))
    return report,candidates



def queue(pids):
    from tools import ingest
    old_dir = ingest.DATA_DIR
    ingest.DATA_DIR = OUT / 'papers'
    try:
        for pid in pids:
            record = ingest.fetch_pmc_paper(pid)
            if not record['xml_path'] or record['status'] != 'queued':
                raise RuntimeError(f'Incomplete ingestion for {pid}')
            print('Queued', pid, record['xml_path'], flush=True)
    finally:
        ingest.DATA_DIR = old_dir



DETECTORS = ('C1_exact','C1_vector','C2_log_sd','C2_log_cv','C3_variance',
             'C3_psd','C3_triangle','C4_baseline')


def reviewed(manifest, candidates, decisions):
    """One result per reviewed finding, merging overlapping windows/related series."""
    lookup = {h['id']:h for h in candidates}
    seen = set()
    for decision in decisions:
        hits = [lookup[key] for key in decision['ids']]
        pid, detector = hits[0]['pid'], hits[0]['detector']
        assert all(h['pid']==pid and h['detector']==detector for h in hits)
        if seen.intersection(decision['ids']):
            raise ValueError('Duplicate candidate in review')
        seen.update(decision['ids'])
        meta = manifest['papers'][pid]
        _, tables = parse(pid,meta,Counter())
        by_key = {t.key:t for t in tables}
        proofs = []
        for h in hits:
            e = h['evidence'].copy()
            if detector == 'C1_vector':
                offsets = {Decimal(y)-Decimal(x) for x,y in zip(e['left']['values'],e['right']['values'])}
                if len(offsets)==1:
                    e['exact_offset_right_minus_left'] = str(offsets.pop())
            if detector.startswith('C1'):
                for side in ('left','right'):
                    loc = e[side]
                    if loc['table'] in by_key:
                        t = by_key[loc['table']]
                        loc['source_line'] = (t.rows[loc['index']] if loc['axis']=='row'
                                              else [r[loc['index']] for r in t.rows])
            if detector=='C3_variance':
                e['identity'] = ('SS(total) >= sum[SS(g) + n_g * (mean(g)-mean(total))^2]. '
                                 'For one subset replace n_g with n_g*N/(N-n_g). '
                                 'SS=(n-ddof)*spread^2 times n for SEM, 1 for SD. '
                                 'Both sides are multiplied by scale.')
                if 'alternative_N' in decision:
                    e['sensitivity'] = {}
                    for N in decision['alternative_N']:
                        proof = variance_proof((N,*e['total'][1:]),e['groups'])
                        if not proof:
                            raise ValueError('Alternate sample size invalidates proof')
                        e['sensitivity'][N] = proof
            if detector=='C3_triangle':
                e['identity'] = 'For matched observations, |s1-s2| <= SD(change) <= s1+s2.'
            if detector=='C3_psd':
                e['identity'] = ('v=w/||w||. For any common-sample correlation matrix within '
                                 'epsilon off diagonal, v^T R_true v <= '
                                 '(w^T R_reported w + epsilon*(||w||_1^2-||w||_2^2))/||w||_2^2.')
            proofs.append(e)
        evidence = dict(source=meta['xml'], sha256=meta['sha256'], review=decision,
                        coordinates='zero-based after header extraction and span expansion',
                        rounding='nearest, half of last displayed unit in either direction',
                        proofs=proofs)
        yield dict(scanner_name=NAME, detector_type=detector, paper_id=pid, doi=meta.get('doi'),
                   title=meta.get('title'), journal=meta.get('journalTitle'),
                   year=int(meta['firstPublicationDate'][:4]), summary=decision['summary'],
                   score=decision['score'], p_value=proofs[0].get('p'), evidence=evidence)


def read(name):
    return json.loads((OUT / name).read_text())


def log():
    from tools import db
    report, candidates = read('report.json'), read('candidates.json')
    manifest, review = read('manifest.json'), read('review.json')
    if review['candidate_sha256'] != hashlib.sha256((OUT / 'candidates.json').read_bytes()).hexdigest():
        raise ValueError('Candidate set changed since review')
    if (OUT / 'receipt.json').exists():
        raise ValueError('Already logged. Check receipt.json before repeating.')
    verified = list(reviewed(manifest,candidates,review['findings']))
    metrics = report['metrics']
    metrics['verified'] = {key:sum(h['detector_type']==key for h in verified) for key in DETECTORS}
    metrics['raw'] = {key:metrics['raw'].get(key,0) for key in DETECTORS}
    metrics['papers_flagged'] = len({h['paper_id'] for h in verified})
    metrics['runtime_basis'] = 'Network harvest plus final detector pass. Excludes development, review and ingestion.'
    metrics['review'] = review['policy']
    report['high_precision_hits'] = len(verified)
    save('verified.json', verified)
    db.init_db()
    run_id = db.log_sweep_run(scanner_name=NAME, corpus_description=(
        'Europe PMC OA empirical 2018–2026 first-publication window, five topic searches '
        'requiring mean and SD in tables. Latest PMC OA S3 JATS. Items are parsed table grids.'), **report)
    receipt = dict(sweep_id=run_id, **report, hits=[])
    save('receipt.json',receipt)
    for h in verified:
        row = db.add_scanner_hit(sweep_id=run_id, **h)
        receipt['hits'].append(dict(id=row, paper=h['paper_id'], detector=h['detector_type'], summary=h['summary']))
        save('receipt.json',receipt)
    print(json.dumps(receipt, indent=2))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--cached',action='store_true',help='Scan saved manifest and checksum-verified XML')
    mode.add_argument('--log',action='store_true',help='Log the last scan using review.json with candidate SHA256, policy and findings')
    mode.add_argument('--queue',nargs='+',help='Ingest selected paper IDs from the last logged sweep')
    args = cli.parse_args()
    if args.log:
        log()
    elif args.queue:
        ids = {h['paper'] for h in read('receipt.json')['hits']}
        if not set(args.queue) <= ids or len(args.queue)>3:
            cli.error('Select up to three reviewed papers')
        queue(args.queue)
    else:
        manifest = read('manifest.json') if args.cached else asyncio.run(harvest())
        if not manifest['papers']:
            raise RuntimeError('No PMC XML harvested. See manifest.json failures.')
        scan(manifest)


if __name__ == '__main__':
    main()

