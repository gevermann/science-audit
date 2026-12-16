mod analytics;
mod cache;
mod findings;
mod og;

use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Request, State},
    http::{HeaderValue, StatusCode, header},
    middleware::{self, Next},
    response::{IntoResponse, Redirect, Response},
    routing::{get, post},
};
use bytes::Bytes;
use cache::TtlCache;
use resvg::usvg;
use serde_json::json;
use sqlx::{
    PgPool,
    postgres::{PgConnectOptions, PgPoolOptions},
};
use std::{env, path::PathBuf, sync::Arc, time::Duration};
use tower_http::{
    compression::CompressionLayer,
    services::ServeDir,
    set_header::SetResponseHeaderLayer,
    trace::TraceLayer,
};

#[derive(Clone)]
pub struct AppState {
    pub pool: PgPool,
    pub cache: Arc<TtlCache>,
    pub index_html: Arc<String>,
    pub fonts: Arc<usvg::fontdb::Database>,
    pub base_url: Arc<String>,
    pub redirect_hosts: Arc<Vec<String>>,
}

async fn canonical_host_redirect(
    State(state): State<AppState>,
    req: Request,
    next: Next,
) -> Response {
    if !state.redirect_hosts.is_empty() && req.uri().path() != "/healthz" {
        if let Some(host) = req
            .headers()
            .get(header::HOST)
            .and_then(|v| v.to_str().ok())
            .map(|h| h.split(':').next().unwrap_or(h).to_ascii_lowercase())
        {
            if state.redirect_hosts.iter().any(|r| r == &host) {
                let pq = req
                    .uri()
                    .path_and_query()
                    .map(|p| p.as_str())
                    .unwrap_or("/");
                let target = format!("{}{}", state.base_url, pq);
                return Redirect::permanent(&target).into_response();
            }
        }
    }
    next.run(req).await
}

pub type RawJson = Result<Response, ApiError>;

pub fn json_response(body: Bytes) -> Response {
    (
        StatusCode::OK,
        [(
            header::CONTENT_TYPE,
            HeaderValue::from_static("application/json"),
        )],
        body,
    )
        .into_response()
}

