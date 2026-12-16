FROM node:24-slim AS web
WORKDIR /src/web
RUN npm install --global pnpm@11.10.0
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

FROM rust:1-bookworm AS api
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY crates/ crates/
RUN cargo build --release -p science-audit-api

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=api /src/target/release/science-audit-api /app/science-audit-api
COPY --from=web /src/web/dist /app/web/dist
ENV PORT=8080 STATIC_DIR=/app/web/dist
EXPOSE 8080
USER 65534:65534
CMD ["/app/science-audit-api"]
