"""Collect and verify impact evidence for the first 145 papers, then explicitly apply.

Snapshot reviewed on 2026-12-14. Run slice, pubmed, collect, sources, reports,
programs, grade, then apply and verify. Recheck curated summaries, counts and
references before using a fresh snapshot. Cache lives outside the repository.
"""

import json
import re
import sys
import threading
import time
from concurrent import futures
from pathlib import Path

import psycopg
import requests
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
D = (
    Path.home()
    / ".t3/scratch/2026-12-13-i-m-seeing-more-and-eab710a8/data_tmp/impact_b1"
)
D.mkdir(parents=True, exist_ok=True)
SQL = """SELECT p.pmcid,p.doi,p.title,p.journal_canonical,p.venue_tier,p.field_canonical,p.year,p.citations,
 COUNT(f.id) FILTER (WHERE f.effective_verdict='confirmed' AND f.effective_severity='critical') AS crit_cnt,
 COUNT(f.id) FILTER (WHERE f.effective_verdict='confirmed' AND f.effective_severity='high') AS high_cnt,
 p.impact_graded_at::text AS prior
 FROM papers p JOIN findings f ON f.paper_id=p.pmcid
 WHERE f.effective_verdict='confirmed' AND f.effective_severity IN ('critical','high')
 GROUP BY p.pmcid ORDER BY p.citations DESC,p.pmcid ASC LIMIT 145 OFFSET 0"""


def db():
    url = next(
        l.split("=", 1)[1].strip().strip("\"'")
        for l in (ROOT / ".env.local").read_text().splitlines()
        if l.startswith("DATABASE_URL=")
    )
    try:
        return psycopg.connect(url, row_factory=dict_row, connect_timeout=15)
    except (psycopg.Error, ValueError) as e:
        raise RuntimeError(type(e).__name__) from None


def save(key, data):
    path = D / (key + ".json")
    path.with_suffix(".tmp").write_text(json.dumps(data, ensure_ascii=False))
    path.with_suffix(".tmp").replace(path)


def read(key):
    return json.loads((D / (key + ".json")).read_text())


if __name__ == "__main__" and sys.argv[1] == "slice":
    with db() as c:
        papers = c.execute(SQL).fetchall()
    assert len({p["pmcid"] for p in papers}) == 145
    save("slice", papers)
    print(sum(p["prior"] is not None for p in papers))
    for i, p in enumerate(papers, 1):
        print(
            i, p["pmcid"], p["citations"], p["venue_tier"], p["doi"], p["title"][:120]
        )
    sys.exit()
papers = read("slice")
E = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
CT = "https://clinicaltrials.gov/api/v2/studies"
WK = "https://en.wikipedia.org/w/api.php"
locks = {}
last = {}


def get(url, params=None, delay=0.4, attempts=4):
    host = url.split("/")[2]
    for n in range(attempts):
        with locks.setdefault(host, threading.Lock()):
            time.sleep(max(0, last.get(host, 0) + delay - time.monotonic()))
            last[host] = time.monotonic()
        try:
            r = requests.get(
                url,
                params=params,
                headers={
                    "User-Agent": "ScienceAudit/1.0 (citation research; https://github.com/marcus)"
                },
                timeout=35,
            )
            if r.status_code == 200:
                data = r.json()
                if not data.get("error"):
                    return data
            if r.status_code == 404:
                return {"missing": True}
            print(host, r.status_code, r.text[:120], flush=True)
            if r.status_code == 400:
                break
        except requests.RequestException as e:
            print(host, type(e).__name__, flush=True)
        time.sleep(2 ** (n + 1))
    raise RuntimeError(host)


