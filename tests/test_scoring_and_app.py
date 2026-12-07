"""
tests/test_scoring_and_app.py
-----------------------------
Unit and integration tests for `scoring_rules.py` and Flask routes in `app.py`.
Database calls in Flask route tests are monkeypatched so the test suite can verify
API behavior even before PostgreSQL credentials are configured.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
import sys

# Ensure project root is importable when running pytest
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as flask_app
import scoring_rules


def test_genuine_detailed_review_scores_zero():
    results = scoring_rules.analyze_reviews(
        [
            {
                "text": (
                    "I bought this desk lamp for evening study sessions and the warm "
                    "dimmer setting is easy on the eyes, though the USB cable could be longer."
                ),
                "rating": 4,
                "timestamp": "2026-11-01 09:15:00",
            }
        ]
    )
    assert len(results) == 1
    assert results[0].suspicion_score == 0
    assert results[0].verdict == "Likely Genuine"
    assert results[0].triggered_rules == []


def test_short_generic_review_rule():
    results = scoring_rules.analyze_reviews([{"text": "Good product"}])
    assert results[0].suspicion_score == scoring_rules.RULE_WEIGHTS["short_generic"]
    assert results[0].verdict == "Suspicious"
    assert scoring_rules.RULE_LABELS["short_generic"] in results[0].triggered_rules


def test_excessive_superlatives_rule():
    results = scoring_rules.analyze_reviews(
        [
            {
                "text": "This charger is truly amazing, totally incredible, and flawless! Best ever!",
                "rating": 5,
            }
        ]
    )
    assert scoring_rules.RULE_LABELS["excessive_superlatives"] in results[0].triggered_rules
    assert results[0].suspicion_score >= 25


def test_repeated_phrases_across_reviews():
    results = scoring_rules.analyze_reviews(
        [
            {"text": "I received the speaker today and it must buy right now for every desk setup."},
            {"text": "Solid speaker overall and you must buy right now for your home office."},
        ]
    )
    label = scoring_rules.RULE_LABELS["repeated_phrases"]
    assert label in results[0].triggered_rules
    assert label in results[1].triggered_rules


def test_five_star_cluster_rule():
    results = scoring_rules.analyze_reviews(
        [
            {"text": "Works nicely with my tablet and charges reliably overnight.", "rating": 5, "timestamp": "2026-11-12 19:00:00"},
            {"text": "Solid build quality and the matte finish resists fingerprints well.", "rating": 5, "timestamp": "2026-11-12 19:10:00"},
            {"text": "Arrived intact with protective foam around all four corners.", "rating": 5, "timestamp": "2026-11-12 19:20:00"},
            {"text": "Sturdy stand for my reading tablet at my desk.", "rating": 5, "timestamp": "2026-11-14 08:00:00"},
        ]
    )
    label = scoring_rules.RULE_LABELS["five_star_cluster"]
    assert label in results[0].triggered_rules
    assert label in results[1].triggered_rules
    assert label in results[2].triggered_rules
    assert label not in results[3].triggered_rules


def test_near_duplicate_difflib_rule():
    results = scoring_rules.analyze_reviews(
        [
            {"text": "Best product ever! Truly amazing quality, must buy right now for everyone!!"},
            {"text": "Best product ever! Truly amazing quality, must buy right now for everyone!"},
        ]
    )
    label = scoring_rules.RULE_LABELS["near_duplicate"]
    assert label in results[0].triggered_rules
    assert label in results[1].triggered_rules
    assert results[0].verdict == "Likely Fake"


def test_sample_dataset_has_20_reviews_and_mixed_verdicts():
    sample_path = ROOT / "data" / "sample_reviews.csv"
    with sample_path.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 20
    parsed = [
        {"text": r["review"], "rating": r["rating"], "timestamp": r["timestamp"]}
        for r in rows
    ]
    results = scoring_rules.analyze_reviews(parsed)
    assert len(results) == 20

    verdicts = {r.verdict for r in results}
    assert "Likely Genuine" in verdicts
    assert "Suspicious" in verdicts
    assert "Likely Fake" in verdicts


def test_flask_analyze_and_csv_routes(monkeypatch):
    # Mock DB persistence so route logic can be verified cleanly
    monkeypatch.setattr(
        flask_app.db,
        "save_batch_and_results",
        lambda source_type, source_label, results: {
            "id": 1,
            "source_type": source_type,
            "source_label": source_label,
            "total_reviews": len(results),
            "genuine_count": sum(1 for r in results if r.verdict == "Likely Genuine"),
            "suspicious_count": sum(1 for r in results if r.verdict == "Suspicious"),
            "fake_count": sum(1 for r in results if r.verdict == "Likely Fake"),
            "created_at": "2026-12-07T14:00:00+00:00",
        },
    )

    client = flask_app.app.test_client()

    # 1. Pasted reviews JSON request
    resp = client.post(
        "/api/analyze",
        json={"raw_text": "Good product\nThe aluminum hinge feels sturdy after a month of travel."},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["summary"]["total"] == 2
    assert data["results"][0]["verdict"] == "Suspicious"
    assert data["results"][1]["verdict"] == "Likely Genuine"

    # 2. CSV upload missing 'review' column returns 400
    bad_csv = io.BytesIO(b"comment,rating\nNice,5\n")
    bad_resp = client.post(
        "/api/analyze",
        data={"file": (bad_csv, "bad.csv")},
        content_type="multipart/form-data",
    )
    assert bad_resp.status_code == 400

    # 3. Valid CSV upload returns 200
    good_csv = io.BytesIO(b"review,rating,timestamp\nGood product,5,2026-11-12 19:00:00\n")
    good_resp = client.post(
        "/api/analyze",
        data={"file": (good_csv, "reviews.csv")},
        content_type="multipart/form-data",
    )
    assert good_resp.status_code == 200
    assert good_resp.get_json()["batch"]["source_type"] == "csv"
