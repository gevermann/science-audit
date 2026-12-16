use crate::{AppState, analytics, findings};
use axum::{
    extract::{Path, State},
    http::{HeaderValue, StatusCode, header},
    response::{Html, IntoResponse, Response},
};
use bytes::Bytes;
use resvg::{tiny_skia, usvg};
use serde_json::Value;
use std::{sync::Arc, time::Duration};

const SITE_NAME: &str = "Science Audit";
const DEFAULT_TITLE: &str = "Science Audit — Reproducible Checks of Published Research";
const DEFAULT_DESC: &str = "Inspect reproducible checks of published scientific results, from image comparisons to statistical calculations.";

pub fn load_fonts() -> Arc<usvg::fontdb::Database> {
    let mut db = usvg::fontdb::Database::new();
    db.load_system_fonts();
    // Ensure Liberation / DejaVu / Noto fallbacks resolve cleanly on both Linux & Debian slim.
    db.set_serif_family("Liberation Serif");
    db.set_sans_serif_family("Liberation Sans");
    db.set_monospace_family("Liberation Mono");
    Arc::new(db)
}

fn html_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#39;"),
            _ => out.push(ch),
        }
    }
    out
}

fn json_script_escape(raw: &str) -> String {
    raw.replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('&', "\\u0026")
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029")
}

fn truncate(s: &str, max_chars: usize) -> String {
    let trimmed = s.split_whitespace().collect::<Vec<_>>().join(" ");
    if trimmed.chars().count() <= max_chars {
        return trimmed;
    }
    let mut out: String = trimmed.chars().take(max_chars.saturating_sub(1)).collect();
    if let Some(pos) = out.rfind(' ') {
        if pos > max_chars / 2 {
            out.truncate(pos);
        }
    }
    out.push('…');
    out
}

fn format_number(n: i64) -> String {
    let neg = n < 0;
    let digits = n.unsigned_abs().to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (i, ch) in digits.chars().rev().enumerate() {
        if i > 0 && i % 3 == 0 {
            out.push(',');
        }
        out.push(ch);
    }
    if neg {
        out.push('-');
    }
    out.chars().rev().collect()
}

fn label(value: &str) -> String {
    match value {
        "unexplained_image_duplication" => "Unexplained image duplication".into(),
        "cross_paper_image_reuse" => "Cross-paper image reuse".into(),
        "vector_or_data_duplication" => "Vector or data duplication".into(),
        "synthetic_or_prng_data" => "Synthetic or PRNG data".into(),
        "impossible_statistics" => "Impossible statistics".into(),
        "miscalculation_or_reporting" => "Miscalculation or reporting error".into(),
        "wrong_target_reagent" => "Wrong-target reagent".into(),
        "retracted_source_dependency" => "Retracted source".into(),
        "legacy_cell_line" => "Legacy cell line".into(),
        "critical" => "Critical".into(),
        "high" => "High".into(),
        "medium" => "Medium".into(),
        "low" => "Low".into(),
        "inconsequential" => "Inconsequential".into(),
        other => {
            let spaced = other.replace('_', " ");
            let mut chars = spaced.chars();
            match chars.next() {
                Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                None => String::new(),
            }
        }
    }
}

struct Meta<'a> {
    title: String,
    description: String,
    url: String,
    image: String,
    image_alt: String,
    og_type: &'a str,
}

