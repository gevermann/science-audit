# The defaults keep "docker build ." self-contained. Cloud Build substitutes
# content-addressed images so unchanged stages need no compiler or install.
ARG API_IMAGE=runtime
ARG WEB_DEPS=deps

FROM rust:1-bookworm AS api
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY crates/ crates/
RUN cargo build --locked --release -p science-audit-api

FROM debian:bookworm-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=api /src/target/release/science-audit-api /app/science-audit-api
ENV PORT=8080 STATIC_DIR=/app/web/dist
EXPOSE 8080
USER 65534:65534
CMD ["/app/science-audit-api"]

FROM node:24-slim AS deps
WORKDIR /src/web
RUN npm install --global pnpm@11.10.0
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile --store-dir=/tmp/pnpm-store && rm -rf /tmp/pnpm-store

FROM ${WEB_DEPS} AS web
COPY web/ ./
RUN pnpm build && node --test tests/*.test.mjs

FROM ${API_IMAGE}
COPY --from=web /src/web/dist /app/web/dist