#[derive(Debug)]
pub enum ApiError {
    Database(sqlx::Error),
    BadRequest(&'static str),
}

impl From<sqlx::Error> for ApiError {
    fn from(err: sqlx::Error) -> Self {
        Self::Database(err)
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let (code, message) = match self {
            Self::BadRequest(message) => (StatusCode::BAD_REQUEST, message),
            Self::Database(sqlx::Error::RowNotFound) => (StatusCode::NOT_FOUND, "Record not found"),
            Self::Database(err) => {
                tracing::error!(error = %err, "database request failed");
                (
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Data temporarily unavailable",
                )
            }
        };
        (code, Json(json!({"error": message}))).into_response()
    }
}

async fn health(State(state): State<AppState>) -> StatusCode {
    match tokio::time::timeout(
        Duration::from_secs(2),
        sqlx::query("SELECT 1").execute(&state.pool),
    )
    .await
    {
        Ok(Ok(_)) => StatusCode::OK,
        _ => StatusCode::SERVICE_UNAVAILABLE,
    }
}

fn app(state: AppState, dir: PathBuf) -> Router {
    let rpc = Router::new()
        .route("/stats.overview", post(findings::overview))
        .route("/findings.list", post(findings::list))
        .route("/findings.get", post(findings::detail))
        .route("/papers.get", post(findings::paper))
        .route("/analytics.concentration", post(analytics::concentration))
        .route("/filters.options", post(analytics::options))
        .fallback((
            StatusCode::NOT_FOUND,
            Json(json!({"error":"Unknown method"})),
        ))
        .layer(DefaultBodyLimit::max(64 * 1024));

    let assets = Router::new()
        .fallback_service(ServeDir::new(dir.join("assets")))
        .layer(SetResponseHeaderLayer::overriding(
            header::CACHE_CONTROL,
            HeaderValue::from_static("public, max-age=31536000, immutable"),
        ));

    Router::new()
        .nest("/rpc", rpc)
        .nest("/assets", assets)
        .route("/healthz", get(health))
        .route("/og/default.png", get(og::og_default))
        .route("/og/finding/{id_png}", get(og::og_finding))
        .route("/og/paper/{pmcid_png}", get(og::og_paper))
        .route("/", get(og::home_page))
        .route("/explore", get(og::explore_page))
        .route("/methodology", get(og::methodology_page))
        .route("/finding/{id}", get(og::finding_page))
        .route("/paper/{pmcid}", get(og::paper_page))
        .fallback_service(ServeDir::new(dir))
        .layer(middleware::from_fn_with_state(
            state.clone(),
            canonical_host_redirect,
        ))
        .layer(CompressionLayer::new())
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

fn connect_options(url: &str) -> Result<PgConnectOptions, sqlx::Error> {
    // The URL parser requires a host after credentials. SQLx gives ?host=/path
    // precedence over this placeholder and connects via that Unix socket.
    let (address, params) = url.split_once('?').unwrap_or((url, ""));
    if address.contains("@/") && params.split('&').any(|p| p.starts_with("host=")) {
        return url.replacen("@/", "@localhost/", 1).parse();
    }
    url.parse()
}

fn build_state(pool: PgPool, dir: &PathBuf) -> AppState {
    let index_html = std::fs::read_to_string(dir.join("index.html"))
        .unwrap_or_else(|_| "<!doctype html><html><head><title>Audit Science</title></head><body><div id=\"root\"></div></body></html>".into());
    let base_url = env::var("PUBLIC_BASE_URL")
        .unwrap_or_else(|_| "https://audit.science".into())
        .trim_end_matches('/')
        .to_owned();
    let redirect_hosts: Vec<String> = env::var("REDIRECT_HOSTS")
        .unwrap_or_default()
        .split(',')
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .collect();
    AppState {
        pool,
        cache: Arc::new(TtlCache::new(1024)),
        index_html: Arc::new(index_html),
        fonts: og::load_fonts(),
        base_url: Arc::new(base_url),
        redirect_hosts: Arc::new(redirect_hosts),
    }
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();
    let options = connect_options(&env::var("DATABASE_URL")?)?;
    let pool = PgPoolOptions::new()
        .max_connections(16)
        .acquire_timeout(Duration::from_secs(5))
        .connect_lazy_with(options);
    let dir: PathBuf = env::var("STATIC_DIR").unwrap_or_else(|_| "./web/dist".into()).into();
    let state = build_state(pool.clone(), &dir);

    // Warm the most common views in the background right after startup.
    let warm_state = state.clone();
    tokio::spawn(async move {
        let _ = tokio::join!(
            findings::overview_bytes(&warm_state),
            findings::default_list_bytes(&warm_state),
            analytics::options_bytes(&warm_state),
            analytics::default_concentration_bytes(&warm_state),
        );
        tracing::info!("initial cache warmup finished");
    });

    let port = env::var("PORT")
        .unwrap_or_else(|_| "8080".into())
        .parse::<u16>()?;
    let listener = tokio::net::TcpListener::bind(("0.0.0.0", port)).await?;
    tracing::info!(port, "listening");
    let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    axum::serve(listener, app(state, dir))
        .with_graceful_shutdown(async move {
            tokio::select! {
                _ = tokio::signal::ctrl_c() => (),
                _ = term.recv() => (),
            }
        })
        .await?;
    pool.close().await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{body::Body, http::Request};
    use tower::ServiceExt;

    #[test]
    fn database_urls() {
        let opts = connect_options(
            "postgres://postgres:p%40ss@/science_audit?host=/cloudsql/org:region:instance",
        )
        .unwrap();
        assert_eq!(
            opts.get_socket().unwrap().to_str(),
            Some("/cloudsql/org:region:instance")
        );
        assert_eq!(opts.get_database(), Some("science_audit"));
        assert_eq!(
            connect_options("postgres://postgres@db:5432/a")
                .unwrap()
                .get_host(),
            "db"
        );
    }

    #[tokio::test]
    async fn routes_reject_bad_calls_without_a_database() {
        let pool = PgPoolOptions::new()
            .connect_lazy("postgres://localhost/test")
            .unwrap();
        pool.close().await;
        let dir = PathBuf::from(".");
        let state = build_state(pool, &dir);
        let router = app(state, dir);
        for (method, url, status) in [
            ("GET", "/healthz", 503),
            ("POST", "/rpc/unknown", 404),
            ("GET", "/rpc/findings.list", 405),
            ("POST", "/rpc/findings.get", 422),
            ("GET", "/og/default.png", 200),
        ] {
            let request = Request::builder()
                .method(method)
                .uri(url)
                .header("content-type", "application/json")
                .body(Body::from("{}"))
                .unwrap();
            assert_eq!(
                router.clone().oneshot(request).await.unwrap().status(),
                status,
                "failed for {method} {url}"
            );
        }
    }
}