def batch(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def elink(ids, src, link):
    data = get(
        E + "elink.fcgi",
        {"dbfrom": src, "db": "pubmed", "linkname": link, "id": ids, "retmode": "json"},
    )
    result = {
        s["ids"][0]: [
            v
            for x in s.get("linksetdbs", [])
            if x["linkname"] == link
            for v in x["links"]
        ]
        for s in data["linksets"]
    }
    assert set(result) == set(ids)
    return result


def resolve():
    pm = {}
    for ids in batch([p["pmcid"][3:] for p in papers], 45):
        for i, v in elink(ids, "pmc", "pmc_pubmed").items():
            if len(v) == 1:
                pm["PMC" + i] = v[0]
    for p in papers:
        if p["pmcid"] not in pm:
            ids = get(
                E + "esearch.fcgi",
                {"db": "pubmed", "term": p["doi"] + "[doi]", "retmode": "json"},
            )["esearchresult"]["idlist"]
            if len(ids) == 1:
                pm[p["pmcid"]] = ids[0]
    save("pm", pm)
    print("resolved", len(pm), flush=True)


def pubmed():
    pm = read("pm")
    links = {}
    for ids in batch(list(pm.values()), 18):
        links.update(elink(ids, "pubmed", "pubmed_pubmed_citedin"))
    save("links", links)
    citing = sorted({x for l in links.values() for x in l})
    print("unique citing papers", len(citing), flush=True)
    for i, ids in enumerate(batch(citing, 190)):
        k = "sum" + str(i)
        if (D / (k + ".json")).exists() and set(read(k)) == set(ids):
            continue
        r = get(
            E + "esummary.fcgi",
            {"db": "pubmed", "id": ",".join(ids), "retmode": "json", "retmax": 200},
        )["result"]
        save(
            k,
            {
                x: {
                    a: r[x].get(a)
                    for a in ("title", "pubtype", "pubdate", "epubdate", "source")
                }
                for x in ids
            },
        )
        if i % 10 == 0:
            print("summary", i, flush=True)


if __name__ == "__main__" and sys.argv[1] == "pubmed":
    resolve()
    pubmed()


def trials(term):
    params = {
        "query.term": term,
        "pageSize": 100,
        "fields": "NCTId,BriefTitle,ReferencesModule,DesignModule,OverallStatus,LeadSponsor,InterventionName,Condition,StartDate",
    }
    studies = []
    while True:
        data = get(CT, params)
        studies.extend(s["protocolSection"] for s in data["studies"])
        if "nextPageToken" not in data:
            return studies
        params["pageToken"] = data["nextPageToken"]


def cross(p, pm):
    m = get("https://api.crossref.org/works/" + p["doi"], delay=0.6)
    if m.get("missing"):
        return m
    return {
        k: v
        for k, v in m["message"].items()
        if k
        in (
            "DOI",
            "title",
            "is-referenced-by-count",
            "funder",
            "clinical-trial-number",
            "indexed",
        )
    }


def registry(p, pm):
    return trials(f'AREA[ReferencePMID]{pm} OR "{p["doi"]}"')


def wiki(p, pm):
    words = [p["doi"], pm]
    hits = []
    for w in words:
        params = {
            "action": "query",
            "list": "search",
            "srsearch": f'insource:"{w}"',
            "srlimit": 50,
            "format": "json",
            "srnamespace": 0,
        }
        for x in get(WK, params, delay=0.95)["query"]["search"]:
            hits.append(dict(x, term=w))
    return hits


def collect(fn):
    pm = read("pm")

    def worker(p):
        k = fn.__name__ + p["pmcid"]
        if (D / (k + ".json")).exists():
            return
        try:
            save(k, fn(p, pm[p["pmcid"]]))
        except (KeyError, RuntimeError, ValueError) as e:
            print("failed", k, type(e).__name__, flush=True)

    with futures.ThreadPoolExecutor(1 if fn == cross else 3) as pool:
        list(pool.map(worker, papers))


if __name__ == "__main__" and sys.argv[1] == "collect":
    with futures.ThreadPoolExecutor(3) as pool:
        list(pool.map(collect, [registry, cross, wiki]))


def sources():
    ids = read("pm")
    for group in batch(list(ids.values()), 20):
        q = "SRC:MED AND (" + " OR ".join("EXT_ID:" + v for v in group) + ")"
        data = get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            {"query": q, "resultType": "core", "format": "json", "pageSize": 25},
        )
        for x in data["resultList"]["result"]:
            save(
                "source" + x["id"],
                {
                    k: x[k]
                    for k in (
                        "pmcid",
                        "pmid",
                        "doi",
                        "title",
                        "abstractText",
                        "pubTypeList",
                        "grantsList",
                        "authorString",
                    )
                    if k in x
                },
            )


if __name__ == "__main__" and sys.argv[1] == "sources":
    sources()


def classify(links, articles):
    cats = {
        k: []
        for k in [
            "guidelines",
            "consensus_statements",
            "clinical_trials",
            "systematic_reviews_or_meta_analyses",
            "meta_analyses",
            "reviews",
            "2024",
            "2025",
            "2026_ytd",
        ]
    }
    for x in links:
        s = articles[x]
        types = set(s["pubtype"])
        if types & {
            "Practice Guideline",
            "Guideline",
            "Consensus Development Conference",
            "Consensus Development Conference, NIH",
        }:
            cats["guidelines"].append(x)
        if "Consensus Statement" in types:
            cats["consensus_statements"].append(x)
        if types & {
            "Randomized Controlled Trial",
            "Clinical Trial",
            "Controlled Clinical Trial",
            "Pragmatic Clinical Trial",
        } or any(t.startswith("Clinical Trial, Phase") for t in types):
            cats["clinical_trials"].append(x)
        if types & {"Meta-Analysis", "Network Meta-Analysis"}:
            cats["meta_analyses"].append(x)
        if types & {"Meta-Analysis", "Network Meta-Analysis", "Systematic Review"}:
            cats["systematic_reviews_or_meta_analyses"].append(x)
        if "Review" in types:
            cats["reviews"].append(x)
        year = s["pubdate"][:4]
        if year in ["2024", "2025", "2026"]:
            cats[year + ("_ytd" if year == "2026" else "")].append(x)
    return cats


pm = read("pm")


def load_articles():
    return {k: v for f in D.glob("sum[0-9]*.json") for k, v in read(f.stem).items()}


if __name__ == "__main__" and sys.argv[1] == "stats":
    a = load_articles()
    for i, p in enumerate(papers, 1):
        l = read("links")[pm[p["pmcid"]]]
        cats = classify(l, a)
        if i <= 25 or any(list(cats.values())[:4]):
            print(i, *[len(v) for v in list(cats.values())[:6]], p["title"][:36])
        for x in cats["guidelines"] + cats["consensus_statements"]:
            print(" ", x, a[x]["title"][:100])


