"""
init_db.py
----------
Helper script to create the PostgreSQL database (if missing) and apply schema.sql.

Usage:
    python init_db.py
"""

from __future__ import annotations

import os
from dotenv import load_dotenv
import psycopg2
from psycopg2 import sql

import db

load_dotenv()


def ensure_database_exists() -> None:
    """Connect to the default 'postgres' database and create DB_NAME if needed."""
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        # When DATABASE_URL is explicitly supplied, assume the target DB already exists
        return

    target_db = os.getenv("DB_NAME", "fake_review_detector")
    host = os.getenv("DB_HOST", "127.0.0.1")
    port = int(os.getenv("DB_PORT", "5433"))
    user = os.getenv("DB_USER", "postgres")
    password = os.getenv("DB_PASSWORD", "")

    conn = psycopg2.connect(
        host=host,
        port=port,
        dbname="postgres",
        user=user,
        password=password,
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (target_db,))
            exists = cur.fetchone() is not None
            if not exists:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_db)))
                print(f"Created database '{target_db}'.")
            else:
                print(f"Database '{target_db}' already exists.")
    finally:
        conn.close()


def main() -> None:
    ensure_database_exists()
    db.init_db()
    print("PostgreSQL tables (analysis_batches, reviews) are ready.")


if __name__ == "__main__":
    main()
