"""Shared connection settings for the import and enrichment commands."""

import os
import random
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
CONFIRMED = "effective_verdict='confirmed' AND effective_severity IN ('high','critical')"


def get_env(name: str) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    env_file = ROOT / ".env.local"
    if env_file.is_file():
        prefix = f"{name}="
        for line in env_file.read_text().splitlines():
            if line.startswith(prefix):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def require_env(name: str) -> str:
    value = get_env(name)
    if not value:
        raise RuntimeError(f"Set {name} in the environment or .env.local")
    return value


def connect():
    url = require_env("DATABASE_URL")
    for attempt in range(5):
        try:
            return psycopg.connect(url, row_factory=dict_row, connect_timeout=15)
        except psycopg.OperationalError:
            if attempt == 4:
                raise
            time.sleep(random.uniform(0.2, 0.5 * (2**attempt)))
