"""
scoring_rules.py
----------------
Standalone rule-based fake review scoring module.

All detection heuristics, thresholds, and weights live in this single file so
they are transparent, easy to unit-test, and straightforward to explain in a viva.

IMPORTANT DISCLAIMER:
    This module flags *suspicious patterns* using simple heuristics.
    A high score indicates anomalies worth human inspection—it does NOT prove
    that a review is fake.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import difflib
import re
from typing import Any


# ---------------------------------------------------------------------------
# Tunable Scoring Configuration (0 - 100 scale)
# ---------------------------------------------------------------------------

RULE_WEIGHTS: dict[str, int] = {
    "repeated_phrases": 25,
    "short_generic": 30,
    "excessive_superlatives": 25,
    "five_star_cluster": 30,
    "near_duplicate": 40,
}

RULE_LABELS: dict[str, str] = {
    "repeated_phrases": "Repeated Words / Phrases",
    "short_generic": "Very Short Generic Text (< 5 words)",
    "excessive_superlatives": "Excessive Superlatives",
    "five_star_cluster": "5-Star Burst Cluster",
    "near_duplicate": "Near-Exact Copy (difflib)",
}

# Classification thresholds
SUSPICIOUS_THRESHOLD = 25  # 25 - 59 => "Suspicious"
FAKE_THRESHOLD = 60        # 60 - 100 => "Likely Fake"

# Rule thresholds
SHORT_WORD_LIMIT = 5               # Under 5 words triggers short_generic
MIN_REPEATED_NGRAM_WORDS = 3       # Check 3-word phrases across reviews
SIMILARITY_THRESHOLD = 0.80        # 80% difflib similarity triggers near_duplicate
TIME_CLUSTER_WINDOW_MINUTES = 60   # Sliding time window in minutes
TIME_CLUSTER_MIN_REVIEWS = 3       # Minimum 5-star reviews in window to flag a burst

# Common English stopwords ignored when checking meaningful repeated phrases
STOPWORDS: set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "he", "i", "in", "is", "it", "its", "my", "not", "of",
    "on", "or", "our", "she", "so", "that", "the", "their", "them", "they",
    "this", "to", "very", "was", "we", "were", "with", "you", "your",
}

# Superlative phrases and single-word hyperbole often seen in promotional/fake reviews
SUPERLATIVE_PHRASES: tuple[str, ...] = (
    "best ever",
    "best product ever",
    "must buy",
    "life changing",
    "mind blowing",
    "second to none",
    "worth every penny",
    "beyond expectations",
    "100% recommend",
    "ten out of ten",
    "10/10",
    "nothing compares",
    "cannot live without",
    "can't live without",
)

SUPERLATIVE_WORDS: tuple[str, ...] = (
    "amazing",
    "incredible",
    "unbelievable",
    "flawless",
    "phenomenal",
    "extraordinary",
    "fantastic",
    "awesome",
    "perfect",
    "greatest",
    "marvelous",
    "spectacular",
    "wonderful",
    "outstanding",
    "superb",
    "miracle",
    "revolutionary",
    "unmatched",
    "perfection",
)


@dataclass
class ReviewInput:
    """Normalized input structure for a single review to analyze."""

    text: str
    rating: int | None = None
    timestamp: datetime | None = None
    source_index: int = 0


@dataclass
class AnalysisResult:
    """Output of the rule engine for a single review."""

    review_text: str
    rating: int | None
    timestamp: str | None
    suspicion_score: int
    verdict: str
    triggered_rules: list[str] = field(default_factory=list)
    rule_details: dict[str, str] = field(default_factory=dict)
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Convert result into a JSON-serializable dictionary."""
        return {
            "review_text": self.review_text,
            "rating": self.rating,
            "timestamp": self.timestamp,
            "suspicion_score": self.suspicion_score,
            "verdict": self.verdict,
            "triggered_rules": self.triggered_rules,
            "rule_details": self.rule_details,
            "explanation": self.explanation,
        }


# ---------------------------------------------------------------------------
# Text & Timestamp Helpers
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    """Lowercase text and collapse whitespace/punctuation for fair comparison."""
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def tokenize_words(text: str) -> list[str]:
    """Extract alphanumeric word tokens from text."""
    return re.findall(r"[a-zA-Z0-9']+", text.lower())