fn inject_html(template: &str, meta: &Meta<'_>, initial_entries: &[(&str, &Bytes)]) -> String {
    let t = html_escape(&meta.title);
    let d = html_escape(&meta.description);
    let u = html_escape(&meta.url);
    let img = html_escape(&meta.image);
    let alt = html_escape(&meta.image_alt);
    let head_tags = format!(
        r#"<title>{t}</title>
    <meta name="description" content="{d}"/>
    <link rel="canonical" href="{u}"/>
    <meta property="og:site_name" content="{SITE_NAME}"/>
    <meta property="og:type" content="{}"/>
    <meta property="og:title" content="{t}"/>
    <meta property="og:description" content="{d}"/>
    <meta property="og:url" content="{u}"/>
    <meta property="og:image" content="{img}"/>
    <meta property="og:image:width" content="1200"/>
    <meta property="og:image:height" content="630"/>
    <meta property="og:image:alt" content="{alt}"/>
    <meta name="twitter:card" content="summary_large_image"/>
    <meta name="twitter:title" content="{t}"/>
    <meta name="twitter:description" content="{d}"/>
    <meta name="twitter:image" content="{img}"/>"#,
        meta.og_type
    );

    // Strip the static title & description from template so we don't duplicate them.
    let mut html = template
        .replace("<title>Science Audit</title>", "")
        .replace(
            r#"<meta name="description" content="Inspect reproducible checks of published scientific results, from image comparisons to statistical calculations."/>"#,
            "",
        );

    let mut payload = String::new();
    if !initial_entries.is_empty() {
        payload.push_str(r#"<script id="__INITIAL_DATA__" type="application/json">{"#);
        for (idx, (k, bytes)) in initial_entries.iter().enumerate() {
            if idx > 0 {
                payload.push(',');
            }
            payload.push_str(&serde_json::to_string(k).unwrap_or_else(|_| "\"\"".into()));
            payload.push(':');
            if let Ok(s) = std::str::from_utf8(bytes) {
                payload.push_str(&json_script_escape(s));
            } else {
                payload.push_str("null");
            }
        }
        payload.push_str("}</script>");
    }

    let injection = format!("{head_tags}\n    {payload}\n  </head>");
    if html.contains("</head>") {
        html = html.replacen("</head>", &injection, 1);
    }
    html
}

fn html_response(body: String) -> Response {
    let mut resp = Html(body).into_response();
    resp.headers_mut().insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("public, max-age=30, stale-while-revalidate=300"),
    );
    resp
}

pub async fn home_page(State(state): State<AppState>) -> Response {
    let (ov, list, opts) = tokio::join!(
        findings::overview_bytes(&state),
        findings::default_list_bytes(&state),
        analytics::options_bytes(&state),
    );
    let mut initial: Vec<(&str, &Bytes)> = Vec::new();
    let mut desc = DEFAULT_DESC.to_owned();
    if let Ok(ref b) = ov {
        initial.push(("stats.overview", b));
        if let Ok(v) = serde_json::from_slice::<Value>(b) {
            let papers = v["total_papers"].as_i64().unwrap_or(0);
            let crit = v["confirmed_critical"].as_i64().unwrap_or(0);
            let high = v["confirmed_high"].as_i64().unwrap_or(0);
            if papers > 0 {
                desc = format!(
                    "Reproducible forensic audits across {} published papers — {} confirmed critical and {} high-severity findings with independent cross-model review.",
                    format_number(papers),
                    format_number(crit),
                    format_number(high),
                );
            }
        }
    }
    if let Ok(ref b) = list {
        initial.push(("findings.list:default", b));
    }
    if let Ok(ref b) = opts {
        initial.push(("filters.options", b));
    }
    let meta = Meta {
        title: DEFAULT_TITLE.to_owned(),
        description: desc,
        url: format!("{}/", state.base_url),
        image: format!("{}/og/default.png", state.base_url),
        image_alt: "Science Audit — Reproducible Checks of Published Research".to_owned(),
        og_type: "website",
    };
    html_response(inject_html(&state.index_html, &meta, &initial))
}

pub async fn explore_page(State(state): State<AppState>) -> Response {
    let (ov, conc) = tokio::join!(
        findings::overview_bytes(&state),
        analytics::default_concentration_bytes(&state),
    );
    let mut initial: Vec<(&str, &Bytes)> = Vec::new();
    if let Ok(ref b) = ov {
        initial.push(("stats.overview", b));
    }
    if let Ok(ref b) = conc {
        initial.push(("analytics.concentration:default", b));
    }
    let meta = Meta {
        title: "Where Bad Science Concentrates — Science Audit".to_owned(),
        description: "Explore how verified scientific discrepancies concentrate across journals, fields, influence grades, and discrepancy types.".to_owned(),
        url: format!("{}/explore", state.base_url),
        image: format!("{}/og/default.png", state.base_url),
        image_alt: "Science Audit concentration explorer".to_owned(),
        og_type: "website",
    };
    html_response(inject_html(&state.index_html, &meta, &initial))
}

