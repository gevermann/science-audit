"""Comprehensive unit tests for Pillar 3: batch_v11/code_* forensics & sandboxed re-execution."""

from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from batch_scanner.detectors.repo_code_audit import (
    PoliteRepoFetcher,
    audit_repository,
    detect_hardcoded_override_or_p_hacking,
    detect_notebook_output_contradicts_paper,
    detect_sandbox_repro_mismatch,
    detect_train_test_leakage,
    extract_code_repo_links,
    extract_paper_metrics,
    is_safe_for_sandbox,
    run_in_sandbox,
)

REPO_META = {
    "repo_url": "https://github.com/example/study-code",
    "repo_provider": "github",
    "repo_id": "example/study-code",
    "commit_sha": "a" * 40,
}


def _make_ipynb(cells: list[tuple[str, list[dict]]]) -> str:
    nb_cells = []
    for src, outputs in cells:
        nb_cells.append(
            {
                "cell_type": "code",
                "execution_count": 1,
                "metadata": {},
                "source": [line + "\n" for line in src.splitlines()],
                "outputs": outputs,
            }
        )
    return json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": nb_cells})


# ---------------------------------------------------------------------------
# 1. Repository Discovery & Polite Fetcher Tests
# ---------------------------------------------------------------------------


def test_extract_code_repo_links_prioritizes_availability_and_skips_refs():
    jats = """
    <article xmlns:xlink="http://www.w3.org/1999/xlink">
      <body>
        <sec id="methods">
          <title>Methods</title>
          <p>We trained classifiers using <ext-link xlink:href="https://github.com/scikit-learn/scikit-learn">scikit-learn</ext-link>
             and helper scripts from https://github.com/lab-x/aux-helper.</p>
        </sec>
        <sec sec-type="data-availability">
          <title>Data and Code Availability</title>
          <p>Analysis scripts are deposited at
             <ext-link xlink:href="https://github.com/author-lab/clinical-ml.git">GitHub</ext-link>,
             archived at 10.5281/zenodo.7654321, OSF https://osf.io/ab12c/,
             and Dryad https://doi.org/10.5061/dryad.9zw3r22fg.</p>
        </sec>
      </body>
      <back>
        <ref-list>
          <ref id="R1">
            <mixed-citation>Prior work code: https://github.com/cited-author/unrelated-repo</mixed-citation>
          </ref>
        </ref-list>
      </back>
    </article>
    """
    links = extract_code_repo_links(jats)
    ids = [(l["provider"], l["repo_id"]) for l in links]

    # Third-party sklearn and ref-list cited repo must be excluded
    assert ("github", "scikit-learn/scikit-learn") not in ids
    assert ("github", "cited-author/unrelated-repo") not in ids

    # Availability-section links come first
    assert ("github", "author-lab/clinical-ml") in ids
    assert ("zenodo", "7654321") in ids
    assert ("osf", "ab12c") in ids
    assert ("dryad", "10.5061/dryad.9zw3r22fg") in ids
    assert links[0]["repo_id"] == "author-lab/clinical-ml"
    assert links[0]["in_availability_section"] is True


