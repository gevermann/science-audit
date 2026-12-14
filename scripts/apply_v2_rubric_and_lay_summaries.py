"""Apply the case-by-case v2 decisions for the audited v1 cohort."""

import re
from pathlib import Path

from audit_db import CONFIRMED, connect

# These are reviewed decisions about individual comparisons, never keyword
# promotions. A critical rating applies to the identified outcome or evidence.
ORIGINAL = {51, 52, 53, 168, 189, 190}
CORE_DATA = {
    93,
    94,
    161,
    162,
    163,
    165,
    173,
    187,
    188,
    192,
    291,
    478,
    511,
    583,
    587,
    659,
    809,
    810,
    946,
    1043,
    1109,
    1112,
    1281,
    1390,
    1393,
    1467,
    1568,
    1575,
    1629,
    2063,
    2082,
    2198,
    2199,
    2212,
    2233,
    2306,
}
# Partial overlaps, background channels, loading controls and ambiguous
# representative panels remain High unless the reviewed match contradicts
# the displayed core comparison itself.
CORE_IMAGES = {
    570,
    571,
    572,
    574,
    575,
    576,
    580,
    624,
    626,
    629,
    655,
    664,
    667,
    669,
    738,
    740,
    741,
    762,
    763,
    792,
    793,
    795,
    817,
    855,
    856,
    858,
    908,
    909,
    910,
    911,
    912,
    916,
    917,
    976,
    978,
    981,
    987,
    989,
    990,
    1068,
    1145,
    1151,
    1154,
    1195,
    1196,
    1197,
    1198,
    1199,
    1200,
    1207,
    1208,
    1212,
    1214,
    1286,
    1287,
    1289,
    1290,
    1291,
    1292,
    1298,
    1371,
    1372,
    1373,
    1379,
    1433,
    1438,
    1545,
    1617,
    1622,
    1695,
    1698,
    1700,
    1741,
    1846,
    1849,
    2018,
    2019,
    2020,
    2355,
    2417,
    2419,
    2420,
    2518,
    2583,
    2584,
    2585,
    2587,
    2692,
    2943,
    2945,
    2946,
    2993,
    2995,
    3026,
    3027,
    3028,
    3030,
    3041,
    3076,
    3138,
    3139,
    3140,
    3177,
}
OUTCOMES = {95, 362, 414, 688, 778, 787, 804, 900, 1133, 1257, 1300, 1305, 1360, 1441, 1442, 2792}
TARGETS = {2947, 3042, 3043}

EXPLANATIONS = {}
for line in Path(__file__).with_name("reviewed_explanations.psv").read_text().splitlines():
    key, title, detail = line.split("|")
    EXPLANATIONS[int(key)] = title, detail

VISUAL = {
    int(key): detail
    for key, detail in (
        line.split("|", 1)
        for line in Path(__file__).with_name("visual_explanations.psv").read_text().splitlines()
    )
}

LEGACY = {
    271: "gastric cancer and drug resistance",
    355: "stomach cancer and drug resistance",
    356: "stomach cancer treatment",
    357: "stomach cancer and drug resistance",
    406: "liver cancer",
    411: "liver cancer",
    412: "liver cancer spread",
    444: "stomach cancer and radiation",
    448: "stomach cancer and drug resistance",
    544: "liver cancer",
    625: "liver cancer",
    628: "cancer behind the nose",
    630: "liver cancer",
    698: "stomach cancer",
    765: "oral cancer",
    857: "cancer behind the nose",
    862: "stomach cancer",
    922: "stomach cancer",
    980: "stomach cancer",
    991: "stomach cancer spread",
}


def describe_image(i, title, kind):
    if i in (3027, 3030):
        return (
            "Patient tissue and a mouse tumor share image detail",
            "The same microscopic structures appear in a patient tissue image and an image labeled as a tumor grown in a mouse.",
        )
    if i == 2791:
        return (
            "Two figures repeat the same layout under different descriptions",
            "Figures 6 and 7 show the same sequence of six panels. Figure 6 does not show the comparison described in its caption.",
        )
    if kind == "cross_paper_image_reuse":
        label = "Two papers share image detail under different labels"
        what = "Matching regions appear in two publications that describe different samples, experiments or treatments."
    elif i in {
        655,
        976,
        978,
        981,
        1145,
        1545,
        1624,
        1698,
        2018,
        2019,
        2020,
        2417,
        2419,
        2420,
        2515,
        2518,
        3140,
        3177,
    }:
        label = "Matching dot patterns appear in different cell tests"
        what = "Each dot represents a cell measurement. Groups of dots line up in plots labeled as different experimental conditions."
    elif i in {1208, 1286, 1287, 1543, 1846, 1849, 2112, 2692, 2787, 3139}:
        label = "Lab test strips share the same band patterns"
        what = "The dark bands used to compare samples line up under different labels. Fine details match as well as the general band shapes."
    elif i in {2943, 2946, 3138, 3175, 1289, 1290, 1291, 1292}:
        label = "Cell colonies line up in separately labeled images"
        what = (
            "The positions of clusters of growing cells match in areas presented as separate test results."
        )
    elif i in {2945, 2993}:
        label = "Specimen photos match across experimental groups"
        what = "The outlines and surface details of specimens line up in photographs assigned to different groups."
    elif i in {2583, 2584, 2585, 2586, 2587, 2588, 2589, 2693, 2698, 2847}:
        label = "Matching cell patterns appear under different labels"
        what = "Looking at the staining patterns separately reveals matching details in images assigned to different experimental conditions."
    elif re.search("invasion|migration|transwell|wound", title, re.IGNORECASE):
        label = "Cell movement images share matching regions"
        what = "Pictures used to compare how cells move show the same arrangement of cells in areas labeled as different tests or groups."
    else:
        label = "Matching image regions appear under different labels"
        what = "Fine details in two or more published panels line up even though their labels describe different samples or conditions."
    figure = re.search(r"\bFig(?:ure)?\.?\s*(S?\d+[a-z]?)\b", title, re.IGNORECASE)
    if figure:
        label += f" in Figure {figure[1]}"
    return label, what


