"""
app.py
------
Flask web application for the Rule-Based Fake Review Detector.

Responsibilities:
    - Serve the HTML/CSS/JS frontend (`GET /`)
    - Accept pasted reviews or uploaded CSV files (`POST /api/analyze`)
    - Run the standalone rule engine in `scoring_rules.py`
    - Store batches, reviews, and analysis results in PostgreSQL via `db.py`
    - Provide endpoints to inspect or delete saved batches from PostgreSQL
"""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

import db
from scoring_rules import analyze_reviews

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
SAMPLE_CSV_PATH = BASE_DIR / "data" / "sample_reviews.csv"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB upload cap


def build_summary(results: list[dict[str, Any]]) -> dict[str, int]:
    """Count reviews in each verdict bucket for the Chart.js summary chart."""
    return {
        "total": len(results),
        "likely_genuine": sum(1 for r in results if r["verdict"] == "Likely Genuine"),
        "suspicious": sum(1 for r in results if r["verdict"] == "Suspicious"),
        "likely_fake": sum(1 for r in results if r["verdict"] == "Likely Fake"),
    }


def parse_pasted_text(
    raw_text: str,
    default_rating: Any = None,
    default_timestamp: Any = None,
) -> list[dict[str, Any]]:
    """
    Parse pasted review text into a list of review dicts.
    Supports:
        - Multiple reviews separated by a line containing '---'
        - Or one review per non-empty line
    """
    cleaned = raw_text.strip()
    if not cleaned:
        return []

    if "\n---" in cleaned or "---\n" in cleaned:
        chunks = [c.strip() for c in cleaned.split("---") if c.strip()]
    else:
        chunks = [line.strip() for line in cleaned.splitlines() if line.strip()]

    return [
        {
            "text": chunk,
            "rating": default_rating,
            "timestamp": default_timestamp,
        }
        for chunk in chunks
    ]


def parse_csv_stream(text_stream: io.StringIO) -> list[dict[str, Any]]:
    """
    Parse a CSV file containing at least a 'review' column (case-insensitive).
    Optionally reads 'rating' (or 'stars') and 'timestamp' (or 'date'/'created_at').
    """
    reader = csv.DictReader(text_stream)
    if not reader.fieldnames:
        raise ValueError("The uploaded CSV file is empty or missing a header row.")

    # Map lowercase stripped column names to their original header strings
    header_map = {col.strip().lower(): col for col in reader.fieldnames if col is not None}

    review_col = header_map.get("review") or header_map.get("review_text")
    if not review_col:
        raise ValueError("CSV file must include a 'review' column.")

    rating_col = header_map.get("rating") or header_map.get("stars")
    time_col = (
        header_map.get("timestamp")
        or header_map.get("created_at")
        or header_map.get("date")
    )

    parsed: list[dict[str, Any]] = []
    for row in reader:
        text = (row.get(review_col) or "").strip()
        if not text:
            continue
        parsed.append(
            {
                "text": text,
                "rating": row.get(rating_col) if rating_col else None,
                "timestamp": row.get(time_col) if time_col else None,
            }
        )

    if not parsed:
        raise ValueError("No non-empty reviews were found in the 'review' column.")

    return parsed


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """Render the main web interface."""
    return render_template("index.html")


@app.route("/api/health", methods=["GET"])
def health():
    """Check Flask and PostgreSQL status."""
    ok, message = db.check_db_connection()
    status_code = 200 if ok else 503
    return jsonify({"ok": ok, "database": message}), status_code