def trial_reports():
    a = load_articles()
    ids = sorted(
        {v for l in read("links").values() for v in classify(l, a)["clinical_trials"]}
    )
    for group in batch(ids, 15):
        term = " OR ".join("AREA[ReferencePMID]" + v for v in group)
        for s in trials(term):
            for ref in s.get("referencesModule", {}).get("references", []):
                if ref.get("pmid") in group and ref.get("type") in (
                    "RESULT",
                    "DERIVED",
                ):
                    save(
                        "report"
                        + ref["pmid"]
                        + "_"
                        + s["identificationModule"]["nctId"],
                        s,
                    )


if __name__ == "__main__" and sys.argv[1] == "reports":
    trial_reports()

# Manually reviewed links. Each cited identifier must also occur in NCBI's cited-in set.
# PMCID suffix | clinical industry public | citing PMIDs | summary
NOTES = """6954236|0 0 0|36252815 42514306|Research on muscle responses to leucine and on sarcopenia in older adults cites this PHD1 study. Crossref counts 2,293 citations, but PubMed links only 24 citing articles, so the academic score is particularly source-sensitive.
7904034|7 0 0|35286874 34919204|Four systematic reviews cite this COVID-19 CT algorithm, including reviews of automated diagnosis and model supervision. Those citations document evaluation in the imaging literature, not hospital deployment.
3968141|9 9 5|28110412 29858368|The PrevAKI randomized trial and an international cardiac surgery consensus cite this study of urinary TIMP-2 and IGFBP7. FDA authorized NephroCheck, which measures the same biomarker pair, and Baylor completed a 300-person study of the test.
3920940|0 0 0|40725100|A review of how tumors resist radiation cites this prostate cancer study in its discussion of the PI3K/AKT/mTOR pathway. PubMed links 77 citing reviews.
6318225|10 8 7|33554050 39903326 35970751 33021870 32613281|NICE identified Myeloma XI as the main clinical evidence for lenalidomide maintenance after transplant, and EHA–ESMO guidelines cite the trial. The University of Leeds sponsored it with funding that included Celgene, Amgen and Merck.
6441201|2 0 0|33108710|A gastric cancer meta-analysis cites the circRNA AKT3 study when examining circular RNAs as prognostic markers. That review addresses prognosis, a different question from reversing cisplatin resistance.
6721253|1 0 0|38958077|A systematic review of human extracellular vesicle trials cites this experimental drug-delivery study. The reference alone does not show that patients received this doxorubicin and microRNA combination.
2914702|2 0 5|23554909 27465286|A gastric cancer study of miR-1228 and a thyroid cancer biomarker review cite this work. English Wikipedia also references it in the article on miR-221.
7264390|7 0 0|40802831 42923364|Five trial reports and 12 systematic reviews or meta-analyses cite the student exercise study. One trial examined an online mindfulness and stretching program for health sciences students.
7611962|0 0 4|38891940|Medical Xpress covered the mouse experiments on how astrocytes contribute to long-term memory. A later systematic review of human postmortem glial markers also cites the study.
5699172|0 0 0|41053822|A later paper on MALAT1 in tumor progression, immune evasion and treatment resistance cites this gastric cancer study. PubMed links 92 citing reviews.
8186082|0 0 0|42788341 36688016|Reviews on cell death in gastric cancer and ferroptosis in colorectal cancer cite this study of cisplatin resistance. The documented use is in research on cell death pathways.
9374753|0 0 0|40521206 43048331|Researchers reviewing antioxidant nanozymes for spinal cord injury cite this brain trauma work. The citation shows interest across injury models without establishing human use.
4669740|2 0 5|28594897|A meta-analysis of CCAT1 expression and cancer prognosis cites the gallbladder cancer study. English Wikipedia also references it in the article on colon cancer associated transcript 1.
5270306|0 0 0|42780382|A later study of resveratrol and doxorubicin resistance in liver cancer cites these gastric cancer experiments. PubMed links 57 citing reviews.
6169013|2 0 0|37165504 36499102|A diagnostic meta-analysis of blood microRNAs and a review of melanoma immunotherapy cite the exosomal miR-155 study. Neither citation establishes a clinical assay for this particular mechanism.
7710650|0 0 0|43005457|Researchers examining lipid metabolism and treatment resistance in pancreatic cancer cite this work on ferroptosis. PubMed links 64 citing reviews.
5527481|3 0 0|31187026 31106993|Four meta-analyses cite this study, including one assessing circular RNAs as liver cancer biomarkers and another examining diagnostic performance across cancers.
10638392|0 0 0|42846332 42075921|Reviews of single-atom nanozymes in medicine and in molecular detection cite the iron nanozyme study. PubMed links 47 citing articles.
7163453|2 0 0|42807632|A systematic review of hypoxia-related RNA markers for lung cancer prognosis cites this work on AC020978. The review connects the experimental pathway to research on prognosis.
4152397|4 2 0|40172889 38852114|Seven clinical trial reports cite these shorter impulsivity and self-control scales. They include a physical activity trial and an analysis of adherence to HIV prevention medication.
4672921|9 10 4|39888601|FDA cleared the four-transcript SeptiCyte LAB assay described here. Immunexpress completed the 379-person VENUS study and stopped a separate 66-person ward study for recruitment reasons.
5504657|2 0 0|33413466|A meta-analysis of microRNAs linked to metastasis and prognosis in prostate cancer cites this study of miR-210-3p.
6765052|0 0 0|42342952 41255464|Reviews of treatments targeting the tumor microenvironment and of nanomaterials for oral cancer cite this light-responsive capsule design.
4322803|0 0 0|42469819 41827901|A breast cancer review of Notch receptors and a systematic review of drugs targeting Notch signaling cite this study of cancer cell invasion.
8253860|5 5 0|35676062 39721752 42957672|Nine clinical trial reports cite this study of tumor-infiltrating T cells. Two examine the diversity of T cells in blood as a possible biomarker.
7428590|9 4 0|42265997 33318125|The 2026 AHA/ACC/ADA/ASN guideline on cardiovascular-kidney-metabolic syndrome cites this diabetes study. An AstraZeneca-sponsored phase 4 report on dapagliflozin also cites it.
7162891|6 4 0|33929660|A review of ways to prolong ketamine response cites this study. A registered phase 2 study of esketamine with sirolimus lists it as background and had yet to start recruitment.
4526658|9 0 0|32559294 31864769 30911339|American Society of Hematology guidance on sickle cell pain cites this back-pain review. A chiropractic decision aid and a consensus statement on persistent pain after back surgery also cite it.
5424105|1 1 0|-|A completed study of fibroblast activation in uterine fibroids lists this FAP paper as background. The registry entry documents a citation across diseases.
8006115|7 0 0|37789651 39339646|A review of omega-3 supplementation in hospitalized COVID-19 patients cites this trial, as do three clinical trial reports.
6522595|0 0 0|33634751|The fourth edition of the laboratory guidelines for measuring autophagy cites this study. The guidelines address research methods.
9845315|4 5 0|41880595 41686836|Phase 2 reports on olaparib with pembrolizumab in endometrial cancer and niraparib in pancreatic cancer cite these PARP inhibitor screens.
4915678|4 0 0|36077520 41767157|Reviews of tear biomarkers for neurodegenerative disease cite this study of changes in tear composition in Alzheimer’s disease.
6839096|9 3 0|35224713 34066769 37294342 37681577|A Canadian national guideline on treatment before breast cancer surgery and an international breast cancer consensus cite this review of platinum chemotherapy. A trial report on pembrolizumab and doxorubicin also cites it.
7003780|7 4 0|38983779|A systematic review of breath testing for colorectal cancer cites this study. A University of Latvia screening study also lists the paper in its registry references.
3507842|9 0 0|41097686 39729709 30024558|Spanish soft tissue sarcoma guidelines and a Children’s Oncology Group consensus on bone tumor biopsy cite this comparison of core needle and open biopsy.
4369363|3 4 0|33547073 41507561|A clinical study of ultrasound to open the blood-brain barrier in people with brain tumors cites these experiments. A systematic review of focused ultrasound in glioblastoma also cites them.
5405470|0 0 5|33514011|English Wikipedia cites the paper in its HOXA11-AS1 article, and later work on HOXA11-AS and HOXB13 references it.
4832867|9 8 0|38627031 28426123 29972759|British Society of Gastroenterology guidance on liver cancer cites this cell study of sorafenib resistance. Exelixis-sponsored phase 2 and 3 cabozantinib reports cite it as well.
7407427|10 4 0|42371750 38476061 39926399 36949116|American Thoracic Society and Korean critical care guidelines cite this post-extubation COPD trial. Two completed hospital studies of high-flow nasal oxygen list it as background.
3517576|6 0 0|34220945|Six systematic reviews or meta-analyses cite the study, including a comparison of microRNAs with conventional cardiac biomarkers.
1326228|6 0 0|35963826 34286831|A clinical trial report on digital chest radiography and a review of automated tuberculosis triage cite this cost-effectiveness analysis.
4056889|4 0 0|37700297|A systematic review of strategies to prevent acute kidney injury after cardiac surgery cites this patient outcomes study.
5282868|7 5 0|29141603|The DETECT protocol cites this UroMark paper. University College London completed two registered studies of the bladder cancer test with 3,700 and 1,643 participants.
7735421|2 2 0|-|A recruiting colorectal cancer liquid biopsy study lists the circRNA paper as background. The citation does not establish performance as a screening test.
3580738|7 5 0|38321472|A randomized trial report on suPAR-guided antibiotic treatment cites this sepsis risk study. A phase 2/3 registry entry also lists the paper as background.
4527012|7 2 0|38377570 41707176|Eleven systematic reviews or meta-analyses cite this diabetes monitoring trial. A later trial report on treatment delays in telehealth programs cites it as well.
5749553|9 0 0|30498820 30312372 42382940|International sarcopenia practice guidelines and the revised European consensus cite this comparison of five screening methods.
7396941|6 0 0|35171096|Seven systematic reviews or meta-analyses cite this study of immune markers in fatal COVID-19, including a review of outcomes in people with cancer.
10086027|3 8 3|-|Sana linked these mouse experiments to its hypoimmune CD19 CAR T-cell program. Researchers subsequently reported human data from the phase 1 ARDENT and GLEAM studies of SC291.
9987133|5 2 0|42337783 42528843|A review of music therapy for young people and a separate review of music and adolescent anxiety cite this ADHD study.
2447554|8 0 0|27403094 22323076|Human albumin guidance and a European intensive care consensus on colloid fluids cite this review of small-volume resuscitation.
3526756|7 3 0|41209744|Eight clinical trial reports cite the knee replacement pain guidelines. A registered comparison of nerve blocks for postoperative pain also cites them.
3804627|7 0 5|31012933 41595857|A randomized trial of an intimate partner violence intervention and a review of home visits cite this study. English Wikipedia references it in the Nurse-Family Partnership article.
8650300|7 0 0|41976993 43043190|PubMed identifies 13 citing meta-analyses. Another review cites the study when assessing colchicine after acute coronary syndromes.
6919451|8 0 0|34187049 32628427|Latin American and Taiwanese cardiology consensus documents cite this meta-analysis of SGLT2 inhibitors and cardiovascular outcomes.
3991516|6 7 0|28877748 32609011|Industry-sponsored trial reports on recombinant ACE2 and angiotensin II cite this sepsis study. A recruiting study of renin during angiotensin II treatment also lists it in the registry."""

