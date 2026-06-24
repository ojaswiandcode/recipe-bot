// ── Preference tags ──────────────────────────────────────────
const PREFS = [
    "Vegan", "Vegetarian", "Gluten-Free",
    "Dairy-Free", "Low-Carb", "High-Protein", "Keto", "Nut-Free"
];
let activePrefs = new Set();

const prefsGrid = document.getElementById("prefsGrid");
PREFS.forEach(pref => {
    const tag = document.createElement("div");
    tag.className = "pref-tag";
    tag.textContent = pref;
    tag.tabIndex = 0;
    tag.setAttribute("role", "button");
    tag.addEventListener("click", () => togglePref(pref, tag));
    tag.addEventListener("keydown", e => {
        if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            togglePref(pref, tag);
        }
    });
    prefsGrid.appendChild(tag);
});

function togglePref(pref, tag) {
    if (activePrefs.has(pref)) { activePrefs.delete(pref); tag.classList.remove("active"); }
    else { activePrefs.add(pref); tag.classList.add("active"); }
    updateMemoryIndicator();
}

function updateMemoryIndicator() {
    const el = document.getElementById("memoryIndicator");
    el.textContent = activePrefs.size === 0
        ? "No preferences selected"
        : `Stored: ${[...activePrefs].join(", ")} — injected into every search`;
}

// ── Escape helper (recipe text comes from an LLM — never trust it raw) ──
function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str ?? "";
    return div.innerHTML;
}

// ── Example ingredient chips ────────────────────────────────
document.querySelectorAll(".example-chip").forEach(chip => {
    chip.addEventListener("click", () => {
        const input = document.getElementById("ingredientInput");
        input.value = chip.dataset.value;
        input.focus();
        search();
    });
});

// ── Token rendering ──────────────────────────────────────────
function renderTokens(tokens) {
    const row = document.getElementById("tokensRow");
    row.innerHTML = "";
    tokens.forEach(t => {
        const span = document.createElement("span");
        span.className = `token ${t.color}`;
        span.textContent = `▸${t.text}`;
        row.appendChild(span);
    });
}

// ── Skeleton loading state ─────────────────────────────────────
function renderSkeleton() {
    const section = document.getElementById("resultsSection");
    section.className = "results-section";
    section.innerHTML = "";
    for (let i = 0; i < 2; i++) {
        const card = document.createElement("div");
        card.className = "skeleton-card";
        card.innerHTML = `
      <div class="skeleton-line w-60"></div>
      <div class="skeleton-line w-40"></div>
      <div class="skeleton-line w-100"></div>
      <div class="skeleton-line w-90"></div>
      <div class="skeleton-line w-75"></div>`;
        section.appendChild(card);
    }
}

// ── Tool status helper ────────────────────────────────────────
function setStatus(id, state, text) {
    const el = document.getElementById(id);
    el.className = "tool-status " + state;
    el.innerHTML = state === "running"
        ? `<span class="spinner"></span> ${text}`
        : text;
}

// ── Main search ───────────────────────────────────────────────
const MAX_CLIENT_RETRIES = 2;

async function search(retryCount = 0) {
    const input = document.getElementById("ingredientInput").value.trim();
    if (!input) return;

    const btn = document.getElementById("searchBtn");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> Searching...';

    // Show UI sections
    document.getElementById("tokenSection").style.display = "block";
    document.getElementById("toolCalls").style.display = "grid";

    if (retryCount === 0) {
        renderSkeleton();
        setStatus("recipeStatus", "running", "Running in parallel...");
        setStatus("nutritionStatus", "running", "Running in parallel...");
    } else {
        setStatus("recipeStatus", "retrying", `High demand — retrying (${retryCount}/${MAX_CLIENT_RETRIES})...`);
    }

    try {
        const resp = await fetch("/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ingredients: input, prefs: [...activePrefs] })
        });

        const data = await resp.json();

        if (!resp.ok) {
            // Server signals whether this is a transient overload worth retrying
            if (data.retryable && retryCount < MAX_CLIENT_RETRIES) {
                const delay = 1500 * (retryCount + 1);
                await new Promise(r => setTimeout(r, delay));
                return search(retryCount + 1);
            }
            const err = new Error(data.error || "Server error");
            err.retryable = !!data.retryable;
            throw err;
        }

        // Tokens (CONCEPT 1)
        renderTokens(data.tokens || []);

        // Tool statuses (CONCEPT 3)
        setStatus("recipeStatus", "done", "✓ Completed");
        setStatus("nutritionStatus", data.nutrition_status === "ok" ? "done" : "error",
            data.nutrition_status === "ok" ? "✓ Completed" : "Error");

        // Recipes
        renderResults(data.recipes || []);

        // Memory log (CONCEPT 2)
        renderMemoryLog(data.memory || []);

    } catch (err) {
        setStatus("recipeStatus", "error", "Error: " + err.message);
        setStatus("nutritionStatus", "error", "Aborted");
        renderError(err.message, err.retryable);
    }

    btn.disabled = false;
    btn.innerHTML = '<i class="ti ti-search"></i> Find Recipes';
}

