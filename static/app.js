// Frontend controller for Fake Review Detector
// Handles tab switching, form/CSV submissions, Chart.js rendering, filtering, and PostgreSQL history.

let verdictChart = null;
let currentResults = [];
let currentFilter = "all";

const dbStatusBadge = document.getElementById("dbStatusBadge");
const tabPaste = document.getElementById("tabPaste");
const tabCsv = document.getElementById("tabCsv");
const pasteForm = document.getElementById("pasteForm");
const csvForm = document.getElementById("csvForm");
const runSampleBtn = document.getElementById("runSampleBtn");
const errorBox = document.getElementById("errorBox");
const loadingBox = document.getElementById("loadingBox");
const resultsSection = document.getElementById("resultsSection");
const reviewsList = document.getElementById("reviewsList");
const historyList = document.getElementById("historyList");
const refreshHistoryBtn = document.getElementById("refreshHistoryBtn");

// ---------------------------------------------------------------------------
// Tab Switching
// ---------------------------------------------------------------------------
function activateTab(mode) {
    const isPaste = mode === "paste";
    tabPaste.classList.toggle("active", isPaste);
    tabCsv.classList.toggle("active", !isPaste);
    tabPaste.setAttribute("aria-selected", String(isPaste));
    tabCsv.setAttribute("aria-selected", String(!isPaste));
    pasteForm.classList.toggle("active", isPaste);
    csvForm.classList.toggle("active", !isPaste);
    hideError();
}

tabPaste.addEventListener("click", () => activateTab("paste"));
tabCsv.addEventListener("click", () => activateTab("csv"));

// ---------------------------------------------------------------------------
// UI Feedback Helpers
// ---------------------------------------------------------------------------
function showError(msg) {
    errorBox.textContent = msg;
    errorBox.classList.remove("hidden");
}

function hideError() {
    errorBox.textContent = "";
    errorBox.classList.add("hidden");
}

function setLoading(isLoading) {
    loadingBox.classList.toggle("hidden", !isLoading);
}

function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}

// ---------------------------------------------------------------------------
// Health & History (PostgreSQL)
// ---------------------------------------------------------------------------
async function checkHealth() {
    try {
        const res = await fetch("/api/health");
        const data = await res.json();
        if (res.ok && data.ok) {
            dbStatusBadge.textContent = "PostgreSQL Connected";
            dbStatusBadge.className = "status-badge status-ok";
        } else {
            dbStatusBadge.textContent = "PostgreSQL Not Ready";
            dbStatusBadge.className = "status-badge status-error";
            dbStatusBadge.title = data.database || "Check .env and init_db.py";
        }
    } catch {
        dbStatusBadge.textContent = "Server Unreachable";
        dbStatusBadge.className = "status-badge status-error";
    }
}

async function loadHistory() {
    try {
        const res = await fetch("/api/batches");
        const data = await res.json();
        if (!res.ok) {
            historyList.innerHTML = `<p class="muted">${escapeHtml(data.error || "Unable to load history.")}</p>`;
            return;
        }

        const batches = data.batches || [];
        if (batches.length === 0) {
            historyList.innerHTML = `<p class="muted">No saved analyses yet. Analyze reviews or test the 20-review sample dataset above.</p>`;
            return;
        }

        historyList.innerHTML = batches
            .map((b) => {
                const when = new Date(b.created_at).toLocaleString();
                return `
                    <div class="history-row">
                        <div class="history-info">
                            <strong>#${b.id} — ${escapeHtml(b.source_label)}</strong>
                            <span class="muted">(${escapeHtml(b.source_type)} &bull; ${when})</span>
                            <br>
                            <span class="muted">
                                Total: ${b.total_reviews} |
                                Genuine: ${b.genuine_count} |
                                Suspicious: ${b.suspicious_count} |
                                Likely Fake: ${b.fake_count}
                            </span>
                        </div>
                        <div class="history-actions">
                            <button type="button" class="btn btn-small" onclick="loadBatch(${b.id})">View</button>
                            <button type="button" class="btn-danger-small" onclick="deleteBatch(${b.id})">Delete</button>
                        </div>
                    </div>
                `;
            })
            .join("");
    } catch {
        historyList.innerHTML = `<p class="muted">Could not fetch saved batches.</p>`;
    }
}

window.loadBatch = async function (batchId) {
    hideError();
    setLoading(true);
    try {
        const res = await fetch(`/api/batches/${batchId}`);
        const data = await res.json();
        if (!res.ok) {
            showError(data.error || "Could not load batch.");
            return;
        }
        renderAnalysis(data);
        resultsSection.scrollIntoView({ behavior: "smooth" });
    } catch {
        showError("Network error while loading batch.");
    } finally {
        setLoading(false);
    }
};

window.deleteBatch = async function (batchId) {
    try {
        const res = await fetch(`/api/batches/${batchId}`, { method: "DELETE" });
        if (res.ok) {
            await loadHistory();
        }
    } catch {
        showError("Could not delete batch.");
    }
};

// ---------------------------------------------------------------------------
// Chart.js Summary Chart & Results Rendering
// ---------------------------------------------------------------------------
function renderChart(summary) {
    const ctx = document.getElementById("verdictChart").getContext("2d");
    const counts = [summary.likely_genuine, summary.suspicious, summary.likely_fake];

    if (verdictChart) {
        verdictChart.destroy();
    }

    verdictChart = new Chart(ctx, {
        type: "doughnut",
        data: {
            labels: ["Likely Genuine", "Suspicious", "Likely Fake"],
            datasets: [
                {
                    data: counts,
                    backgroundColor: ["#16a34a", "#f59e0b", "#dc2626"],
                    borderColor: "#ffffff",
                    borderWidth: 2,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    position: "bottom",
                },
                tooltip: {
                    callbacks: {
                        label: (context) => {
                            const value = context.parsed;
                            const total = summary.total || 1;
                            const pct = Math.round((value / total) * 100);
                            return `${context.label}: ${value} (${pct}%)`;
                        },
                    },
                },
            },
        },
    });
}