# Shorter descriptions of individually checked citing papers in the rest of this slice.
FOLLOWUP = """8208843 4 36786976 machine learning for chronic kidney disease
5313646 0 37444617 how cancer-associated macrophages change their behavior
4611729 2 26238992 the role of SPRY4-IT1 in gastric cancer
7106599 0 36776333 the signals that change how tumor-associated macrophages behave
5173146 3 35183058 HULC as a potential predictor of cancer prognosis
5767073 0 38933333 how long noncoding RNAs affect autophagy in cancer
8041556 4 35265301 breast cancer detection from thermal images
3721216 0 26870182 how gallic acid triggers cancer cell death
7295046 0 39588377 trends in cancer metabolism research
7655953 0 37221157 combining gas therapy and light-based immunotherapy
6113209 0 38345033 regulation of COL10A1 in kidney fibrosis
5807756 0 34853725 cisplatin resistance in glioblastoma
6416269 0 40127100 how amyloid oligomers disrupt signaling at synapses
8967875 0 39792832 ways to improve light-based treatments
7069944 0 36241695 gene expression in liver cell models
6307767 0 37435155 how MEG3 influences macrophages and tumor progression
8346078 0 38994955 mechanisms of action of selenium nanoparticles
6683584 0 34278466 chemokine signaling and paclitaxel resistance
7160214 5 38609843 radiomics for staging liver fibrosis
8425448 2 39513861 glioblastoma biology
3978564 0 34182538 GPR30 signaling and tamoxifen resistance
5543473 0 33099569 the prognostic value of integrins in head and neck cancer
6136913 0 35458619 polymer-based delivery to tumors
4029244 0 31285694 how DKK1 influences breast cancer cell migration
6950814 0 35629325 nanoparticles that deliver drugs to mitochondria
6952438 0 40119993 genetic and environmental influences on blood cell development
6117920 1 40643151 low platelet counts in myelofibrosis
5078006 0 34960948 polymer nanoparticles in drug development
4841441 0 41599643 resveratrol and the spread of breast cancer
7026152 0 42928161 changes in the substantia nigra and white matter
5626923 0 33968763 long noncoding RNA in oral cancer
5067669 0 42106779 nanoparticle delivery of apigenin for lung cancer
7498596 0 42991593 combined effects of temozolomide and cannabidiol
8052337 0 39901237 protein modification and lung injury after blood flow returns
6838424 0 36708020 the role of DICER1-AS1 in colorectal cancer
7381747 0 40919132 hepatitis B mutations and liver cancer
5036843 0 35094634 regulation of PFKFB3 under high blood sugar conditions
3665590 3 25169763 lower expression of LOC285194
4732840 2 39718723 GAS5 and microRNA signaling in cancer
5325366 1 30439997 serum sphingolipid levels
6377662 0 35080085 how a long noncoding RNA affects endometrial cancer cell death
5340802 0 36176765 gastric cancer stem cells and drug resistance
5716366 2 32368615 microRNAs and prostate cancer spread to bone
4638023 3 39185489 long noncoding RNAs as markers of colorectal cancer
4690290 4 41987280 measuring the complexity of EEG signals
4884997 0 27166267 the role of miR-134 in lung cancer
5522040 0 41667799 PLOD2 and colorectal cancer cell migration
6489624 0 36827121 experimental approaches to overcoming chemotherapy resistance
3916343 0 30636489 how hybrid cells with tumor-forming potential arise
5520212 0 33179096 how TTN-AS1 regulates cell proliferation and invasion
5334619 0 36555740 fucoxanthin and cancer cell death
6409413 0 32368615 microRNAs and the spread of prostate cancer to bone
6667499 0 33193573 the role of CCAT1 in cell migration
9585024 0 42069668 light-activated therapy using polymer materials
6399355 0 32005973 AIM2 signaling in lung cancer
5075192 5 36918967 predictive models for patients receiving extracorporeal membrane oxygenation
4745744 0 39103713 the role of microRNAs in liver cancer
6706417 2 42625285 the prognostic value of NLRP3 in solid tumors
2821360 0 37605113 GRP78 in cancer and other diseases
8035766 0 41584349 how USP10 affects mutant KRAS
8976557 5 42496900 machine learning versus conventional grading for prognosis
9076827 0 42798757 lipid metabolism in breast cancer
5294247 0 33268767 interactions between HOXA-AS2 and EZH2
6660674 0 34122628 how SNHG8 regulates autophagy
11958652 0 43026930 changes in microglia and macrophages
4864275 0 31118685 fatty acid synthase and the spread of colorectal cancer
6175200 0 33546692 autophagy and acute kidney injury
6434195 0 39872366 cellular changes underlying breast cancer spread
7408873 4 36720727 machine learning for dementia prediction
6712726 0 40635786 bladder cancer stem cells
10761715 0 42699361 long-lasting antimicrobial coatings
2895614 4 38807156 genetic variation in CXCL8
5342009 0 30483757 lymphatic spread of gastric cancer
6558915 0 33179096 how TTN-AS1 influences cell proliferation and invasion
8035446 2 39099451 GSDMD and inflammatory cell death in Alzheimer’s disease
5498914 4 34917624 methods for analyzing fetal heart rate
6362005 0 39937032 DNA methylation and liver regeneration
4928661 0 32581590 how long noncoding RNAs regulate Wnt signaling
5327640 0 41637060 experimental gene therapy for triple-negative breast cancer
5924760 1 34008756 the prognostic value of an eight-gene immune signature
5978807 0 38782859 YAP inhibition and treatment resistance in HER2-positive gastric cancer
4512093 5 31660528 predictors of hospital readmission within 30 days
6743355 0 35122587 how adenosine receptors affect radiation resistance in gastric cancer
5397800 3 38414082 metabolic differences in acute respiratory distress syndrome
7547657 0 37443100 RNA modifications in gastric cancer
8006284 0 37564203 YTHDF1 in fulminant hepatitis
3354728 5 34341833 zoledronic acid and bone health in older adults with cognitive impairment"""