pub async fn methodology_page(State(state): State<AppState>) -> Response {
    let ov = findings::overview_bytes(&state).await;
    let mut initial: Vec<(&str, &Bytes)> = Vec::new();
    if let Ok(ref b) = ov {
        initial.push(("stats.overview", b));
    }
    let meta = Meta {
        title: "Methodology — Science Audit".to_owned(),
        description: "How Science Audit screens published papers using deterministic scanners, reproducible verification scripts, and independent cross-model review.".to_owned(),
        url: format!("{}/methodology", state.base_url),
        image: format!("{}/og/default.png", state.base_url),
        image_alt: "Science Audit methodology".to_owned(),
        og_type: "article",
    };
    html_response(inject_html(&state.index_html, &meta, &initial))
}

pub async fn finding_page(State(state): State<AppState>, Path(id): Path<i64>) -> Response {
    let (ov, det) = tokio::join!(
        findings::overview_bytes(&state),
        findings::detail_bytes(&state, id),
    );
    let mut initial: Vec<(&str, &Bytes)> = Vec::new();
    if let Ok(ref b) = ov {
        initial.push(("stats.overview", b));
    }
    let detail_key = format!("findings.get:{id}");
    let mut meta = Meta {
        title: format!("Finding #{id} — {SITE_NAME}"),
        description: DEFAULT_DESC.to_owned(),
        url: format!("{}/finding/{id}", state.base_url),
        image: format!("{}/og/finding/{id}.png", state.base_url),
        image_alt: format!("Science Audit finding #{id}"),
        og_type: "article",
    };
    if let Ok(ref b) = det {
        initial.push((&detail_key, b));
        if let Ok(v) = serde_json::from_slice::<Value>(b) {
            let f = &v["finding"];
            let p = &v["paper"];
            let headline = f["lay_title"]
                .as_str()
                .filter(|s| !s.is_empty())
                .or_else(|| f["title"].as_str())
                .unwrap_or("Audit finding");
            let sev = label(f["effective_severity"].as_str().unwrap_or(""));
            let journal = p["journal_canonical"].as_str().unwrap_or("");
            let year = p["year"].as_i64().map(|y| y.to_string()).unwrap_or_default();
            let venue = [journal, &year]
                .into_iter()
                .filter(|s| !s.is_empty())
                .collect::<Vec<_>>()
                .join(" ");
            let summary = f["lay_summary"]
                .as_str()
                .filter(|s| !s.is_empty())
                .or_else(|| f["summary"].as_str())
                .unwrap_or(DEFAULT_DESC);
            meta.title = if venue.is_empty() {
                format!("{} — {SITE_NAME}", truncate(headline, 72))
            } else {
                format!("{} ({venue}) — {SITE_NAME}", truncate(headline, 64))
            };
            let prefix = if sev.is_empty() {
                String::new()
            } else {
                format!("[{sev}] ")
            };
            meta.description = truncate(&format!("{prefix}{summary}"), 210);
            meta.image_alt = truncate(headline, 120);
        }
    }
    html_response(inject_html(&state.index_html, &meta, &initial))
}

pub async fn paper_page(State(state): State<AppState>, Path(pmcid): Path<String>) -> Response {
    let (ov, dos) = tokio::join!(
        findings::overview_bytes(&state),
        findings::paper_bytes(&state, &pmcid),
    );
    let mut initial: Vec<(&str, &Bytes)> = Vec::new();
    if let Ok(ref b) = ov {
        initial.push(("stats.overview", b));
    }
    let paper_key = format!("papers.get:{pmcid}");
    let mut meta = Meta {
        title: format!("{pmcid} — {SITE_NAME}"),
        description: DEFAULT_DESC.to_owned(),
        url: format!("{}/paper/{pmcid}", state.base_url),
        image: format!("{}/og/paper/{pmcid}.png", state.base_url),
        image_alt: format!("Science Audit dossier for {pmcid}"),
        og_type: "article",
    };
    if let Ok(ref b) = dos {
        initial.push((&paper_key, b));
        if let Ok(v) = serde_json::from_slice::<Value>(b) {
            let p = &v["paper"];
            let title = p["title"].as_str().unwrap_or(&pmcid);
            let journal = p["journal_canonical"].as_str().unwrap_or("");
            let year = p["year"].as_i64().map(|y| y.to_string()).unwrap_or_default();
            let cites = p["citations"].as_i64().unwrap_or(0);
            let headline_n = v["headline_findings"].as_array().map(|a| a.len()).unwrap_or(0);
            let diag_n = v["author_diagnostics"].as_array().map(|a| a.len()).unwrap_or(0);
            meta.title = format!("{} — {SITE_NAME}", truncate(title, 76));
            meta.description = truncate(
                &format!(
                    "{journal} ({year}, {} citations) · {headline_n} critical/high and {diag_n} diagnostic findings audited on Science Audit.",
                    format_number(cites)
                ),
                210,
            );
            meta.image_alt = truncate(title, 120);
        }
    }
    html_response(inject_html(&state.index_html, &meta, &initial))
}