// ── Error state with retry action ──────────────────────────────
function renderError(message, retryable) {
    const section = document.getElementById("resultsSection");
    section.className = "";
    section.innerHTML = `
    <div class="error-state">
      <i class="ti ${retryable ? 'ti-cloud-off' : 'ti-alert-triangle'} error-icon"></i>
      <div class="error-text">${escapeHtml(message)}</div>
      <button class="btn-retry" id="manualRetryBtn">
        <i class="ti ti-refresh"></i> Try again
      </button>
    </div>`;
    document.getElementById("manualRetryBtn").addEventListener("click", () => search());
}

// ── Render recipe cards ───────────────────────────────────────
function renderResults(recipes) {
    const section = document.getElementById("resultsSection");
    section.className = "results-section";
    section.innerHTML = "";

    if (!recipes.length) {
        section.className = "";
        section.innerHTML = `
      <div class="empty-state">
        <i class="ti ti-mood-empty" style="font-size:24px;color:var(--text-3);display:block;margin-bottom:8px"></i>
        No recipes found. Try different ingredients.
      </div>`;
        return;
    }

    recipes.forEach(r => {
        const card = document.createElement("div");
        card.className = "recipe-card";
        const steps = (r.steps || [])
            .map((s, i) => `${i + 1}. ${escapeHtml(s)}`)
            .join("<br>");
        card.innerHTML = `
      <div class="recipe-header">
        <div class="recipe-name">${escapeHtml(r.name)}</div>
        <span class="recipe-badge ${r.match === 'high' ? 'badge-high' : 'badge-med'}">
          ${r.match === 'high' ? '● Great match' : '◐ Decent match'}
        </span>
      </div>
      <div class="recipe-meta">
        <span class="meta-item"><i class="ti ti-clock"></i> ${escapeHtml(r.time)}</span>
        <span class="meta-item"><i class="ti ti-users"></i> ${escapeHtml(r.servings)} servings</span>
      </div>
      <div class="recipe-steps">
        ${steps}
      </div>
      <div class="nutrition-row">
        <div class="nut-item"><div class="nut-val">${escapeHtml(r.calories)}</div><div class="nut-label">kcal</div></div>
        <div class="nut-item"><div class="nut-val">${escapeHtml(r.protein)}g</div><div class="nut-label">protein</div></div>
        <div class="nut-item"><div class="nut-val">${escapeHtml(r.carbs)}g</div><div class="nut-label">carbs</div></div>
        <div class="nut-item"><div class="nut-val">${escapeHtml(r.fat)}g</div><div class="nut-label">fat</div></div>
      </div>`;
        section.appendChild(card);
    });
}

// ── Render memory log ─────────────────────────────────────────
function renderMemoryLog(memory) {
    const log = document.getElementById("memoryLog");
    const entries = document.getElementById("logEntries");
    log.style.display = memory.length ? "block" : "none";
    entries.innerHTML = "";
    memory.forEach((m, i) => {
        const div = document.createElement("div");
        div.className = "log-entry";
        div.textContent = `[${i + 1}] query="${m.query}"  prefs=[${m.prefs.join(", ") || "none"}]`;
        entries.appendChild(div);
    });
}

// ── Clear memory ──────────────────────────────────────────────
async function clearMemory() {
    await fetch("/clear-memory", { method: "POST" });
    document.getElementById("memoryLog").style.display = "none";
}

// ── Enter key ─────────────────────────────────────────────────
document.getElementById("searchBtn").addEventListener("click", () => search());
document.getElementById("ingredientInput").addEventListener("keydown", e => {
    if (e.key === "Enter") search();
});