# Only selected registry records with a verified match beyond a direct reference.
PROGRAMS = {
    "3968141": (
        "aki",
        {
            "NCT01573962": "NephroCheck validation study predating publication",
            "NCT04434209": "NephroCheck-guided management",
        },
    ),
    "4672921": (
        "sepsis",
        {
            "NCT02704871": "SeptiCyte LAB ward study",
            "NCT02127502": "VENUS SeptiCyte study",
        },
    ),
    "6318225": (
        "myeloma",
        {"NCT01554852": "Myeloma XI parent trial, enrollment covers all stages"},
    ),
    "5282868": (
        "uro",
        {"NCT02781428": "UroMark DETECT II", "NCT02676180": "UroMark DETECT I"},
    ),
    "7162891": ("ket", {"NCT02487485": "ketamine plus sirolimus in depression"}),
    "10086027": (
        "car",
        {
            "NCT05878184": "SC291 ARDENT, program link",
            "NCT06294236": "SC291 GLEAM, program link",
        },
    ),
}
REPORTS = {
    "8253860": ["35676062_NCT03370276", "39721752_NCT03391869"],
    "6318225": ["33021870_NCT02312258", "32613281_NCT02181413"],
    "7428590": ["33318125_NCT03152084"],
    "4832867": ["28426123_NCT00940225", "29972759_NCT01908426"],
    "3991516": ["28877748_NCT01597635", "32609011_NCT02338843"],
}
EXTERNAL = {
    "3968141": {
        "FDA NephroCheck biomarker pair, De Novo DEN130031": "https://www.accessdata.fda.gov/cdrh_docs/reviews/DEN130031.pdf",
        "University of Münster coverage": "https://www.medizin.uni-muenster.de/fakultaet/news/nierenversagen-frueh-erkennen-neues-verfahren-zur-erkennung-von-schaeden-nach-herz-operationen.html",
        "GenomeWeb coverage": "https://www.genomeweb.com/proteomics/muenster-study-indicates-astutes-nephrocheck-can-help-predict-aki-cardiac-surger",
    },
    "6318225": {
        "NICE TA680 section 3.3": "https://www.nice.org.uk/guidance/ta680/chapter/3-Committee-discussion",
        "Trial funding declaration": "https://pubmed.ncbi.nlm.nih.gov/30559051/",
        "Myeloma UK patient coverage": "https://www.myeloma.org.uk/news/lenalidomide-maintenance-increases-remission-time-in-newly-diagnosed-myeloma-patients/",
        "Healio coverage": "https://www.healio.com/news/hematology-oncology/20190206/lenalidomide-maintenance-improves-pfs-not-os-in-newly-diagnosed-multiple-myeloma",
    },
    "7611962": {
        "Medical Xpress feature": "https://medicalxpress.com/news/2020-09-highlights-role-astrocytes-formation-remote.html"
    },
    "4672921": {
        "FDA SeptiCyte LAB K163260": "https://www.accessdata.fda.gov/cdrh_docs/reviews/K163260.pdf",
        "Research news release": "https://www.eurekalert.org/news-releases/731158",
    },
    "10086027": {
        "Sana company announcement linking preclinical work and SC291": "https://ir.sana.com/news-releases/news-release-details/sana-biotechnology-announces-preclinical-data-published-nature/",
        "Human program report PMID 40812299": "https://pubmed.ncbi.nlm.nih.gov/40812299/",
    },
    "5282868": {
        "UCL DETECT study descriptions": "https://www.ucl.ac.uk/medical-sciences/divisions/surgery/research/surgical-interventional-group/clinical-trials"
    },
}


