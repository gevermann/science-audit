mod analytics;
mod findings;

use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
};
use serde_json::json;
use sqlx::{
    PgPool,
    postgres::{PgConnectOptions, PgPoolOptions},
};
use std::{env, path::PathBuf, time::Duration};
use tower_http::{
    compression::CompressionLayer,
    services::{ServeDir, ServeFile},
    trace::TraceLayer,
};

type Rpc<T> = Result<Json<T>, ApiError>;
#[derive(Debug)]
enum ApiError {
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

async fn health(State(pool): State<PgPool>) -> StatusCode {
    match tokio::time::timeout(
        Duration::from_secs(2),
        sqlx::query("SELECT 1").execute(&pool),
    )
    .await
    {
        Ok(Ok(_)) => StatusCode::OK,
        _ => StatusCode::SERVICE_UNAVAILABLE,
    }
}

fn app(pool: PgPool, dir: PathBuf) -> Router {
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
    let index = ServeFile::new(dir.join("index.html"));
    Router::new()
        .nest("/rpc", rpc)
        .route("/healthz", get(health))
        .route_service("/explore", index.clone())
        .route_service("/methodology", index.clone())
        .route_service("/finding/{id}", index.clone())
        .route_service("/paper/{pmcid}", index)
        .fallback_service(ServeDir::new(dir))
        .layer(CompressionLayer::new())
        .layer(TraceLayer::new_for_http())
        .with_state(pool)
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

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();
    let options = connect_options(&env::var("DATABASE_URL")?)?;
    let pool = PgPoolOptions::new()
        .max_connections(10)
        .acquire_timeout(Duration::from_secs(5))
        .connect_lazy_with(options);
    let dir = env::var("STATIC_DIR").unwrap_or_else(|_| "./web/dist".into());
    let port = env::var("PORT")
        .unwrap_or_else(|_| "8080".into())
        .parse::<u16>()?;
    let listener = tokio::net::TcpListener::bind(("0.0.0.0", port)).await?;
    tracing::info!(port, "listening");
    let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
    axum::serve(listener, app(pool.clone(), dir.into()))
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
        let router = app(pool, ".".into());
        for (method, url, status) in [
            ("GET", "/healthz", 503),
            ("POST", "/rpc/unknown", 404),
            ("GET", "/rpc/findings.list", 405),
            ("POST", "/rpc/findings.get", 422),
        ] {
            let request = Request::builder()
                .method(method)
                .uri(url)
                .header("content-type", "application/json")
                .body(Body::from("{}"))
                .unwrap();
            assert_eq!(
                router.clone().oneshot(request).await.unwrap().status(),
                status
            );
        }
    }
}