fn wrap_lines(text: &str, max_chars: usize, max_lines: usize) -> Vec<String> {
    let words: Vec<&str> = text.split_whitespace().collect();
    let mut lines: Vec<String> = Vec::new();
    let mut cur = String::new();
    for (idx, word) in words.iter().enumerate() {
        let candidate = if cur.is_empty() {
            (*word).to_owned()
        } else {
            format!("{cur} {word}")
        };
        if candidate.chars().count() <= max_chars || cur.is_empty() {
            cur = candidate;
        } else {
            lines.push(cur);
            if lines.len() >= max_lines {
                if let Some(last) = lines.last_mut() {
                    if !last.ends_with('…') {
                        *last = truncate(last, max_chars.saturating_sub(1));
                        if !last.ends_with('…') {
                            last.push('…');
                        }
                    }
                }
                return lines;
            }
            cur = (*word).to_owned();
        }
        if idx + 1 == words.len() && !cur.is_empty() {
            lines.push(cur);
            break;
        }
    }
    lines
}

fn render_svg_to_png(svg: &str, fonts: &Arc<usvg::fontdb::Database>) -> Result<Bytes, String> {
    let mut opt = usvg::Options::default();
    opt.fontdb = fonts.clone();
    opt.font_family = "Liberation Sans".to_owned();
    let tree = usvg::Tree::from_str(svg, &opt).map_err(|e| e.to_string())?;
    let mut pixmap = tiny_skia::Pixmap::new(1200, 630).ok_or_else(|| "pixmap alloc".to_owned())?;
    resvg::render(&tree, tiny_skia::Transform::default(), &mut pixmap.as_mut());
    let png = pixmap.encode_png().map_err(|e| e.to_string())?;
    Ok(Bytes::from(png))
}

fn og_sanitize(s: &str) -> String {
    // Normalize rare Unicode superscript/math glyphs missing from Liberation Sans
    // so rendered PNG social cards never show missing-glyph boxes.
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars().peekable();
    while let Some(ch) = chars.next() {
        let sup = |c: char| match c {
            '⁻' => Some('-'),
            '⁺' => Some('+'),
            '⁰' => Some('0'),
            '¹' => Some('1'),
            '²' => Some('2'),
            '³' => Some('3'),
            '⁴' => Some('4'),
            '⁵' => Some('5'),
            '⁶' => Some('6'),
            '⁷' => Some('7'),
            '⁸' => Some('8'),
            '⁹' => Some('9'),
            _ => None,
        };
        if let Some(d) = sup(ch) {
            out.push('^');
            out.push(d);
            while let Some(&next) = chars.peek() {
                if let Some(nd) = sup(next) {
                    out.push(nd);
                    chars.next();
                } else {
                    break;
                }
            }
        } else {
            out.push(ch);
        }
    }
    out
}