def programs():
    for key, query in {
        "myeloma": '"Myeloma XI"',
        "uro": '"UroMark"',
        "sepsis": '"SeptiCyte"',
        "aki": '"NephroCheck"',
        "ket": '"rapamycin" AND "ketamine" AND "depression"',
        "car": '"SC291"',
    }.items():
        save("key" + key, trials(query))
    for nct in [
        "NCT03601923",
        "NCT02648477",
        "NCT02704871",
        "NCT03152084",
        "NCT04434209",
    ]:
        save("detail" + nct, get(CT + "/" + nct)["protocolSection"])
    r = requests.post(
        "https://api.reporter.nih.gov/v2/projects/search",
        json={
            "criteria": {"project_nums": ["R01MH112668", "R01CA223255", "K23MH101498"]},
            "limit": 100,
        },
        timeout=30,
    )
    r.raise_for_status()
    save(
        "nih",
        [
            {
                k: s.get(k)
                for k in (
                    "project_num",
                    "project_title",
                    "project_detail_url",
                    "fiscal_year",
                )
            }
            for s in r.json()["results"]
        ],
    )


if __name__ == "__main__" and sys.argv[1] == "programs":
    programs()


def registry_record(s, relationship):
    design = s["designModule"]
    return {
        **s["identificationModule"],
        "relationship": relationship,
        "phase": design.get("phases", []),
        "study_type": design.get("studyType"),
        "enrollment": design.get("enrollmentInfo"),
        "sponsor": s["sponsorCollaboratorsModule"]["leadSponsor"],
        "status": s["statusModule"]["overallStatus"],
        "start": s["statusModule"].get("startDateStruct", {}).get("date"),
    }