def explain(row):
    i, kind = row["id"], row["issue_type"]
    if kind == "legacy_cell_line":
        subject = LEGACY[i]
        return (
            "high",
            "methodological_concern",
            "A cell model has a disputed identity",
            f"The study of {subject} used a cell line with a documented identity warning.",
            "Reference collections flag a mismatch between the usual label for the cells and their recorded origin. The exact stock used here was not independently identified.",
            "The experiment may describe a different cell type. This limits how confidently its results apply to the intended tissue. The warning alone does not show how the cells were handled.",
        )
    critical = (
        kind == "cross_paper_image_reuse" or i in ORIGINAL | CORE_IMAGES | CORE_DATA | OUTCOMES | TARGETS
    )
    visual = kind in ("cross_paper_image_reuse", "unexplained_image_duplication")
    if visual:
        title, what = describe_image(i, row["title"], kind)
        summary = VISUAL[i]
        why = (
            "The matched region cannot independently document both labeled results. The original images are needed to check the assignments. The match alone does not settle the overall effect."
            if critical
            else "The illustrated comparison needs a check against the original images. The overlap alone cannot establish a change in the measured result or the overall conclusion."
        )
    else:
        title, what = EXPLANATIONS[i]
        summary = what
        if kind == "wrong_target_reagent":
            what = (
                "The review compared the genetic material described in the methods with a reference catalog. "
                + what
            )
            why = (
                "The printed method cannot support the central claim about the named gene as written."
                if critical
                else "The named measurement is difficult to reproduce. Other evidence may still support the main conclusion."
            ) + " Laboratory records would be needed to establish what was actually used."
        elif kind == "retracted_source_dependency":
            what = (
                "A retraction means a publisher has withdrawn a report from the scientific record. " + what
            )
            why = {
                897: "The result depends partly on withdrawn evidence. The recalculation does not establish a benefit or harm.",
                900: "The bone-density estimate loses all of its supporting reports. The separate evidence on fractures needs its own assessment.",
                907: "The recommendations need a fresh review. These citations alone do not establish that the ratings would change.",
                1133: "The comparison against other active treatments no longer meets the original statistical cutoff. This does not establish that the treatment has no effect.",
            }[i]
        elif i in (51, 52, 53):
            what = "Starting the same computer calculation with a fixed number recreates the reported sequence. The match extends across the full series."
            why = "The series cannot serve as independent evidence of the reported measurements without an explanation of its origin and the original records."
        elif kind == "vector_or_data_duplication":
            what = "The review compared the numbers or plotted shapes under each label. " + what
            why = (
                "The repeated material cannot independently support both reported results. Original files could show whether the issue arose during analysis or preparation of the figure."
                if critical
                else "The repeated pattern makes the independence of these observations uncertain. Its effect on the main conclusion has not been established."
            )
        elif kind == "impossible_statistics":
            what = (
                "The review checked whether the published numbers could all be true under the stated assumptions. "
                + what
            )
            why = (
                "The reported result cannot stand as presented. The original measurements are needed to determine the correct result."
                if critical
                else "At least one figure or assumption needs clarification. The available numbers do not establish a different overall conclusion."
            )
        else:
            what = "The review compared the reported claim with the supporting records. " + what
            why = (
                "The evidence changes or fails to establish this specific result. Other parts of the study require separate assessment."
                if critical
                else "A calculation or reporting issue could affect this result. A change to the overall conclusion has not been established."
            )
    return (
        "critical" if critical else "high",
        "changes_or_invalidates_outcome"
        if critical
        else "undermines_key_figure"
        if visual or kind == "vector_or_data_duplication"
        else "methodological_concern",
        title,
        summary,
        what,
        why,
    )


def apply(pg):
    rows = pg.execute(
        f"""SELECT id,issue_type,title FROM findings WHERE {CONFIRMED} ORDER BY id"""
    ).fetchall()
    changes = [(*explain(row), row["id"]) for row in rows]
    with pg.cursor() as cur:
        cur.executemany(
            """UPDATE findings SET effective_severity=%s,conclusion_impact=%s,
            lay_title=%s,lay_summary=%s,lay_what_happened=%s,lay_why_it_matters=%s,
            updated_at=now() WHERE id=%s""",
            changes,
        )
    print("Scored", len(changes), "confirmed findings")


if __name__ == "__main__":
    with connect() as pg:
        apply(pg)