def parse_timestamp(value: Any) -> datetime | None:
    """
    Best-effort timestamp parser for CSV or form inputs.
    Supports ISO-8601 strings and common 'YYYY-MM-DD HH:MM(:SS)' formats.
    Returns None if empty or unparseable.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    raw = str(value).strip()
    if not raw:
        return None

    # Handle trailing 'Z' in ISO timestamps
    iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(iso_candidate)
        # Strip timezone info so naive/aware batch comparisons remain consistent
        return parsed.replace(tzinfo=None)
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%d-%m-%Y %H:%M",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def parse_rating(value: Any) -> int | None:
    """Parse star rating (1..5) safely; return None if missing or invalid."""
    if value is None or str(value).strip() == "":
        return None
    try:
        num = int(float(str(value).strip()))
        return num if 1 <= num <= 5 else None
    except ValueError:
        return None


def classify_score(score: int) -> str:
    """Map numeric suspicion score (0-100) to one of three verdict buckets."""
    if score >= FAKE_THRESHOLD:
        return "Likely Fake"
    if score >= SUSPICIOUS_THRESHOLD:
        return "Suspicious"
    return "Likely Genuine"


# ---------------------------------------------------------------------------
# Individual Rule Evaluators
# ---------------------------------------------------------------------------

def check_short_generic(text: str) -> tuple[bool, str]:
    """
    Rule 2: Flag very short reviews under 5 words (e.g., 'Good product').
    Very short reviews rarely explain real pros/cons and are common in bulk spam.
    """
    words = tokenize_words(text)
    count = len(words)
    if count < SHORT_WORD_LIMIT:
        word_label = "word" if count == 1 else "words"
        return True, (
            f"Contains only {count} {word_label} (under {SHORT_WORD_LIMIT} words), "
            "offering little or no specific product detail."
        )
    return False, ""


def check_excessive_superlatives(text: str) -> tuple[bool, str]:
    """
    Rule 3: Detect excessive promotional superlatives ('best ever', 'amazing', etc.).
    Triggers when at least 2 superlative hits appear, or 1 superlative appears
    alongside heavy exclamation emphasis (3+ '!').
    """
    lowered = text.lower()
    found: list[str] = []

    for phrase in SUPERLATIVE_PHRASES:
        pattern = r"\b" + re.escape(phrase) + r"\b"
        matches = re.findall(pattern, lowered)
        if matches:
            found.extend([phrase] * len(matches))

    for word in SUPERLATIVE_WORDS:
        pattern = r"\b" + re.escape(word) + r"\b"
        matches = re.findall(pattern, lowered)
        if matches:
            found.extend([word] * len(matches))

    exclamation_count = text.count("!")
    hit_count = len(found)

    # Deduplicate while preserving order for readable explanation
    unique_hits = list(dict.fromkeys(found))

    if hit_count >= 2 or (hit_count >= 1 and exclamation_count >= 3):
        sample = ", ".join(f"'{item}'" for item in unique_hits[:5])
        extra = f" and {exclamation_count} exclamation marks" if exclamation_count >= 3 else ""
        return True, (
            f"Uses excessive promotional language ({hit_count} superlative match(es): "
            f"{sample}{extra})."
        )
    return False, ""


def find_repeated_phrases_across_reviews(
    reviews: list[ReviewInput],
    reference_texts: list[str] | None = None,
) -> dict[int, str]:
    """
    Rule 1: Detect repeated 3-word phrases across multiple reviews AND obvious
    word/phrase stuffing within a single review.

    Returns a mapping: {review_index: plain_language_reason}.
    """
    ngram_to_review_indices: dict[str, set[int]] = defaultdict(set)
    review_ngrams: list[set[str]] = []

    for idx, rev in enumerate(reviews):
        tokens = normalize_text(rev.text).split()
        ngrams_in_rev: set[str] = set()
        if len(tokens) >= MIN_REPEATED_NGRAM_WORDS:
            for i in range(len(tokens) - MIN_REPEATED_NGRAM_WORDS + 1):
                gram_tokens = tokens[i : i + MIN_REPEATED_NGRAM_WORDS]
                # Require at least 2 meaningful (non-stopword) tokens in the phrase
                # so common grammar fragments like 'it is a' are ignored.
                non_stop = [t for t in gram_tokens if t not in STOPWORDS and len(t) > 2]
                if len(non_stop) >= 2:
                    gram = " ".join(gram_tokens)
                    ngrams_in_rev.add(gram)
                    ngram_to_review_indices[gram].add(idx)
        review_ngrams.append(ngrams_in_rev)

    # Also compare against previously stored reference reviews (if provided)
    reference_ngrams: set[str] = set()
    if reference_texts:
        for ref in reference_texts:
            tokens = normalize_text(ref).split()
            for i in range(len(tokens) - MIN_REPEATED_NGRAM_WORDS + 1):
                gram_tokens = tokens[i : i + MIN_REPEATED_NGRAM_WORDS]
                non_stop = [t for t in gram_tokens if t not in STOPWORDS and len(t) > 2]
                if len(non_stop) >= 2:
                    reference_ngrams.add(" ".join(gram_tokens))

    flagged: dict[int, str] = {}
    for idx, rev in enumerate(reviews):
        shared_phrases = [
            gram
            for gram in sorted(review_ngrams[idx])
            if len(ngram_to_review_indices[gram]) >= 2 or gram in reference_ngrams
        ]

        # Also check within-review word stuffing (same meaningful word repeated >= 3 times)
        meaningful_words = [
            w for w in tokenize_words(rev.text) if w not in STOPWORDS and len(w) >= 4
        ]
        word_counts = Counter(meaningful_words)
        stuffed_words = [w for w, cnt in word_counts.items() if cnt >= 3]

        reasons: list[str] = []
        if shared_phrases:
            preview = ", ".join(f"'{p}'" for p in shared_phrases[:3])
            reasons.append(f"shares repeated phrase(s) across reviews ({preview})")
        if stuffed_words:
            preview_w = ", ".join(f"'{w}' ({word_counts[w]}x)" for w in stuffed_words[:3])
            reasons.append(f"repeats the same keyword excessively within the review ({preview_w})")

        if reasons:
            flagged[idx] = "Text " + " and ".join(reasons) + "."

    return flagged


def find_five_star_clusters(reviews: list[ReviewInput]) -> dict[int, str]:
    """
    Rule 4: Detect sudden bursts of 5-star reviews within a short sliding time window.

    Any 5-star review that sits inside a window of TIME_CLUSTER_WINDOW_MINUTES
    containing at least TIME_CLUSTER_MIN_REVIEWS five-star reviews is flagged.
    """
    five_star_items: list[tuple[int, datetime]] = [
        (idx, rev.timestamp)
        for idx, rev in enumerate(reviews)
        if rev.rating == 5 and rev.timestamp is not None
    ]

    if len(five_star_items) < TIME_CLUSTER_MIN_REVIEWS:
        return {}

    five_star_items.sort(key=lambda item: item[1])
    window = timedelta(minutes=TIME_CLUSTER_WINDOW_MINUTES)

    flagged: dict[int, str] = {}
    n = len(five_star_items)

    for left in range(n):
        start_time = five_star_items[left][1]
        cluster_members: list[tuple[int, datetime]] = []
        for right in range(left, n):
            if five_star_items[right][1] - start_time <= window:
                cluster_members.append(five_star_items[right])
            else:
                break

        if len(cluster_members) >= TIME_CLUSTER_MIN_REVIEWS:
            window_start_str = cluster_members[0][1].strftime("%Y-%m-%d %H:%M")
            window_end_str = cluster_members[-1][1].strftime("%Y-%m-%d %H:%M")
            msg = (
                f"Part of a sudden cluster of {len(cluster_members)} five-star reviews "
                f"posted within {TIME_CLUSTER_WINDOW_MINUTES} minutes "
                f"({window_start_str} to {window_end_str})."
            )
            for member_idx, _ in cluster_members:
                # Keep the largest cluster explanation if a review overlaps multiple windows
                if member_idx not in flagged:
                    flagged[member_idx] = msg

    return flagged


def find_near_duplicates(
    reviews: list[ReviewInput],
    reference_texts: list[str] | None = None,
) -> dict[int, str]:
    """
    Rule 5: Use Python's difflib.SequenceMatcher to find reviews that copy another
    review's text almost verbatim (similarity >= SIMILARITY_THRESHOLD).
    """
    normalized_batch = [normalize_text(r.text) for r in reviews]
    normalized_refs = [normalize_text(t) for t in (reference_texts or []) if normalize_text(t)]

    flagged: dict[int, str] = {}

    for i, text_a in enumerate(normalized_batch):
        if not text_a:
            continue

        best_ratio = 0.0
        best_match_desc = ""

        # Compare against other reviews in the current submission
        for j, text_b in enumerate(normalized_batch):
            if i == j or not text_b:
                continue
            ratio = difflib.SequenceMatcher(None, text_a, text_b).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                snippet = reviews[j].text.strip()[:55]
                if len(reviews[j].text.strip()) > 55:
                    snippet += "..."
                best_match_desc = f"Review #{j + 1} ('{snippet}')"

        # Also compare against existing stored reviews (avoid exact self-comparison
        # only when reference texts came from prior batches)
        for ref_norm, ref_raw in zip(normalized_refs, reference_texts or []):
            ratio = difflib.SequenceMatcher(None, text_a, ref_norm).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                snippet = ref_raw.strip()[:55]
                if len(ref_raw.strip()) > 55:
                    snippet += "..."
                best_match_desc = f"a previously stored review ('{snippet}')"

        if best_ratio >= SIMILARITY_THRESHOLD:
            pct = round(best_ratio * 100)
            flagged[i] = (
                f"{pct}% text similarity (via difflib) to {best_match_desc}."
            )

    return flagged


# ---------------------------------------------------------------------------
# Public Batch Analysis Entry Point
# ---------------------------------------------------------------------------

def analyze_reviews(
    raw_reviews: list[dict[str, Any]],
    existing_reference_texts: list[str] | None = None,
) -> list[AnalysisResult]:
    """
    Analyze a list of review dicts:
        [{"text": "...", "rating": 5, "timestamp": "2026-11-10 14:05"}, ...]

    Returns a list of AnalysisResult objects in the same order.
    """
    parsed_inputs: list[ReviewInput] = []
    for idx, item in enumerate(raw_reviews):
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        parsed_inputs.append(
            ReviewInput(
                text=text,
                rating=parse_rating(item.get("rating")),
                timestamp=parse_timestamp(item.get("timestamp")),
                source_index=idx,
            )
        )

    if not parsed_inputs:
        return []

    # Batch-level rules (need full list context)
    repeated_hits = find_repeated_phrases_across_reviews(
        parsed_inputs, reference_texts=existing_reference_texts
    )
    cluster_hits = find_five_star_clusters(parsed_inputs)
    duplicate_hits = find_near_duplicates(
        parsed_inputs, reference_texts=existing_reference_texts
    )

    results: list[AnalysisResult] = []
    for idx, rev in enumerate(parsed_inputs):
        score = 0
        triggered: list[str] = []
        details: dict[str, str] = {}

        # Rule 1: Repeated words / phrases across reviews
        if idx in repeated_hits:
            score += RULE_WEIGHTS["repeated_phrases"]
            label = RULE_LABELS["repeated_phrases"]
            triggered.append(label)
            details[label] = repeated_hits[idx]

        # Rule 2: Very short generic text (< 5 words)
        is_short, short_reason = check_short_generic(rev.text)
        if is_short:
            score += RULE_WEIGHTS["short_generic"]
            label = RULE_LABELS["short_generic"]
            triggered.append(label)
            details[label] = short_reason

        # Rule 3: Excessive superlatives
        is_super, super_reason = check_excessive_superlatives(rev.text)
        if is_super:
            score += RULE_WEIGHTS["excessive_superlatives"]
            label = RULE_LABELS["excessive_superlatives"]
            triggered.append(label)
            details[label] = super_reason

        # Rule 4: Sudden cluster of 5-star reviews
        if idx in cluster_hits:
            score += RULE_WEIGHTS["five_star_cluster"]
            label = RULE_LABELS["five_star_cluster"]
            triggered.append(label)
            details[label] = cluster_hits[idx]

        # Rule 5: Near-exact duplicate using difflib
        if idx in duplicate_hits:
            score += RULE_WEIGHTS["near_duplicate"]
            label = RULE_LABELS["near_duplicate"]
            triggered.append(label)
            details[label] = duplicate_hits[idx]

        final_score = min(100, score)
        verdict = classify_score(final_score)

        if triggered:
            explanation_parts = [f"{name}: {details[name]}" for name in triggered]
            explanation = (
                f"Flagged as {verdict} (score {final_score}/100). "
                + " ".join(explanation_parts)
            )
        else:
            explanation = (
                "No suspicious patterns triggered (score 0/100). "
                "The review contains specific text without detected duplication, "
                "excessive superlatives, or burst anomalies."
            )

        results.append(
            AnalysisResult(
                review_text=rev.text,
                rating=rev.rating,
                timestamp=rev.timestamp.strftime("%Y-%m-%d %H:%M:%S") if rev.timestamp else None,
                suspicion_score=final_score,
                verdict=verdict,
                triggered_rules=triggered,
                rule_details=details,
                explanation=explanation,
            )
        )

    return results