def test_polite_fetcher_extracts_safely_and_blocks_zip_slip(tmp_path: Path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("repo-main/train.py", "print('hello')\n")
        zf.writestr("repo-main/data.csv", "a,b\n1,2\n")
        zf.writestr("repo-main/../../evil.py", "print('pwn')\n")
        zf.writestr("repo-main/model.bin", b"\x00" * 1024)

    fetcher = PoliteRepoFetcher(cache_dir=tmp_path / "cache", min_interval=0.0)
    dest = tmp_path / "dest"
    dest.mkdir()
    files, used = fetcher._extract_archive_bytes(
        buf.getvalue(), "repo.zip", dest, strip_top_dir=True, budget_remaining=1024 * 1024
    )
    assert set(files) == {"train.py", "data.csv"}
    assert used > 0
    assert not (tmp_path / "evil.py").exists()
    assert not (dest / "model.bin").exists()


def test_polite_fetcher_uses_cache_on_second_call(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    mock_session = MagicMock()
    fetcher = PoliteRepoFetcher(cache_dir=cache_dir, min_interval=0.0, session=mock_session)

    # Pre-seed manifest cache
    repo_dir = cache_dir / "PMC123456" / "github__owner_repo"
    repo_dir.mkdir(parents=True)
    (repo_dir / "analysis.py").write_text("x = 1\n", encoding="utf-8")
    (repo_dir / ".v11_manifest.json").write_text(
        json.dumps(
            {
                "provider": "github",
                "repo_id": "owner/repo",
                "repo_url": "https://github.com/owner/repo",
                "commit_sha": "b" * 40,
                "files": ["analysis.py"],
                "total_bytes": 6,
                "status": "ok",
            }
        ),
        encoding="utf-8",
    )

    res = fetcher.fetch_repo(
        "PMC123456",
        {"provider": "github", "repo_id": "owner/repo", "url": "https://github.com/owner/repo", "ref": None},
    )
    assert res.from_cache is True
    assert res.files == ["analysis.py"]
    mock_session.get.assert_not_called()


# ---------------------------------------------------------------------------
# 2. Detector 1: batch_v11/code_train_test_leakage
# ---------------------------------------------------------------------------


def test_leakage_pre_split_standard_scaler_and_smote(tmp_path: Path):
    code = """
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split, cross_val_score
from sklearn.ensemble import RandomForestClassifier
from imblearn.over_sampling import SMOTE

df = pd.read_csv("cohort.csv")
X = df.drop(columns=["outcome"])
y = df["outcome"]

scaler = StandardScaler()
X_scaled = scaler.fit_transform(X)
X_train, X_test, y_train, y_test = train_test_split(X_scaled, y, test_size=0.2)

smote = SMOTE(random_state=42)
X_res, y_res = smote.fit_resample(X, y)
scores = cross_val_score(RandomForestClassifier(), X_res, y_res, cv=5)
"""
    (tmp_path / "leaky.py").write_text(code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["leaky.py"], REPO_META)
    assert len(hits) == 2
    assert all(h["scanner_name"] == "batch_v11/code_train_test_leakage" for h in hits)
    transformers = {h["leakage_transformer"] for h in hits}
    assert transformers == {"StandardScaler", "SMOTE"}


def test_leakage_fit_transform_on_test_set_and_model_fit_on_test(tmp_path: Path):
    code = """
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split
from sklearn.linear_model import LogisticRegression

X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2)
scaler = StandardScaler()
X_train = scaler.fit_transform(X_train)
X_test = scaler.fit_transform(X_test)  # BUG: fit_transform on X_test!

clf = LogisticRegression()
clf.fit(X_test, y_test)  # BUG: fitting model on test set!
"""
    (tmp_path / "test_fit.py").write_text(code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["test_fit.py"], REPO_META)
    subtypes = [h["leakage_subtype"] for h in hits]
    assert subtypes.count("fit_on_test_set") == 2


def test_leakage_full_dataset_selectkbest_and_gridsearch_before_split(tmp_path: Path):
    code = """
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.model_selection import StratifiedKFold, GridSearchCV, train_test_split
from sklearn.svm import SVC

selector = SelectKBest(f_classif, k=20)
X_sel = selector.fit_transform(X, y)
skf = StratifiedKFold(n_splits=5)
for tr, te in skf.split(X_sel, y):
    pass

gs = GridSearchCV(SVC(), {"C": [0.1, 1, 10]}, cv=5)
gs.fit(X_full, y_full)
X_tr, X_te, y_tr, y_te = train_test_split(X_full, y_full, test_size=0.2)
"""
    (tmp_path / "fs_leak.py").write_text(code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["fs_leak.py"], REPO_META)
    assert len(hits) == 2
    subtypes = {h["leakage_subtype"] for h in hits}
    assert "pre_split_fit_transform" in subtypes
    assert "full_dataset_tuning_before_split" in subtypes


def test_leakage_target_column_included_in_features(tmp_path: Path):
    code = """
from sklearn.model_selection import train_test_split
y = df["diagnosis"]
X = df[["age", "biomarker_1", "diagnosis", "biomarker_2"]]
X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2)
"""
    (tmp_path / "target_leak.py").write_text(code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["target_leak.py"], REPO_META)
    assert len(hits) == 1
    assert hits[0]["leakage_subtype"] == "target_in_features"
    assert hits[0]["target_column"] == "diagnosis"


def test_leakage_in_jupyter_notebook_and_r_script(tmp_path: Path):
    nb = _make_ipynb(
        [
            ("%matplotlib inline\nfrom sklearn.decomposition import PCA\nfrom sklearn.model_selection import train_test_split", []),
            ("pca = PCA(n_components=5)\nX_pca = pca.fit_transform(X)", []),
            ("X_tr, X_te, y_tr, y_te = train_test_split(X_pca, y, test_size=0.2)", []),
        ]
    )
    (tmp_path / "exp.ipynb").write_text(nb, encoding="utf-8")

    r_code = """
library(caret)
pp <- preProcess(clinical_df, method = c("center", "scale"))
norm_df <- predict(pp, clinical_df)
idx <- createDataPartition(norm_df$outcome, p = 0.8, list = FALSE)
test_scaled <- scale(test_df)
"""
    (tmp_path / "analysis.R").write_text(r_code, encoding="utf-8")

    hits = detect_train_test_leakage(tmp_path, ["exp.ipynb", "analysis.R"], REPO_META)
    by_file = {h["file_path"] for h in hits}
    assert "exp.ipynb" in by_file
    assert "analysis.R" in by_file
    assert len(hits) >= 3


def test_leakage_negative_controls_clean_pipelines_and_cv_never_flagged(tmp_path: Path):
    """CRITICAL negative controls: sklearn Pipeline inside CV, in-fold scaling, Normalizer, EDA PCA, proper drop."""
    clean_code = """
import numpy as np
import matplotlib.pyplot as plt
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler, Normalizer
from sklearn.decomposition import PCA
from sklearn.feature_selection import SelectKBest, f_classif
from sklearn.model_selection import StratifiedKFold, cross_val_score, GridSearchCV, train_test_split
from sklearn.linear_model import LogisticRegression
from imblearn.pipeline import Pipeline as ImbPipeline
from imblearn.over_sampling import SMOTE

# 1. Clean target drop
y = df["diagnosis"]
X = df.drop(columns=["diagnosis"])

# 2. Clean sklearn Pipeline inside cross_val_score and GridSearchCV
pipe = Pipeline([
    ("scaler", StandardScaler()),
    ("sel", SelectKBest(f_classif, k=10)),
    ("clf", LogisticRegression()),
])
cv_scores = cross_val_score(pipe, X, y, cv=5, scoring="roc_auc")
gs = GridSearchCV(make_pipeline(StandardScaler(), LogisticRegression()), {"logisticregression__C": [0.1, 1.0]}, cv=5)

# 3. Clean imblearn Pipeline with SMOTE inside CV
imb_pipe = ImbPipeline([("smote", SMOTE()), ("clf", LogisticRegression())])
imb_scores = cross_val_score(imb_pipe, X, y, cv=5)

# 4. Clean train/test split with fit_transform ONLY on X_train and transform ONLY on X_test
X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
scaler = StandardScaler()
X_train_s = scaler.fit_transform(X_train)
X_test_s = scaler.transform(X_test)
gs.fit(X_train_s, y_train)

# 5. Clean manual CV loop scaling inside each fold
skf = StratifiedKFold(n_splits=5)
for train_idx, test_idx in skf.split(X, y):
    sc = StandardScaler()
    X_tr = sc.fit_transform(X[train_idx])
    X_te = sc.transform(X[test_idx])
    clf = LogisticRegression().fit(X_tr, y[train_idx])
    preds = clf.predict_proba(X_te)[:, 1]

# 6. Clean row-wise Normalizer (stateless per-sample) before split
X_norm = Normalizer().fit_transform(X)
X_tr2, X_te2 = train_test_split(X_norm, test_size=0.2)

# 7. Clean EDA-only PCA for plotting (never passed to split or CV)
X_vis = PCA(n_components=2).fit_transform(X)
plt.scatter(X_vis[:, 0], X_vis[:, 1])

# 8. Clean sequential coordinate-descent GridSearchCV calls inside a tuning helper
def tune_rf(X_in, y_in):
    gs1 = GridSearchCV(LogisticRegression(), {"C": [0.1, 1.0]}, cv=5)
    gs1.fit(X_in, y_in)
    gs2 = GridSearchCV(LogisticRegression(), {"C": [0.5, 2.0]}, cv=5)
    gs2.fit(X_in, y_in)
    return gs2
"""
    (tmp_path / "clean_pipeline.py").write_text(clean_code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["clean_pipeline.py"], REPO_META)
    assert hits == [], f"False positive on clean pipeline code: {hits}"


def test_leakage_dataframe_wrapped_fit_transform_before_split(tmp_path: Path):
    code = """
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split

X_scaled = pd.DataFrame(StandardScaler().fit_transform(X), columns=X.columns)
X_tr, X_te, y_tr, y_te = train_test_split(X_scaled, y, test_size=0.2)
"""
    (tmp_path / "wrapped_leak.py").write_text(code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["wrapped_leak.py"], REPO_META)
    assert len(hits) == 1
    assert hits[0]["leakage_subtype"] == "pre_split_fit_transform"


def test_leakage_chained_fit_then_dataframe_transform_and_merge_before_split(tmp_path: Path):
    code = """
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split

fitted_scaler = StandardScaler().fit(x_df)
x_df_update = pd.DataFrame(fitted_scaler.transform(x_df), columns=x_df.columns)
x_df = x_df_update.merge(covar, left_index=True, right_index=True)
x_train, x_test, y_train, y_test = train_test_split(x_df, y_df, test_size=0.1)
"""
    (tmp_path / "chained_leak.py").write_text(code, encoding="utf-8")
    hits = detect_train_test_leakage(tmp_path, ["chained_leak.py"], REPO_META)
    assert len(hits) == 1
    assert hits[0]["leakage_subtype"] == "pre_split_fit_transform"
    assert hits[0]["leakage_transformer"] == "StandardScaler"


# ---------------------------------------------------------------------------
# 3. Detector 2: batch_v11/code_hardcoded_override_or_p_hacking
# ---------------------------------------------------------------------------


def test_hardcoded_override_seed_cherry_picking_and_silent_drop(tmp_path: Path):
    code = """
import pandas as pd
from scipy.stats import ttest_ind
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier
import matplotlib.pyplot as plt

df = pd.read_csv("samples.csv")
df = df.drop([12, 45, 78])

stat, p_val = ttest_ind(group_a, group_b)
p_val = 0.008

auc = roc_auc_score(y_test, y_prob)
auc += 0.09

best_auc = 0.0
best_seed = 0
for seed in range(200):
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=seed)
    clf = RandomForestClassifier(random_state=seed).fit(X_tr, y_tr)
    score = roc_auc_score(y_te, clf.predict_proba(X_te)[:, 1])
    if score > best_auc:
        best_auc = score
        best_seed = seed

plt.savefig("fig2.png")
"""
    (tmp_path / "manip.py").write_text(code, encoding="utf-8")
    hits = detect_hardcoded_override_or_p_hacking(tmp_path, ["manip.py"], REPO_META)
    subtypes = {h["manipulation_subtype"] for h in hits}
    assert "metric_or_pvalue_hardcoded_override" in subtypes
    assert "seed_or_random_state_cherry_picking" in subtypes
    assert "silent_hardcoded_sample_drop" in subtypes
    assert len(hits) == 4


def test_override_and_phacking_negative_controls_clean_multi_seed_and_documented_drop(tmp_path: Path):
    clean_code = """
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier

df = pd.read_csv("samples.csv")
# Remove non-data columns
X = df.drop(columns=["patient_id", "outcome"])
# Exclude QC-failed samples per Methods
df_clean = df.drop([12, 45])
# Drop header row
df_no_hdr = df.drop([0])

# Clean multi-seed stability evaluation reporting mean +/- std (NOT cherry-picking!)
aucs = []
for seed in range(10):
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=seed)
    clf = RandomForestClassifier(random_state=seed).fit(X_tr, y_tr)
    aucs.append(roc_auc_score(y_te, clf.predict_proba(X_te)[:, 1]))

print(f"Mean AUC: {np.mean(aucs):.3f} +/- {np.std(aucs):.3f}")
"""
    (tmp_path / "clean_eval.py").write_text(clean_code, encoding="utf-8")
    hits = detect_hardcoded_override_or_p_hacking(tmp_path, ["clean_eval.py"], REPO_META)
    assert hits == [], f"False positive on clean script: {hits}"


# ---------------------------------------------------------------------------
# 4. Detector 3: batch_v11/code_notebook_output_contradicts_paper
# ---------------------------------------------------------------------------


def test_notebook_output_contradicts_paper_auc_pvalue_and_n(tmp_path: Path):
    paper_xml = """
    <article>
      <abstract>
        <p>We evaluated a total of 500 patients. Our classifier achieved an AUC of 0.91
           on the held-out test set with p = 0.002.</p>
      </abstract>
    </article>
    """
    paper_metrics = extract_paper_metrics(paper_xml)

    nb = _make_ipynb(
        [
            (
                "print('Total samples:', len(df))\nprint(f'Test AUC: {auc:.2f}')\nprint(f'p-value = {p:.2f}')",
                [
                    {
                        "output_type": "stream",
                        "name": "stdout",
                        "text": [
                            "Total samples: 120\n",
                            "Test AUC: 0.71\n",
                            "p-value = 0.24\n",
                        ],
                    }
                ],
            )
        ]
    )
    (tmp_path / "results.ipynb").write_text(nb, encoding="utf-8")
    hits = detect_notebook_output_contradicts_paper(tmp_path, ["results.ipynb"], paper_metrics, REPO_META)
    types = {h["contradiction_type"] for h in hits}
    assert "auc_inflation" in types
    assert "pvalue_significance_flip" in types
    assert "sample_n_mismatch" in types


def test_notebook_output_negative_controls_multimodel_and_shapiro_normality(tmp_path: Path):
    paper_xml = """
    <article>
      <abstract>
        <p>In a cohort of 500 patients, our proposed model achieved an AUC of 0.91 (p = 0.001).</p>
      </abstract>
    </article>
    """
    paper_metrics = extract_paper_metrics(paper_xml)

    nb = _make_ipynb(
        [
            # Baseline model = 0.71, Proposed model = 0.91 -> matches paper, must NOT flag!
            # Train split N = 400 (80% of 500) -> valid split ratio, must NOT flag!
            # Shapiro-Wilk normality p = 0.42 -> assumption check, must NOT flag!
            (
                "print('Baseline AUC: 0.71')\nprint('Proposed Test AUC: 0.91')\nprint('Shapiro normality p = 0.42')\nprint('Total samples: 400')",
                [
                    {
                        "output_type": "stream",
                        "name": "stdout",
                        "text": [
                            "Baseline AUC: 0.71\n",
                            "Proposed Test AUC: 0.91\n",
                            "Shapiro normality p = 0.42\n",
                            "Total samples: 400\n",
                        ],
                    }
                ],
            )
        ]
    )
    (tmp_path / "clean_results.ipynb").write_text(nb, encoding="utf-8")
    hits = detect_notebook_output_contradicts_paper(tmp_path, ["clean_results.ipynb"], paper_metrics, REPO_META)
    assert hits == [], f"False positive on clean multi-model notebook: {hits}"


# ---------------------------------------------------------------------------
# 5. Detector 4: batch_v11/code_sandbox_repro_mismatch + Sandbox Security
# ---------------------------------------------------------------------------


def test_sandbox_security_gate_blocks_dangerous_scripts(tmp_path: Path):
    (tmp_path / "data.csv").write_text("x,y\n1,0\n2,1\n", encoding="utf-8")

    bad_scripts = {
        "net.py": "import requests\nopen('data.csv')\nrequests.get('https://example.com')\n",
        "shell.py": "import subprocess\nopen('data.csv')\nsubprocess.run(['ls'])\n",
        "os_mod.py": "import os\nopen('data.csv')\nos.system('id')\n",
        "eval_bad.py": "import csv\nopen('data.csv')\neval('1+1')\n",
        "write_bad.py": "import csv\nopen('data.csv', 'w').write('x')\n",
        "traversal.py": "import csv\nopen('../secret.csv')\n",
    }
    for name, src in bad_scripts.items():
        p = tmp_path / name
        p.write_text(src, encoding="utf-8")
        safe, reason = is_safe_for_sandbox(p, tmp_path)
        assert safe is False, f"Security gate failed to block {name} ({reason})"


def test_sandbox_repro_detects_metric_contradiction_and_keeps_input_readonly(tmp_path: Path):
    csv_path = tmp_path / "eval.csv"
    csv_content = "y_true,y_pred\n" + "\n".join(
        f"{i % 2},{1 if i < 20 else 0}" for i in range(40)
    )
    csv_path.write_text(csv_content, encoding="utf-8")

    script = tmp_path / "repro_eval.py"
    script.write_text(
        """
import csv

rows = list(csv.DictReader(open("eval.csv")))
correct = sum(int(r["y_true"]) == int(r["y_pred"]) for r in rows)
acc = correct / len(rows)
print(f"Test accuracy: {acc:.3f}")
""",
        encoding="utf-8",
    )

    safe, reason = is_safe_for_sandbox(script, tmp_path)
    assert safe is True, reason

    # Paper claims 0.94 accuracy, script actually computes 0.500
    paper_metrics = extract_paper_metrics(
        "<article><abstract><p>Our method achieved a test accuracy of 0.94.</p></abstract></article>"
    )
    hits = detect_sandbox_repro_mismatch(tmp_path, ["repro_eval.py", "eval.csv"], paper_metrics, REPO_META)
    assert len(hits) == 1
    assert hits[0]["scanner_name"] == "batch_v11/code_sandbox_repro_mismatch"
    assert hits[0]["observed_best"] == pytest.approx(0.5, abs=1e-3)
    assert csv_path.read_text(encoding="utf-8") == csv_content

    # Negative control: paper matches computed accuracy (0.50) -> ZERO hits
    matching_metrics = extract_paper_metrics(
        "<article><abstract><p>Baseline test accuracy was 0.50.</p></abstract></article>"
    )
    clean_hits = detect_sandbox_repro_mismatch(tmp_path, ["repro_eval.py", "eval.csv"], matching_metrics, REPO_META)
    assert clean_hits == []


def test_sandbox_detects_deterministic_assertion_error_and_ignores_missing_module(tmp_path: Path):
    (tmp_path / "mini.csv").write_text("a,b\n1,0\n", encoding="utf-8")

    broken = tmp_path / "broken_assert.py"
    broken.write_text(
        'import csv\nrows = list(csv.DictReader(open("mini.csv")))\nassert len(rows) == 100\n',
        encoding="utf-8",
    )
    hits = detect_sandbox_repro_mismatch(tmp_path, ["broken_assert.py", "mini.csv"], {}, REPO_META)
    assert len(hits) == 1
    assert hits[0]["contradiction_type"] == "sandbox_runtime_repro_failure"
    assert hits[0]["error_type"] == "AssertionError"


def test_sandbox_runtime_blocks_socket_even_if_invoked_directly(tmp_path: Path):
    (tmp_path / "mini.csv").write_text("a\n1\n", encoding="utf-8")
    p = tmp_path / "try_net.py"
    p.write_text("import socket\nsocket.socket()\n", encoding="utf-8")
    res = run_in_sandbox(p, tmp_path)
    assert res["status"] == "error"
    assert "Network access is strictly disabled in sandbox" in res["stderr"]


def test_audit_repository_end_to_end_deduplicates_and_fingerprints(tmp_path: Path):
    (tmp_path / "data.csv").write_text("x,y\n1,0\n2,1\n3,0\n4,1\n", encoding="utf-8")
    (tmp_path / "train.py").write_text(
        """
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import train_test_split
X_s = StandardScaler().fit_transform(X)
X_tr, X_te, y_tr, y_te = train_test_split(X_s, y, test_size=0.2)
""",
        encoding="utf-8",
    )
    hits = audit_repository(
        tmp_path,
        ["data.csv", "train.py"],
        repo_url=REPO_META["repo_url"],
        repo_provider="github",
        repo_id=REPO_META["repo_id"],
        commit_sha=REPO_META["commit_sha"],
        enable_sandbox=True,
    )
    assert len(hits) == 1
    assert hits[0]["fingerprint"] and len(hits[0]["fingerprint"]) == 64
    assert hits[0]["scanner_name"] == "batch_v11/code_train_test_leakage"