function verdictStyle(verdict) {
    if (verdict === "Likely Fake") {
        return { cls: "verdict-fake", color: "#dc2626" };
    }
    if (verdict === "Suspicious") {
        return { cls: "verdict-suspicious", color: "#d97706" };
    }
    return { cls: "verdict-genuine", color: "#16a34a" };
}

function renderReviewCards() {
    const filtered = currentResults.filter(
        (r) => currentFilter === "all" || r.verdict === currentFilter
    );

    if (filtered.length === 0) {
        reviewsList.innerHTML = `<p class="muted">No reviews match the "${escapeHtml(currentFilter)}" filter.</p>`;
        return;
    }

    reviewsList.innerHTML = filtered
        .map((r, idx) => {
            const style = verdictStyle(r.verdict);
            const ratingText = r.rating ? `${r.rating}/5 ★` : "No rating";
            const timeText = r.timestamp ? escapeHtml(r.timestamp) : "No timestamp";
            const rulesHtml =
                r.triggered_rules && r.triggered_rules.length > 0
                    ? r.triggered_rules
                          .map((rule) => `<span class="rule-tag">${escapeHtml(rule)}</span>`)
                          .join("")
                    : `<span class="rule-tag rule-tag-clean">No Rules Triggered</span>`;

            return `
                <article class="review-item">
                    <div class="review-top">
                        <span class="review-meta">
                            <strong>Review #${idx + 1}</strong> &bull; ${ratingText} &bull; ${timeText}
                        </span>
                        <span class="score-pill ${style.cls}">
                            ${escapeHtml(r.verdict)} &bull; ${r.suspicion_score}/100
                        </span>
                    </div>
                    <div class="score-bar-track">
                        <div class="score-bar-fill" style="width: ${r.suspicion_score}%; background: ${style.color};"></div>
                    </div>
                    <p class="review-text">"${escapeHtml(r.review_text)}"</p>
                    <div class="rule-tags">${rulesHtml}</div>
                    <p class="review-explanation">${escapeHtml(r.explanation)}</p>
                </article>
            `;
        })
        .join("");
}

function renderAnalysis(data) {
    const { batch, summary, results } = data;
    currentResults = results || [];
    currentFilter = "all";

    document.querySelectorAll(".filter-btn").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.filter === "all");
    });

    document.getElementById("batchHeading").textContent = `Batch #${batch.id}: ${batch.source_label}`;
    document.getElementById("batchMeta").textContent =
        `Saved in PostgreSQL (${batch.source_type}) at ${new Date(batch.created_at).toLocaleString()}`;

    document.getElementById("kpiTotal").textContent = summary.total;
    document.getElementById("kpiGenuine").textContent = summary.likely_genuine;
    document.getElementById("kpiSuspicious").textContent = summary.suspicious;
    document.getElementById("kpiFake").textContent = summary.likely_fake;

    resultsSection.classList.remove("hidden");
    renderChart(summary);
    renderReviewCards();
}

// ---------------------------------------------------------------------------
// Form & Button Event Handlers
// ---------------------------------------------------------------------------
pasteForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    hideError();

    const rawText = document.getElementById("rawText").value.trim();
    if (!rawText) {
        showError("Please paste at least one review.");
        return;
    }

    const payload = {
        raw_text: rawText,
        rating: document.getElementById("pasteRating").value || null,
        timestamp: document.getElementById("pasteTimestamp").value || null,
        compare_with_history: document.getElementById("pasteCompareHistory").checked,
    };

    setLoading(true);
    try {
        const res = await fetch("/api/analyze", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) {
            showError(data.error || "Analysis failed.");
            return;
        }
        renderAnalysis(data);
        await loadHistory();
    } catch {
        showError("Could not reach the Flask server.");
    } finally {
        setLoading(false);
    }
});

csvForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    hideError();

    const fileInput = document.getElementById("csvFile");
    if (!fileInput.files || fileInput.files.length === 0) {
        showError("Please choose a CSV file first.");
        return;
    }

    const formData = new FormData();
    formData.append("file", fileInput.files[0]);
    formData.append(
        "compare_with_history",
        String(document.getElementById("csvCompareHistory").checked)
    );

    setLoading(true);
    try {
        const res = await fetch("/api/analyze", {
            method: "POST",
            body: formData,
        });
        const data = await res.json();
        if (!res.ok) {
            showError(data.error || "CSV upload failed.");
            return;
        }
        renderAnalysis(data);
        await loadHistory();
    } catch {
        showError("Could not reach the Flask server.");
    } finally {
        setLoading(false);
    }
});

runSampleBtn.addEventListener("click", async () => {
    hideError();
    setLoading(true);
    try {
        const res = await fetch("/api/analyze-sample", { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
            showError(data.error || "Failed to analyze sample dataset.");
            return;
        }
        renderAnalysis(data);
        await loadHistory();
    } catch {
        showError("Could not reach the Flask server.");
    } finally {
        setLoading(false);
    }
});

document.getElementById("filterButtons").addEventListener("click", (e) => {
    const btn = e.target.closest(".filter-btn");
    if (!btn) return;
    currentFilter = btn.dataset.filter;
    document.querySelectorAll(".filter-btn").forEach((b) => {
        b.classList.toggle("active", b === btn);
    });
    renderReviewCards();
});

refreshHistoryBtn.addEventListener("click", loadHistory);

// Initial load
checkHealth();
loadHistory();