def study_evidence(p, pmid, citing):
    code = p["pmcid"][3:]
    studies = []
    for s in read("registry" + p["pmcid"]):
        matches = [
            r
            for r in s.get("referencesModule", {}).get("references", [])
            if r.get("pmid") == pmid
            or p["doi"].lower() in r.get("citation", "").lower()
        ]
        assert matches
        studies.append(
            registry_record(
                s,
                "registry reference to PMID "
                + pmid
                + " ("
                + matches[0].get("type", "unspecified")
                + ")",
            )
        )
    if code in PROGRAMS:
        cache, matches = PROGRAMS[code]
        records = {s["identificationModule"]["nctId"]: s for s in read("key" + cache)}
        for nct, note in matches.items():
            studies.append(registry_record(records[nct], note))
    for key in REPORTS.get(code, []):
        s = read("report" + key)
        x, nct = key.split("_")
        assert x in citing and s["identificationModule"]["nctId"] == nct
        assert any(r.get("pmid") == x for r in s["referencesModule"]["references"])
        studies.append(
            registry_record(s, "trial publication PMID " + x + " cites source paper")
        )
    for x, nct in {
        "9845315": [("41686836", "NCT03601923")],
        "6839096": [("37294342", "NCT02648477")],
    }.get(code, []):
        assert x in citing
        studies.append(
            registry_record(
                read("detail" + nct),
                "citing publication PMID " + x + " identifies this trial in PubMed",
            )
        )
    for study in studies:
        nct = study["nctId"]
        if nct in ("NCT02704871", "NCT03152084", "NCT04434209"):
            study["reason_stopped"] = read("detail" + nct)["statusModule"]["whyStopped"]
    return studies


def wikipedia(p, pmid):
    from urllib.parse import quote

    pages = {}
    for x in read("wiki" + p["pmcid"]):
        snippet = re.sub("<[^>]+>", "", x["snippet"]).lower()
        if p["doi"].lower() in snippet or re.search(
            r"pmid\s*[=|:]\s*" + pmid + r"\b", snippet
        ):
            pages[x["title"]] = {
                "title": x["title"],
                "url": "https://en.wikipedia.org/wiki/"
                + quote(x["title"].replace(" ", "_")),
                "pageid": x["pageid"],
                "timestamp": x["timestamp"],
            }
    return list(pages.values())


def composite(c, i, a, u):
    peak = max(c, i, a, u)
    score = round(0.65 * (3 * c + 3 * i + 2.5 * a + 1.5 * u) + 0.35 * (peak * 10.0), 1)
    grade = (
        "S"
        if score >= 75 or max(c, i) >= 9
        else "A"
        if score >= 58 or peak >= 7
        else "B"
        if score >= 40
        else "C"
        if score >= 22
        else "D"
    )
    return score, grade