fn build_card_svg(
    accent: &str,
    pill_bg: &str,
    pill_border: &str,
    pill_text: &str,
    secondary_pills: &[String],
    headline: &str,
    body: &str,
    footer_left: &str,
    footer_right: &str,
) -> String {
    let headline_clean = og_sanitize(headline);
    let body_clean = og_sanitize(body);
    let headline_lines = wrap_lines(&headline_clean, 40, 3);
    let body_lines = wrap_lines(&body_clean, 74, 2);

    let mut pills_svg = String::new();
    let main_w = (pill_text.chars().count() as f32 * 10.6 + 34.0).min(860.0);
    pills_svg.push_str(&format!(
        r##"<rect x="76" y="138" width="{main_w:.0}" height="38" rx="19" fill="{pill_bg}" stroke="{pill_border}" stroke-width="1.5"/>
        <text x="93" y="162" font-family="Liberation Mono, DejaVu Sans Mono, monospace" font-size="16" font-weight="700" fill="{accent}" letter-spacing="0.8">{}</text>"##,
        html_escape(&pill_text.to_uppercase())
    ));
    let mut x = 76.0 + main_w + 14.0;
    for sp in secondary_pills {
        let w = sp.chars().count() as f32 * 10.2 + 30.0;
        if x + w > 1124.0 {
            break;
        }
        pills_svg.push_str(&format!(
            r##"<rect x="{x:.0}" y="138" width="{w:.0}" height="38" rx="19" fill="#ffffff" stroke="#d9d8d0" stroke-width="1.5"/>
            <text x="{:.0}" y="162" font-family="Liberation Mono, DejaVu Sans Mono, monospace" font-size="15" font-weight="600" fill="#4f5663" letter-spacing="0.6">{}</text>"##,
            x + 15.0,
            html_escape(&sp.to_uppercase())
        ));
        x += w + 12.0;
    }

    let mut h_svg = String::new();
    let mut y = 244;
    for line in &headline_lines {
        h_svg.push_str(&format!(
            r##"<text x="76" y="{y}" font-family="Liberation Serif, DejaVu Serif, Georgia, serif" font-size="48" font-weight="700" fill="#14181f">{}</text>"##,
            html_escape(line)
        ));
        y += 58;
    }

    let mut b_svg = String::new();
    let mut by = y + 22;
    for line in &body_lines {
        b_svg.push_str(&format!(
            r##"<text x="76" y="{by}" font-family="Liberation Sans, DejaVu Sans, sans-serif" font-size="24" font-weight="400" fill="#4f5663">{}</text>"##,
            html_escape(line)
        ));
        by += 35;
    }

    // 12-ray Science Audit starburst icon at top-left
    let mut rays = String::new();
    for i in 0..12 {
        rays.push_str(&format!(
            r##"<path d="M18 1 L22 1.7 19 13 17 13Z" fill="#14181f" transform="rotate({} 18 18)"/>"##,
            i * 30
        ));
    }

    format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <rect width="1200" height="630" fill="#f5f4ef"/>
  <rect x="36" y="36" width="1128" height="558" rx="18" fill="#ffffff" stroke="#e4e3db" stroke-width="2"/>
  <rect x="36" y="36" width="1128" height="9" rx="4" fill="{accent}"/>
  <g transform="translate(76 68) scale(1.05)">{rays}</g>
  <text x="126" y="96" font-family="Liberation Serif, DejaVu Serif, Georgia, serif" font-size="28" font-weight="700" fill="#14181f">Science Audit</text>
  <text x="1124" y="94" text-anchor="end" font-family="Liberation Mono, DejaVu Sans Mono, monospace" font-size="18" fill="#6b7280">audit.science</text>
  <line x1="76" y1="118" x2="1124" y2="118" stroke="#ecebe4" stroke-width="1.5"/>
  {pills_svg}
  {h_svg}
  {b_svg}
  <line x1="76" y1="518" x2="1124" y2="518" stroke="#ecebe4" stroke-width="1.5"/>
  <text x="76" y="558" font-family="Liberation Sans, DejaVu Sans, sans-serif" font-size="22" font-weight="600" fill="#1f2530">{}</text>
  <text x="1124" y="558" text-anchor="end" font-family="Liberation Mono, DejaVu Sans Mono, monospace" font-size="19" fill="#6b7280">{}</text>
</svg>"##,
        html_escape(&truncate(footer_left, 56)),
        html_escape(&truncate(footer_right, 34)),
    )
}

fn png_response(bytes: Bytes) -> Response {
    (
        StatusCode::OK,
        [
            (header::CONTENT_TYPE, HeaderValue::from_static("image/png")),
            (
                header::CACHE_CONTROL,
                HeaderValue::from_static("public, max-age=3600, stale-while-revalidate=86400"),
            ),
        ],
        bytes,
    )
        .into_response()
}

