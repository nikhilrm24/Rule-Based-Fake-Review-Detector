"""
db.py
-----
PostgreSQL database helpers for storing and retrieving review analysis batches
and individual review results.

Tables (defined in schema.sql):
    1. analysis_batches - one row per submission (paste, CSV upload, or sample run)
    2. reviews          - one row per analyzed review, linked to analysis_batches.id
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import Json, RealDictCursor

from scoring_rules import AnalysisResult

# Load environment variables from .env if present
load_dotenv()

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def get_connection():
    """
    Open a new PostgreSQL connection using DATABASE_URL or individual DB_* env vars.
    """
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return psycopg2.connect(database_url, cursor_factory=RealDictCursor)

    return psycopg2.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "5433")),
        dbname=os.getenv("DB_NAME", "fake_review_detector"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD", ""),
        cursor_factory=RealDictCursor,
    )


def init_db() -> None:
    """Create PostgreSQL tables and indexes from schema.sql if they do not exist."""
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()


def check_db_connection() -> tuple[bool, str]:
    """Verify that PostgreSQL is reachable and required tables exist."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        to_regclass('public.analysis_batches') AS batches_table,
                        to_regclass('public.reviews') AS reviews_table;
                    """
                )
                row = cur.fetchone()
                if not row or not row["batches_table"] or not row["reviews_table"]:
                    return False, "Connected to PostgreSQL, but tables are not initialized yet."
        return True, "Connected to PostgreSQL."
    except Exception as exc:
        return False, str(exc)


def save_batch_and_results(
    source_type: str,
    source_label: str,
    results: list[AnalysisResult],
) -> dict[str, Any]:
    """
    Persist a batch header and all analyzed reviews inside a single transaction.
    Returns the created batch metadata dict (including its assigned database id).
    """
    genuine_count = sum(1 for r in results if r.verdict == "Likely Genuine")
    suspicious_count = sum(1 for r in results if r.verdict == "Suspicious")
    fake_count = sum(1 for r in results if r.verdict == "Likely Fake")

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO analysis_batches (
                    source_type, source_label, total_reviews,
                    genuine_count, suspicious_count, fake_count
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, source_type, source_label, total_reviews,
                          genuine_count, suspicious_count, fake_count, created_at;
                """,
                (
                    source_type,
                    source_label,
                    len(results),
                    genuine_count,
                    suspicious_count,
                    fake_count,
                ),
            )
            batch_row = dict(cur.fetchone())
            batch_id = batch_row["id"]

            for res in results:
                cur.execute(
                    """
                    INSERT INTO reviews (
                        batch_id, review_text, rating, review_timestamp,
                        suspicion_score, verdict, triggered_rules, explanation
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id;
                    """,
                    (
                        batch_id,
                        res.review_text,
                        res.rating,
                        res.timestamp,
                        res.suspicion_score,
                        res.verdict,
                        Json(res.triggered_rules),
                        res.explanation,
                    ),
                )
        conn.commit()

    batch_row["created_at"] = batch_row["created_at"].isoformat()
    return batch_row


def get_recent_reference_texts(limit: int = 200) -> list[str]:
    """Fetch recent stored review texts for optional cross-batch comparison."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT review_text FROM reviews ORDER BY analyzed_at DESC LIMIT %s;",
                (limit,),
            )
            rows = cur.fetchall()
    return [row["review_text"] for row in rows]


def get_batches(limit: int = 20) -> list[dict[str, Any]]:
    """Return recent analysis batches ordered newest first."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, source_type, source_label, total_reviews,
                       genuine_count, suspicious_count, fake_count, created_at
                FROM analysis_batches
                ORDER BY created_at DESC, id DESC
                LIMIT %s;
                """,
                (limit,),
            )
            rows = [dict(r) for r in cur.fetchall()]
    for row in rows:
        row["created_at"] = row["created_at"].isoformat()
    return rows


def get_batch_details(batch_id: int) -> dict[str, Any] | None:
    """Return a single batch and all its associated review rows."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, source_type, source_label, total_reviews,
                       genuine_count, suspicious_count, fake_count, created_at
                FROM analysis_batches
                WHERE id = %s;
                """,
                (batch_id,),
            )
            batch_row = cur.fetchone()
            if not batch_row:
                return None

            cur.execute(
                """
                SELECT id, review_text, rating, review_timestamp,
                       suspicion_score, verdict, triggered_rules, explanation, analyzed_at
                FROM reviews
                WHERE batch_id = %s
                ORDER BY id ASC;
                """,
                (batch_id,),
            )
            review_rows = [dict(r) for r in cur.fetchall()]

    batch = dict(batch_row)
    batch["created_at"] = batch["created_at"].isoformat()

    for rev in review_rows:
        if rev["review_timestamp"] is not None:
            rev["timestamp"] = rev["review_timestamp"].strftime("%Y-%m-%d %H:%M:%S")
        else:
            rev["timestamp"] = None
        rev.pop("review_timestamp", None)
        rev["analyzed_at"] = rev["analyzed_at"].isoformat()

    return {"batch": batch, "results": review_rows}


def delete_batch(batch_id: int) -> bool:
    """Delete a batch (cascades to its reviews). Returns True if a row was deleted."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM analysis_batches WHERE id = %s RETURNING id;", (batch_id,))
            deleted = cur.fetchone() is not None
        conn.commit()
    return deleted
