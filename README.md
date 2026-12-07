# Fake Review Detector (Flask + PostgreSQL + Chart.js)

A web application that analyzes product reviews—either pasted directly or uploaded via CSV—using transparent, rule-based heuristics to compute a **0–100 suspicion score**, highlight triggered rules with plain-language explanations, store results in **PostgreSQL**, and visualize the verdict breakdown with **Chart.js**.

> **Important Disclaimer:**  
> This application flags *suspicious patterns* using simple, deterministic rules. A high suspicion score indicates anomalies worth manual inspection—it **does not prove** that a review is fake.

---

## Features

- **Flexible Input:** Paste one or more reviews in the web form (with optional rating & timestamp) or upload a `.csv` file containing a `review` column (plus optional `rating` and `timestamp` columns).
- **Standalone Rule Engine (`scoring_rules.py`):** All scoring weights, thresholds, and detection rules live in one pure-Python module so they are easy to read, test, and explain in a viva.
- **PostgreSQL Persistence:** Every analysis batch and individual review result is saved in PostgreSQL (`analysis_batches` and `reviews` tables), with a history panel to reload or delete past batches.
- **Interactive Visualization:** Uses **Chart.js** to render a doughnut chart of **Likely Genuine**, **Suspicious**, and **Likely Fake** counts alongside filterable review cards.
- **Built-in 20-Review Sample Dataset:** Includes 20 original reviews (`data/sample_reviews.csv`) mixing genuine feedback and synthetic suspicious/fake patterns for one-click testing.

---

## Project Structure

```text
cyber/
├── app.py                     # Flask routes and CSV/JSON request handling
├── db.py                      # PostgreSQL connection and query helpers
├── init_db.py                 # Creates DB (if missing) and applies schema.sql
├── schema.sql                 # PostgreSQL table and index definitions
├── scoring_rules.py           # All 5 scoring rules, weights, and explanations
├── requirements.txt           # Python dependencies
├── .env.example               # Environment configuration template
├── data/
│   └── sample_reviews.csv     # 20 original sample reviews (genuine + fake mix)
├── templates/
│   └── index.html             # Frontend HTML + Chart.js integration
├── static/
│   ├── styles.css             # Styling for cards, badges, and layout
│   └── app.js                 # Frontend logic, API calls, Chart.js rendering
└── tests/
    └── test_scoring_and_app.py # Unit and integration tests
```

---

## How the Scoring Works (`scoring_rules.py`)

Each review starts at **0** and accumulates points for each triggered heuristic, capped at **100**:

| Rule | Trigger Condition | Weight | Why It Matters |
| :--- | :--- | :---: | :--- |
| **1. Repeated Words / Phrases** | Shares a meaningful 3-word phrase across 2+ reviews in the batch (ignoring common stopwords), OR repeats the same meaningful keyword 3+ times inside one review. | **+25** | Paid spam campaigns often reuse template sentences or stuff keywords. |
| **2. Very Short Generic Text** | Fewer than **5 words** (e.g., `"Good product"`, `"Works fine"`). | **+30** | Bulk bot reviews frequently leave minimal praise with no real product details. |
| **3. Excessive Superlatives** | Contains **2+ superlative words/phrases** (e.g., `"best ever"`, `"amazing"`, `"incredible"`, `"must buy"`, `"flawless"`), or **1+ superlative with 3+ exclamation marks**. | **+25** | Artificial promotional reviews tend to rely on exaggerated hype rather than balanced details. |
| **4. 5-Star Burst Cluster** | A **5-star** review posted inside a **60-minute sliding window** containing **3 or more** 5-star reviews. | **+30** | Coordinated review bombing often creates sudden spikes of 5-star ratings in a short time window. |
| **5. Near-Exact Copy (`difflib`)** | Uses Python's `difflib.SequenceMatcher` on normalized text and finds **>= 80% similarity** to another review. | **+40** | Copy-pasted or slightly tweaked duplicate reviews strongly suggest automation or template reuse. |

### Verdict Buckets

- **0 – 24:** `Likely Genuine`
- **25 – 59:** `Suspicious`
- **60 – 100:** `Likely Fake`

---

## PostgreSQL Database Schema (`schema.sql`)

The database uses two linked tables in a one-to-many relationship:

1. **`analysis_batches`** — stores one row per user submission (`paste`, `csv`, or `sample`):
   - `id` (`SERIAL PRIMARY KEY`): Unique batch ID.
   - `source_type` (`VARCHAR(20)`): `'paste'`, `'csv'`, or `'sample'`.
   - `source_label` (`VARCHAR(255)`): File name or label shown in the history panel.
   - `total_reviews`, `genuine_count`, `suspicious_count`, `fake_count` (`INTEGER`): Precomputed summary counts for quick history display.
   - `created_at` (`TIMESTAMPTZ`): Timestamp when the batch was analyzed.

2. **`reviews`** — stores one row per analyzed review, linked to `analysis_batches(id)`:
   - `id` (`SERIAL PRIMARY KEY`): Unique review row ID.
   - `batch_id` (`INTEGER REFERENCES analysis_batches(id) ON DELETE CASCADE`): Foreign key linking each review to its batch (deleting a batch removes its reviews automatically).
   - `review_text` (`TEXT`): The original review text.
   - `rating` (`SMALLINT`, optional): Star rating `1..5` if supplied.
   - `review_timestamp` (`TIMESTAMPTZ`, optional): Review post time if supplied.
   - `suspicion_score` (`INTEGER`): Computed score constrained to `0..100`.
   - `verdict` (`VARCHAR(30)`): `'Likely Genuine'`, `'Suspicious'`, or `'Likely Fake'`.
   - `triggered_rules` (`JSONB`): JSON array of triggered rule names (e.g., `["Excessive Superlatives", "5-Star Burst Cluster"]`).
   - `explanation` (`TEXT`): Plain-language explanation generated by `scoring_rules.py`.
   - `analyzed_at` (`TIMESTAMPTZ`): Timestamp when the row was saved.

Indexes on `batch_id`, `verdict`, and `analyzed_at` speed up loading batch details and filtering.

---

## Setup & Running Locally

### 1. Install Python Dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure PostgreSQL Credentials
Copy `.env.example` to `.env` and set your PostgreSQL port and password (note: on this machine PostgreSQL 18 listens on port `5433`; standard installs often use `5432`):
```env
DB_HOST=127.0.0.1
DB_PORT=5433
DB_NAME=fake_review_detector
DB_USER=postgres
DB_PASSWORD=your_postgres_password
```

### 3. Create Database & Tables
```bash
python init_db.py
```

### 4. Start the Flask App
```bash
python app.py
```
Open `http://127.0.0.1:5000` in your browser and click **Test Sample 20 Reviews** (or paste/upload your own reviews).

### 5. Run Automated Tests
```bash
pytest -v
```