pub async fn og_default(State(state): State<AppState>) -> Response {
    const KEY: &str = "og:default";
    if let Some(hit) = state.cache.get(KEY) {
        return png_response(hit);
    }
    let mut subtitle = DEFAULT_DESC.to_owned();
    let mut stats_pill = "VERIFIED AUDITS".to_owned();
    if let Ok(ov) = findings::overview_bytes(&state).await {
        if let Ok(v) = serde_json::from_slice::<Value>(&ov) {
            let papers = v["total_papers"].as_i64().unwrap_or(0);
            let crit = v["confirmed_critical"].as_i64().unwrap_or(0);
            let high = v["confirmed_high"].as_i64().unwrap_or(0);
            if papers > 0 {
                stats_pill = format!("{} PAPERS AUDITED", format_number(papers));
                subtitle = format!(
                    "{} confirmed critical and {} high-severity discrepancies verified by independent cross-model review.",
                    format_number(crit),
                    format_number(high),
                );
            }
        }
    }
    let svg = build_card_svg(
        "#b42336",
        "#fce4e8",
        "#e6b2bc",
        &stats_pill,
        &["REPRODUCIBLE CHECKS".into()],
        "The evidence behind published science, re-examined.",
        &subtitle,
        "Images, calculations, spreadsheets & reagent checks",
        "audit.science",
    );
    match render_svg_to_png(&svg, &state.fonts) {
        Ok(png) => {
            state
                .cache
                .insert(KEY.to_owned(), png.clone(), Duration::from_secs(3600));
            png_response(png)
        }
        Err(e) => {
            tracing::error!(error = %e, "failed to render default OG image");
            StatusCode::INTERNAL_SERVER_ERROR.into_response()
        }
    }
}

pub async fn og_finding(State(state): State<AppState>, Path(raw): Path<String>) -> Response {
    let Some(id_str) = raw.strip_suffix(".png") else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let Ok(id) = id_str.parse::<i64>() else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let cache_key = format!("og:finding:{id}");
    if let Some(hit) = state.cache.get(&cache_key) {
        return png_response(hit);
    }
    let Ok(bytes) = findings::detail_bytes(&state, id).await else {
        return og_default(State(state)).await;
    };
    let Ok(v) = serde_json::from_slice::<Value>(&bytes) else {
        return og_default(State(state)).await;
    };
    let f = &v["finding"];
    let p = &v["paper"];
    let sev = f["effective_severity"].as_str().unwrap_or("low");
    let (accent, bg, border) = match sev {
        "critical" => ("#b42336", "#fce4e8", "#e6b2bc"),
        "high" => ("#a15506", "#fbead3", "#e4c398"),
        _ => ("#363d47", "#eaeae4", "#d4d4ce"),
    };
    let pill = format!(
        "{} · {}",
        label(sev),
        label(f["issue_type"].as_str().unwrap_or("discrepancy"))
    );
    let mut extras = Vec::new();
    if f["is_retracted"].as_bool() == Some(true) {
        extras.push("Retracted".to_owned());
    } else if f["is_novel_discovery"].as_bool() == Some(true) {
        extras.push("Not on PubPeer".to_owned());
    }
    if let Some(g) = p["impact_grade"].as_str() {
        extras.push(format!("Grade {g}"));
    }
    let headline = f["lay_title"]
        .as_str()
        .filter(|s| !s.is_empty())
        .or_else(|| f["title"].as_str())
        .unwrap_or("Verified audit finding");
    let summary = f["lay_summary"]
        .as_str()
        .filter(|s| !s.is_empty())
        .or_else(|| f["summary"].as_str())
        .unwrap_or(DEFAULT_DESC);
    let journal = p["journal_canonical"].as_str().unwrap_or("Published article");
    let year = p["year"].as_i64().map(|y| format!(" · {y}")).unwrap_or_default();
    let cites = p["citations"]
        .as_i64()
        .map(|c| format!(" · {} citations", format_number(c)))
        .unwrap_or_default();
    let footer_left = format!("{journal}{year}{cites}");
    let pmcid = p["pmcid"].as_str().unwrap_or("");
    let footer_right = format!("{pmcid} · Finding #{id}");

    let svg = build_card_svg(
        accent,
        bg,
        border,
        &pill,
        &extras,
        headline,
        summary,
        &footer_left,
        &footer_right,
    );
    match render_svg_to_png(&svg, &state.fonts) {
        Ok(png) => {
            state
                .cache
                .insert(cache_key, png.clone(), Duration::from_secs(3600));
            png_response(png)
        }
        Err(e) => {
            tracing::error!(error = %e, id, "failed to render finding OG image");
            StatusCode::INTERNAL_SERVER_ERROR.into_response()
        }
    }
}