@app.route("/api/analyze", methods=["POST"])
def analyze_endpoint():
    """
    Analyze pasted reviews or an uploaded CSV file, store results in PostgreSQL,
    and return JSON results for display and Chart.js rendering.
    """
    compare_with_history = False
    source_type = "paste"
    source_label = "Pasted Reviews"
    raw_reviews: list[dict[str, Any]] = []

    try:
        # Case 1: Multipart CSV upload
        if "file" in request.files:
            uploaded = request.files["file"]
            if not uploaded or not uploaded.filename:
                return jsonify({"error": "Please choose a CSV file to upload."}), 400
            if not uploaded.filename.lower().endswith(".csv"):
                return jsonify({"error": "Only .csv files are supported."}), 400

            compare_with_history = request.form.get("compare_with_history", "false").lower() == "true"
            raw_bytes = uploaded.read()
            try:
                decoded = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                decoded = raw_bytes.decode("latin-1")

            raw_reviews = parse_csv_stream(io.StringIO(decoded))
            source_type = "csv"
            source_label = uploaded.filename

        # Case 2: JSON payload (structured list or raw pasted text)
        elif request.is_json:
            payload = request.get_json(silent=True) or {}
            compare_with_history = bool(payload.get("compare_with_history", False))

            if isinstance(payload.get("reviews"), list) and payload["reviews"]:
                raw_reviews = [
                    {
                        "text": str(item.get("text", "")).strip(),
                        "rating": item.get("rating"),
                        "timestamp": item.get("timestamp"),
                    }
                    for item in payload["reviews"]
                    if str(item.get("text", "")).strip()
                ]
            else:
                raw_text = str(payload.get("raw_text", ""))
                raw_reviews = parse_pasted_text(
                    raw_text,
                    default_rating=payload.get("rating"),
                    default_timestamp=payload.get("timestamp"),
                )

        # Case 3: Standard HTML form submission
        else:
            compare_with_history = request.form.get("compare_with_history", "false").lower() == "true"
            raw_text = request.form.get("raw_text", "")
            raw_reviews = parse_pasted_text(
                raw_text,
                default_rating=request.form.get("rating"),
                default_timestamp=request.form.get("timestamp"),
            )

    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    if not raw_reviews:
        return jsonify({"error": "Please enter at least one review or upload a CSV file."}), 400

    # Optional cross-batch check against reviews already saved in PostgreSQL
    reference_texts: list[str] | None = None
    try:
        if compare_with_history:
            reference_texts = db.get_recent_reference_texts(limit=200)
    except Exception as exc:
        return jsonify({"error": f"Database error while loading history: {exc}"}), 503

    analysis_results = analyze_reviews(
        raw_reviews,
        existing_reference_texts=reference_texts,
    )
    serialized_results = [r.to_dict() for r in analysis_results]

    try:
        batch = db.save_batch_and_results(
            source_type=source_type,
            source_label=source_label,
            results=analysis_results,
        )
    except Exception as exc:
        return jsonify(
            {
                "error": (
                    f"Could not save results to PostgreSQL: {exc}. "
                    "Verify your .env credentials and run init_db.py."
                )
            }
        ), 503

    return jsonify(
        {
            "batch": batch,
            "summary": build_summary(serialized_results),
            "results": serialized_results,
        }
    )


@app.route("/api/analyze-sample", methods=["POST"])
def analyze_sample_endpoint():
    """Load the built-in 20-review sample CSV, analyze it, and save to PostgreSQL."""
    if not SAMPLE_CSV_PATH.exists():
        return jsonify({"error": "Sample dataset file data/sample_reviews.csv not found."}), 404

    with SAMPLE_CSV_PATH.open("r", encoding="utf-8-sig") as f:
        raw_reviews = parse_csv_stream(f)

    analysis_results = analyze_reviews(raw_reviews)
    serialized_results = [r.to_dict() for r in analysis_results]

    try:
        batch = db.save_batch_and_results(
            source_type="sample",
            source_label="Sample Dataset (20 Reviews)",
            results=analysis_results,
        )
    except Exception as exc:
        return jsonify(
            {
                "error": (
                    f"Could not save sample analysis to PostgreSQL: {exc}. "
                    "Verify your .env credentials and run init_db.py."
                )
            }
        ), 503

    return jsonify(
        {
            "batch": batch,
            "summary": build_summary(serialized_results),
            "results": serialized_results,
        }
    )


@app.route("/api/batches", methods=["GET"])
def list_batches():
    """Return recent saved analysis batches from PostgreSQL."""
    try:
        batches = db.get_batches(limit=20)
        return jsonify({"batches": batches})
    except Exception as exc:
        return jsonify({"error": f"Database error: {exc}"}), 503


@app.route("/api/batches/<int:batch_id>", methods=["GET"])
def get_batch(batch_id: int):
    """Fetch a saved batch and all its analyzed reviews from PostgreSQL."""
    try:
        details = db.get_batch_details(batch_id)
    except Exception as exc:
        return jsonify({"error": f"Database error: {exc}"}), 503

    if not details:
        return jsonify({"error": f"Batch #{batch_id} not found."}), 404

    return jsonify(
        {
            "batch": details["batch"],
            "summary": build_summary(details["results"]),
            "results": details["results"],
        }
    )


@app.route("/api/batches/<int:batch_id>", methods=["DELETE"])
def remove_batch(batch_id: int):
    """Delete a saved batch from PostgreSQL."""
    try:
        deleted = db.delete_batch(batch_id)
    except Exception as exc:
        return jsonify({"error": f"Database error: {exc}"}), 503

    if not deleted:
        return jsonify({"error": f"Batch #{batch_id} not found."}), 404

    return jsonify({"deleted": True, "batch_id": batch_id})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "true").lower() == "true"
    app.run(host="127.0.0.1", port=port, debug=debug)
