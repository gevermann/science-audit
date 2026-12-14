"""Shared connection settings for the import and enrichment commands."""

import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
CONFIRMED = "effective_verdict='confirmed' AND effective_severity IN ('high','critical')"


def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        url = next(
            line.split("=", 1)[1].strip('"')
            for line in (ROOT / ".env.local").read_text().splitlines()
            if line.startswith("DATABASE_URL=")
        )
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=15)