pub async fn og_paper(State(state): State<AppState>, Path(raw): Path<String>) -> Response {
    let Some(pmcid) = raw.strip_suffix(".png") else {
        return StatusCode::NOT_FOUND.into_response();
    };
    let cache_key = format!("og:paper:{pmcid}");
    if let Some(hit) = state.cache.get(&cache_key) {
        return png_response(hit);
    }
    let Ok(bytes) = findings::paper_bytes(&state, pmcid).await else {
        return og_default(State(state)).await;
    };
    let Ok(v) = serde_json::from_slice::<Value>(&bytes) else {
        return og_default(State(state)).await;
    };
    let p = &v["paper"];
    let headline_n = v["headline_findings"].as_array().map(|a| a.len()).unwrap_or(0);
    let diag_n = v["author_diagnostics"].as_array().map(|a| a.len()).unwrap_or(0);
    let (accent, bg, border) = if headline_n > 0 {
        ("#b42336", "#fce4e8", "#e6b2bc")
    } else {
        ("#363d47", "#eaeae4", "#d4d4ce")
    };
    let pill = format!(
        "Paper dossier · {} verified {}",
        headline_n + diag_n,
        if headline_n + diag_n == 1 { "finding" } else { "findings" }
    );
    let mut extras = Vec::new();
    if let Some(g) = p["impact_grade"].as_str() {
        extras.push(format!("Grade {g}"));
    }
    if p["is_novel_discovery"].as_bool() == Some(true) {
        extras.push("Not on PubPeer".to_owned());
    }
    let title = p["title"].as_str().unwrap_or(pmcid);
    let summary = p["impact_summary"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or("Inspect every independently verified finding, evidence summary, and review record for this paper.");
    let journal = p["journal_canonical"].as_str().unwrap_or("");
    let year = p["year"].as_i64().map(|y| format!(" · {y}")).unwrap_or_default();
    let cites = p["citations"]
        .as_i64()
        .map(|c| format!(" · {} citations", format_number(c)))
        .unwrap_or_default();
    let svg = build_card_svg(
        accent,
        bg,
        border,
        &pill,
        &extras,
        title,
        summary,
        &format!("{journal}{year}{cites}"),
        pmcid,
    );
    match render_svg_to_png(&svg, &state.fonts) {
        Ok(png) => {
            state
                .cache
                .insert(cache_key, png.clone(), Duration::from_secs(3600));
            png_response(png)
        }
        Err(e) => {
            tracing::error!(error = %e, pmcid, "failed to render paper OG image");
            StatusCode::INTERNAL_SERVER_ERROR.into_response()
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn renders_crisp_og_png_and_escapes_html_script() {
        let fonts = load_fonts();
        let svg = build_card_svg(
            "#b42336",
            "#fce4e8",
            "#e6b2bc",
            "Critical · Synthetic or PRNG data",
            &["Not on PubPeer".into(), "Grade S".into()],
            "All 6,396 adult-mouse muscle fiber sizes match a hidden formula",
            "Every fiber measurement and blank cell is reproduced to machine precision.",
            "Nature Aging · 2025 · 35 citations",
            "PMC12350153 · Finding #1043",
        );
        let png = render_svg_to_png(&svg, &fonts).expect("PNG render");
        assert!(svg.contains("audit.science"));
        assert!(png.starts_with(b"\x89PNG\r\n\x1a\n"));
        assert!(png.len() > 2000);

        let escaped = json_script_escape(r#"{"x":"</script><img onerror=1>"}"#);
        assert!(!escaped.contains("</script>"));
    }
}
