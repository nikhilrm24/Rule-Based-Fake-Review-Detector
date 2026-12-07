-- PostgreSQL Schema for the Fake Review Detector
-- Stores analysis batches (upload/paste sessions), individual reviews, and their rule-based results.

CREATE TABLE IF NOT EXISTS analysis_batches (
    id SERIAL PRIMARY KEY,
    source_type VARCHAR(20) NOT NULL CHECK (source_type IN ('paste', 'csv', 'sample')),
    source_label VARCHAR(255) NOT NULL DEFAULT 'Manual Submission',
    total_reviews INTEGER NOT NULL DEFAULT 0,
    genuine_count INTEGER NOT NULL DEFAULT 0,
    suspicious_count INTEGER NOT NULL DEFAULT 0,
    fake_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reviews (
    id SERIAL PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES analysis_batches(id) ON DELETE CASCADE,
    review_text TEXT NOT NULL,
    rating SMALLINT CHECK (rating IS NULL OR (rating >= 1 AND rating <= 5)),
    review_timestamp TIMESTAMPTZ NULL,
    suspicion_score INTEGER NOT NULL CHECK (suspicion_score >= 0 AND suspicion_score <= 100),
    verdict VARCHAR(30) NOT NULL CHECK (verdict IN ('Likely Genuine', 'Suspicious', 'Likely Fake')),
    triggered_rules JSONB NOT NULL DEFAULT '[]'::jsonb,
    explanation TEXT NOT NULL,
    analyzed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Indexes to speed up fetching reviews by batch and filtering by verdict/score
CREATE INDEX IF NOT EXISTS idx_reviews_batch_id ON reviews(batch_id);
CREATE INDEX IF NOT EXISTS idx_reviews_verdict ON reviews(verdict);
CREATE INDEX IF NOT EXISTS idx_reviews_analyzed_at ON reviews(analyzed_at DESC);