def grade_all():
    articles = load_articles()
    links = read("links")
    notes = {}
    for line in NOTES.splitlines():
        code, scores, refs, summary = line.split("|")
        notes[code] = (
            list(map(int, scores.split())),
            refs.split() if refs != "-" else [],
            summary,
        )
    for line in FOLLOWUP.splitlines():
        code, c, x, topic = line.split(" ", 3)
        types = articles[x]["pubtype"]
        who = (
            "A meta-analysis"
            if "Meta-Analysis" in types
            else "A systematic review"
            if "Systematic Review" in types
            else "A review"
            if "Review" in types
            else "A study"
        )
        if "Randomized Controlled Trial" in types:
            who = "A randomized trial report"
        notes[code] = ([int(c), 0, 0], [x], f"{who} on {topic} cites this paper.")
    assert len(notes) == len(papers) == 145
    rows = []
    for p in papers:
        key = p["pmcid"]
        code = key[3:]
        pmid = pm[key]
        l = links[pmid]
        cats = classify(l, articles)
        assert len(l) == len(set(l)) and l and all(articles[x]["pubtype"] for x in l)
        source = read("source" + pmid)
        cr = read("cross" + key)
        assert (
            source["pmcid"] == key
            and source["doi"].lower() == p["doi"].lower() == cr["DOI"].lower()
        )
        (c, i, u), refs, summary = notes[code]
        assert set(refs) <= set(l) and all(
            "Retracted Publication" not in articles[x]["pubtype"] for x in refs
        )
        if any(line.startswith(code + " ") for line in FOLLOWUP.splitlines()):
            n = len(cats["systematic_reviews_or_meta_analyses"])
            t = len(cats["clinical_trials"])
            if n >= 2:
                summary += (
                    f" PubMed links {n} citing systematic reviews or meta-analyses."
                )
            elif t >= 2:
                summary += f" PubMed links {t} citing clinical trial reports."
            else:
                summary += f" PubMed links {len(l)} citing articles, including {len(cats['2025'])} published in 2025."
        studies = study_evidence(p, pmid, l)
        wiki_pages = wikipedia(p, pmid)
        external = EXTERNAL.get(code, {})
        assert bool(u) == bool(
            wiki_pages
            or code in {"3968141", "6318225", "7611962", "4672921", "10086027"}
        ), key
        assert not c or refs or studies or external
        assert not i or studies or cats["clinical_trials"] or code == "10086027"
        cites = p["citations"]
        base = sum(
            cites >= threshold
            for threshold in (1, 5, 15, 35, 60, 100, 150, 250, 500, 1000)
        )
        boost = (
            p["venue_tier"] == "flagship"
            or len(set(cats["meta_analyses"] + cats["guidelines"])) >= 10
        )
        a = min(10, base + int(boost))
        score, grade = composite(c, i, a, u)
        highlights = set(
            refs
            + cats["guidelines"]
            + cats["consensus_statements"]
            + cats["clinical_trials"]
            + cats["systematic_reviews_or_meta_analyses"]
        )
        ev = {
            "as_of": "2026-12-14",
            "pmid": pmid,
            "doi": p["doi"],
            "pmcid": key,
            "academic": {
                "citations": cites,
                "venue_tier": p["venue_tier"],
                "citation_band": base,
                "boost": boost,
            },
            "crossref": cr,
            "pubmed": {
                "method": "NCBI pubmed_pubmed_citedin and ESummary publication types. Annual counts use publication year, not the date a citation entered PubMed.",
                "total": len(l),
                "counts": {k: len(v) for k, v in cats.items()},
                "pmids_by_category": cats,
                "citing_pmids": l,
                "selected_citing_pmids": refs,
                "details": {x: articles[x] for x in sorted(highlights)},
            },
            "clinicaltrials_gov": studies,
            "wikipedia": wiki_pages,
            "sources": external,
            "scope": "Registry references, study programs and trial publications are distinguished by relationship. A citation alone does not establish endorsement, adoption or commercial use. Zero means no qualifying evidence identified.",
        }
        if code in ("7162891", "7655953"):
            serials = ["MH112668", "MH101498"] if code == "7162891" else ["CA223255"]
            ev["nih_reporter_source_grants"] = [
                s for s in read("nih") if any(t in s["project_num"] for t in serials)
            ]
        if code == "6954236":
            assert len(l) == 24 and cr["is-referenced-by-count"] == 2293
        rows.append(
            {
                "pmcid": key,
                "impact_clinical": c,
                "impact_industry": i,
                "impact_academic": a,
                "impact_public": u,
                "impact_score": score,
                "impact_grade": grade,
                "impact_summary": summary,
                "impact_evidence": ev,
            }
        )
    return rows


def apply(rows):
    assert not any(p["prior"] for p in papers)
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL lock_timeout = '8s'")
        assert conn.execute(SQL).fetchall() == papers, "Live slice changed"
        sql = """UPDATE papers SET impact_clinical=%(impact_clinical)s,impact_industry=%(impact_industry)s,
               impact_academic=%(impact_academic)s,impact_public=%(impact_public)s,impact_score=%(impact_score)s,
               impact_grade=%(impact_grade)s,impact_summary=%(impact_summary)s,impact_evidence=%(impact_evidence)s,
               impact_graded_at=NOW() WHERE pmcid=%(pmcid)s AND impact_graded_at IS NULL"""
        with conn.cursor() as cur:
            cur.executemany(
                sql,
                [dict(r, impact_evidence=Jsonb(r["impact_evidence"])) for r in rows],
            )
            if cur.rowcount != 145:
                raise RuntimeError("Unexpected number of updates")
        verify(conn, rows)


def verify(conn, rows):
    fields = ",".join(rows[0])
    result = conn.execute(
        "SELECT "
        + fields
        + " FROM papers WHERE pmcid=ANY(%s) AND impact_graded_at IS NOT NULL ORDER BY citations DESC,pmcid",
        ([r["pmcid"] for r in rows],),
    ).fetchall()
    if result != rows:
        raise RuntimeError("Readback mismatch")
    print("verified", len(result), "rows")


if __name__ == "__main__" and sys.argv[1] in ("grade", "apply", "verify"):
    from collections import Counter

    if not __debug__:
        raise RuntimeError("Validation requires assertions")
    rows = grade_all()
    save("grades", rows)
    print(Counter(r["impact_grade"] for r in rows))
    for r in sorted(rows, key=lambda r: -r["impact_score"])[:15]:
        print(*list(r.values())[:7], r["impact_summary"][:80])
    if sys.argv[1] == "apply":
        apply(rows)
    if sys.argv[1] in ("apply", "verify"):
        with db() as conn:
            verify(conn, rows)
